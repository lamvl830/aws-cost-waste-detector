
"""Identify EC2 instances that may benefit from right-sizing."""

from dataclasses import dataclass
from math import isfinite
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

from aws_cost_waste_detector.ec2 import (
    list_running_instances,
)
from aws_cost_waste_detector.ec2_idle import (
    get_ec2_utilization,
)
from aws_cost_waste_detector.ec2_instance_types import (
    Ec2InstanceTypeSpecs,
    is_instance_type_offered_in_az,
    list_instance_family_specs,
)
from aws_cost_waste_detector.ec2_pricing import (
    Ec2OnDemandPriceProvider,
)
from aws_cost_waste_detector.models import Finding

from aws_cost_waste_detector.ec2_idle import (
    Ec2IdleThresholds,
    Ec2Utilization,
    MEBIBYTE,
    is_idle_ec2,
)

from aws_cost_waste_detector.ec2_cost import (
    estimate_ec2_rightsizing_monthly_savings,
)

@dataclass(frozen=True)
class Ec2RightsizingThresholds:
    """Conservative thresholds for identifying review candidates.

    These are preliminary screening thresholds, not proof that a smaller
    instance will support the workload. Memory and instance compatibility
    must be evaluated before recommending a replacement instance type.
    """

    average_cpu_percent: float = 15.0
    maximum_cpu_percent: float = 40.0
    network_in_bytes: float = 1024 * MEBIBYTE
    network_out_bytes: float = 1024 * MEBIBYTE
    minimum_metric_coverage: float = 0.80


def is_ec2_rightsizing_candidate(
    utilization: Ec2Utilization,
    *,
    thresholds: Ec2RightsizingThresholds | None = None,
    idle_thresholds: Ec2IdleThresholds | None = None,
) -> bool:
    """Return whether an EC2 instance merits a right-sizing review.

    An instance must have complete enough telemetry, low CPU usage,
    and limited network activity.

    Already-idle instances are excluded because they should be
    evaluated for stopping or termination rather than downsizing.

    This function does not recommend an instance type or estimate
    savings. Those decisions require additional resource and
    pricing information.
    """

    if thresholds is None:
        thresholds = Ec2RightsizingThresholds()

    # Missing metrics are unknown, not zero. Without all four
    # signals, we cannot classify the instance reliably.
    metrics = (
        utilization.average_cpu_percent,
        utilization.maximum_cpu_percent,
        utilization.network_in_bytes,
        utilization.network_out_bytes,
    )

    if any(value is None for value in metrics):
        return False

    # Reject malformed values instead of making a recommendation
    # from invalid CloudWatch data.
    if any(
        not isfinite(value) or value < 0
        for value in metrics
    ):
        return False

    # Insufficient historical coverage can hide meaningful usage.
    if (
        not isfinite(utilization.metric_coverage)
        or utilization.metric_coverage
        < thresholds.minimum_metric_coverage
        or utilization.metric_coverage > 1.0
    ):
        return False

    # Prevent overlapping idle and right-sizing recommendations.
    # Fully idle instances should be reviewed for shutdown first.
    if is_idle_ec2(
        utilization,
        thresholds=idle_thresholds,
    ):
        return False

    return (
        utilization.average_cpu_percent
        <= thresholds.average_cpu_percent
        and utilization.maximum_cpu_percent
        <= thresholds.maximum_cpu_percent
        and utilization.network_in_bytes
        <= thresholds.network_in_bytes
        and utilization.network_out_bytes
        <= thresholds.network_out_bytes
    )

@dataclass(frozen=True)
class Ec2InstanceCapacityComparison:
    """Describe the hardware capacity reduced by a smaller instance.

    This comparison is based only on vCPU, memory capacity,
    and CPU architecture. It does not establish whether the
    workload can safely run on the smaller instance.
    """

    current_instance_type: str
    candidate_instance_type: str
    vcpu_reduction: int
    memory_reduction_mib: int


def compare_instance_type_capacity(
    current: Ec2InstanceTypeSpecs,
    candidate: Ec2InstanceTypeSpecs,
) -> Ec2InstanceCapacityComparison | None:
    """Compare the hardware capacity of two EC2 instance types.

    A candidate must:
    - Share at least one supported CPU architecture.
    - Have no more vCPUs than the current instance.
    - Have no more memory than the current instance.
    - Reduce at least one of those two resources.

    Return None if these basic capacity requirements are not met.

    This function does not verify memory utilization, network
    capabilities, EBS performance, or application compatibility.
    """

    # An incompatible CPU architecture may prevent the existing
    # operating system and application from running.
    shared_architectures = (
        set(current.architectures)
        & set(candidate.architectures)
    )

    if not shared_architectures:
        return None

    # Calculate the amount of hardware capacity being removed.
    vcpu_reduction = current.vcpus - candidate.vcpus

    memory_reduction_mib = (
        current.memory_mib - candidate.memory_mib
    )

    # Reject a candidate that increases either resource.
    # Such a change is not a straightforward capacity reduction.
    if vcpu_reduction < 0 or memory_reduction_mib < 0:
        return None

    # Identical capacity offers no CPU or memory reduction.
    if vcpu_reduction == 0 and memory_reduction_mib == 0:
        return None

    return Ec2InstanceCapacityComparison(
        current_instance_type=current.instance_type,
        candidate_instance_type=candidate.instance_type,
        vcpu_reduction=vcpu_reduction,
        memory_reduction_mib=memory_reduction_mib,
    )


@dataclass(frozen=True)
class Ec2RightsizingAnalysis:
    """Result of evaluating a potential EC2 right-sizing opportunity.

    The result describes a financially promising capacity reduction,
    not a guaranteed safe instance replacement.
    """

    current_instance_type: str
    candidate_instance_type: str
    vcpu_reduction: int
    memory_reduction_mib: int
    estimated_monthly_savings: float
    requires_workload_review: bool = True


def analyze_ec2_rightsizing(
    utilization: Ec2Utilization,
    current_specs: Ec2InstanceTypeSpecs,
    candidate_specs: Ec2InstanceTypeSpecs,
    *,
    current_hourly_price: float | None,
    candidate_hourly_price: float | None,
    thresholds: Ec2RightsizingThresholds | None = None,
    idle_thresholds: Ec2IdleThresholds | None = None,
) -> Ec2RightsizingAnalysis | None:
    """Combine utilization, hardware, and pricing analysis.

    A potential right-sizing opportunity must satisfy three checks:

    1. The instance has low utilization but is not already idle.
    2. The candidate reduces hardware capacity without changing
       to an incompatible CPU architecture.
    3. The candidate has a lower estimated On-Demand compute cost.

    Return None when any check fails.

    Successful results still require manual workload review.
    CPU and network metrics alone cannot establish memory needs,
    EBS performance requirements, or application compatibility.
    """

    # Step 1: Check whether the instance merits a right-sizing review.
    # Reuse the classifier instead of duplicating its logic.
    if not is_ec2_rightsizing_candidate(
        utilization,
        thresholds=thresholds,
        idle_thresholds=idle_thresholds,
    ):
        return None

    # Step 2: Compare the current and proposed hardware capacities.
    # This rejects candidates with incompatible CPU architectures
    # or without a meaningful vCPU or memory reduction.
    comparison = compare_instance_type_capacity(
        current_specs,
        candidate_specs,
    )

    if comparison is None:
        return None

    # Step 3: Compare the hourly On-Demand compute prices.
    # Missing prices return None rather than invented savings.
    monthly_savings = estimate_ec2_rightsizing_monthly_savings(
        current_hourly_price=current_hourly_price,
        candidate_hourly_price=candidate_hourly_price,
    )

    # Do not return candidates without positive estimated savings.
    if monthly_savings is None or monthly_savings <= 0:
        return None

    # Step 4: Return a structured result for later use by
    # the EC2 scanner, DynamoDB findings, and HTML reports.
    return Ec2RightsizingAnalysis(
        current_instance_type=comparison.current_instance_type,
        candidate_instance_type=comparison.candidate_instance_type,
        vcpu_reduction=comparison.vcpu_reduction,
        memory_reduction_mib=comparison.memory_reduction_mib,
        estimated_monthly_savings=monthly_savings,
        requires_workload_review=True,
    )


def select_rightsizing_candidate(
    current: Ec2InstanceTypeSpecs,
    candidates: list[Ec2InstanceTypeSpecs],
) -> Ec2InstanceTypeSpecs | None:
    """Select the closest smaller instance within the same EC2 family.

    Initial support is limited to M, C, and R instance families.
    Burstable T instances and other families are excluded until
    their specific performance characteristics can be evaluated.

    Candidates must:
    - Belong to the same instance family as the current instance.
    - Share a supported CPU architecture.
    - Reduce vCPU or memory capacity without increasing either.
    - Pass our existing capacity comparison.

    Prefer the candidate with the smallest proportional capacity
    reduction, rather than automatically selecting the smallest
    and potentially least capable instance.

    Selection does not establish workload compatibility or safety.
    """

    # EC2 instance types generally use the format:
    # <family>.<size>, such as m5.2xlarge.
    #
    # The family is m5 and the size is 2xlarge.
    current_family, separator, _ = (
        current.instance_type.partition(".")
    )

    if not separator:
        return None

    # Restrict initial support to recognized M, C, and R families.
    # This intentionally excludes burstable T instances.
    if not re.fullmatch(
        r"[mcr]\d+[a-z]*",
        current_family,
    ):
        return None

    valid_candidates = []

    for candidate in candidates:
        candidate_family, separator, _ = (
            candidate.instance_type.partition(".")
        )

        # Different families can have significantly different
        # CPU, networking, or memory characteristics.
        if (
            not separator
            or candidate_family != current_family
        ):
            continue

        # Reuse the existing comparison to reject architecture
        # mismatches and invalid hardware capacity reductions.
        comparison = compare_instance_type_capacity(
            current,
            candidate,
        )

        if comparison is None:
            continue

        valid_candidates.append(candidate)

    if not valid_candidates:
        return None

    def reduction_score(
        candidate: Ec2InstanceTypeSpecs,
    ) -> tuple[float, float, str]:
        """Rank candidates by proportional capacity reduction.

        Using proportions prevents memory values in MiB from
        overwhelming differences in vCPU counts.
        """
        cpu_reduction = (
            current.vcpus - candidate.vcpus
        ) / current.vcpus

        memory_reduction = (
            current.memory_mib - candidate.memory_mib
        ) / current.memory_mib

        return (
            cpu_reduction + memory_reduction,
            max(cpu_reduction, memory_reduction),
            candidate.instance_type,
        )

    # Select the closest smaller hardware configuration.
    # This is a preliminary candidate, not an approved resize.
    return min(
        valid_candidates,
        key=reduction_score,
    )


def scan_oversized_ec2(
    ec2_client: Any,
    cloudwatch_client: Any,
    *,
    account_id: str,
    region: str,
    partition: str = "aws",
    price_provider: Ec2OnDemandPriceProvider | None = None,
    lookback_days: int = 7,
    thresholds: Ec2RightsizingThresholds | None = None,
    idle_thresholds: Ec2IdleThresholds | None = None,
    instances: Iterable[dict[str, Any]] | None = None,
    utilization_cache: dict[str, Ec2Utilization] | None = None,
    now: datetime | None = None,
    scan_status: dict[str, bool] | None = None,
) -> Iterable[Finding]:
    """Scan running EC2 instances for potential right-sizing opportunities.

    Reuse existing inventory and CloudWatch metrics when provided.

    The scanner identifies low-utilization, non-idle instances,
    selects a smaller instance within the same family, and
    compares public On-Demand compute prices.

    Findings are advisory. Memory utilization, networking,
    storage performance, Availability Zone support, and workload
    compatibility must be reviewed before any instance change.
    """

    # Assume a complete scan unless an inconclusive
    # evaluation is encountered.
    if scan_status is not None:
        scan_status["complete"] = True

    if lookback_days <= 0:
        raise ValueError(
            "lookback_days must be greater than zero"
        )

    if now is None:
        now = datetime.now(timezone.utc)

    start_time = now - timedelta(days=lookback_days)

    # Right-sizing savings require valid pricing for both
    # the current instance and its smaller alternative.
    if price_provider is None:
        # Without a pricing provider, right-sizing
        # opportunities cannot be evaluated reliably.
        if scan_status is not None:
            scan_status["complete"] = False

        return

    # Reuse inventory discovered by another EC2 scanner.
    # Discover running instances ourselves only when necessary.
    if instances is None:
        instances = list_running_instances(ec2_client)

    # Store instance family specifications within this scan
    # so multiple instances of the same family do not cause
    # duplicate DescribeInstanceTypes API calls.
    family_cache: dict[
        str,
        list[Ec2InstanceTypeSpecs],
    ] = {}

    for instance in instances:
        instance_id = instance["instance_id"]
        instance_type = instance["instance_type"]

        # Spot instances use a different pricing model.
        if instance["instance_lifecycle"] != "on-demand":
            continue

        # Dedicated Hosts are billed at the host level.
        if instance["tenancy"] == "host":
            continue

        launch_time = instance.get("launch_time")

        # Require the instance to have existed for the
        # entire observation period.
        if (
            launch_time is None
            or launch_time > start_time
        ):
            continue

        # Reuse CloudWatch metrics from the idle detector
        # whenever a shared cache is available.
        if (
            utilization_cache is not None
            and instance_id in utilization_cache
        ):
            utilization = utilization_cache[instance_id]

        else:
            utilization = get_ec2_utilization(
                cloudwatch_client,
                instance_id=instance_id,
                start_time=start_time,
                end_time=now,
            )

            if utilization_cache is not None:
                utilization_cache[instance_id] = utilization

        # ---------------------------------------------------------
        # Validate CloudWatch telemetry completeness
        # ---------------------------------------------------------

        # Missing or invalid metrics mean we cannot reliably
        # determine whether an EC2 instance is oversized.
        # This differs from valid metrics showing high utilization.
        required_metrics = (
            utilization.average_cpu_percent,
            utilization.maximum_cpu_percent,
            utilization.network_in_bytes,
            utilization.network_out_bytes,
        )

        # Respect custom right-sizing thresholds when provided.
        minimum_coverage = (
            thresholds.minimum_metric_coverage
            if thresholds is not None
            else Ec2RightsizingThresholds().minimum_metric_coverage
        )

        # Missing, negative, or non-finite metrics are inconclusive.
        # Coverage must also meet the required minimum.
        incomplete_telemetry = (
            any(value is None for value in required_metrics)
            or any(
                not isfinite(value) or value < 0
                for value in required_metrics
                if value is not None
            )
            or not isfinite(utilization.metric_coverage)
            or utilization.metric_coverage < minimum_coverage
            or utilization.metric_coverage > 1.0
        )

        if incomplete_telemetry:
            # Preserve existing EC2_OVERSIZED findings because
            # this scan could not evaluate every instance.
            if scan_status is not None:
                scan_status["complete"] = False

            continue

        # Skip instances that are too busy, have insufficient
        # telemetry, or already qualify as idle.
        # Doing this before hardware and pricing requests
        # avoids unnecessary AWS API calls.
        if not is_ec2_rightsizing_candidate(
            utilization,
            thresholds=thresholds,
            idle_thresholds=idle_thresholds,
        ):
            continue

        # EC2 instance types use the format family.size.
        # Example: m5.2xlarge -> family m5.
        family, separator, _ = instance_type.partition(".")

        if not separator:
            continue
        # Reuse the specifications of families already
        # examined during this scanner execution.
        if family not in family_cache:
            family_cache[family] = list_instance_family_specs(
                ec2_client,
                family,
            )

        family_specs = family_cache[family]

        # Find the current instance's hardware specifications.
        current_specs = next(
            (
                specs
                for specs in family_specs
                if specs.instance_type == instance_type
            ),
            None,
        )

        if current_specs is None:
            # Without current instance specifications, we
            # cannot reliably evaluate downsizing candidates.
            #
            # Preserve existing EC2_OVERSIZED findings until
            # a future scan can complete the evaluation.
            if scan_status is not None:
                scan_status["complete"] = False

            continue

        # Select the closest smaller, architecture-compatible
        # instance type within the same family.
        candidate_specs = select_rightsizing_candidate(
            current_specs,
            family_specs,
        )

        if candidate_specs is None:
            continue

        # Verify that AWS offers the proposed instance type
        # in the current instance's Availability Zone.
        #
        # An instance type may be available in one AZ but
        # unavailable in another AZ within the same region.
        availability_zone = instance.get(
            "availability_zone"
        )

        # Missing AZ information is insufficient evidence
        # to recommend a replacement instance.
        if not availability_zone:
            # Missing Availability Zone information prevents
            # verification of replacement instance availability.
            #
            # Treat this as an incomplete evaluation rather
            # than proof that the instance is not oversized.
            if scan_status is not None:
                scan_status["complete"] = False

            continue

        # Do not perform pricing comparisons for a candidate
        # that cannot be launched in the current AZ.
        if not is_instance_type_offered_in_az(
            ec2_client,
            candidate_specs.instance_type,
            availability_zone,
        ):
            continue

        # Retrieve public AWS On-Demand hourly prices.
        # The pricing provider already caches repeated lookups.
        current_hourly_price = (
            price_provider.get_hourly_price(
                instance_type=instance_type,
                region=region,
                platform_details=instance["platform_details"],
                tenancy=instance["tenancy"],
            )
        )

        candidate_hourly_price = (
            price_provider.get_hourly_price(
                instance_type=candidate_specs.instance_type,
                region=region,
                platform_details=instance["platform_details"],
                tenancy=instance["tenancy"],
            )
        )

        # Validate both On-Demand prices before calculating savings.
        #
        # Missing, negative, or non-finite prices make the
        # right-sizing evaluation inconclusive.
        prices = (
            current_hourly_price,
            candidate_hourly_price,
        )

        invalid_pricing = any(
            price is None
            or not isfinite(price)
            or price < 0
            for price in prices
        )

        if invalid_pricing:
            # Preserve existing EC2_OVERSIZED findings when
            # AWS pricing data cannot be trusted.
            if scan_status is not None:
                scan_status["complete"] = False

            continue



        # Combine utilization, capacity, and savings checks.
        analysis = analyze_ec2_rightsizing(
            utilization,
            current_specs,
            candidate_specs,
            current_hourly_price=current_hourly_price,
            candidate_hourly_price=candidate_hourly_price,
            thresholds=thresholds,
            idle_thresholds=idle_thresholds,
        )

        if analysis is None:
            continue

        resource_arn = (
            f"arn:{partition}:ec2:"
            f"{region}:{account_id}:"
            f"instance/{instance_id}"
        )

        instance_name = instance.get("name") or instance_id

        yield Finding(
            rule_id="EC2_OVERSIZED",
            account_id=account_id,
            region=region,
            resource_arn=resource_arn,
            resource_id=instance_id,
            resource_type="AWS::EC2::Instance",
            title="EC2 instance may be overprovisioned",
            description=(
                f"EC2 instance {instance_name} has relatively "
                f"low utilization over the last {lookback_days} "
                f"days. A smaller instance type "
                f"({analysis.candidate_instance_type}) "
                f"may reduce compute costs."
            ),
            severity="LOW",
            recommendation=(
                "Review the potential smaller instance type. "
                "Verify memory utilization, CPU requirements, "
                "network and EBS performance, Availability Zone "
                "support, and application compatibility before "
                "making any changes. This is an advisory "
                "recommendation, not an approved resize."
            ),
            estimated_monthly_savings=(
                analysis.estimated_monthly_savings
            ),
            metadata={
                "name": instance.get("name"),
                "instance_type": instance_type,
                "candidate_instance_type": (
                    analysis.candidate_instance_type
                ),
                "availability_zone": instance.get(
                    "availability_zone"
                ),
                "platform_details": instance[
                    "platform_details"
                ],
                "tenancy": instance["tenancy"],
                "lookback_days": lookback_days,
                "average_cpu_percent": (
                    utilization.average_cpu_percent
                ),
                "maximum_cpu_percent": (
                    utilization.maximum_cpu_percent
                ),
                "network_in_bytes": (
                    utilization.network_in_bytes
                ),
                "network_out_bytes": (
                    utilization.network_out_bytes
                ),
                "metric_coverage": (
                    utilization.metric_coverage
                ),
                "vcpu_reduction": (
                    analysis.vcpu_reduction
                ),
                "memory_reduction_mib": (
                    analysis.memory_reduction_mib
                ),
                "current_hourly_price": (
                    current_hourly_price
                ),
                "candidate_hourly_price": (
                    candidate_hourly_price
                ),
                "requires_workload_review": True,
            },
        )
