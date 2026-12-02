
"""Tests for the EC2 oversized-instance scanner."""

from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

import pytest

from dataclasses import replace

from aws_cost_waste_detector.ec2_idle import (
    Ec2Utilization,
    MEBIBYTE,
)
from aws_cost_waste_detector.ec2_instance_types import (
    Ec2InstanceTypeSpecs,
)
from aws_cost_waste_detector.ec2_oversized import (
    scan_oversized_ec2,
)


NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


def make_instance():
    """Create an eligible running On-Demand EC2 instance."""
    return {
        "instance_id": "i-test123",
        "instance_type": "m5.2xlarge",
        "name": "application-server",
        "launch_time": NOW - timedelta(days=20),
        "availability_zone": "us-east-1a",
        "tenancy": "default",
        "platform_details": "Linux/UNIX",
        "instance_lifecycle": "on-demand",
    }


def make_utilization(
    average_cpu=10.0,
    maximum_cpu=30.0,
    network_in=200 * MEBIBYTE,
    network_out=150 * MEBIBYTE,
):
    """Create known CloudWatch utilization data."""
    return Ec2Utilization(
        average_cpu_percent=average_cpu,
        maximum_cpu_percent=maximum_cpu,
        network_in_bytes=network_in,
        network_out_bytes=network_out,
        metric_coverage=0.95,
    )


def make_family_specs():
    """Create hardware specifications for one EC2 family."""
    return [
        Ec2InstanceTypeSpecs(
            instance_type="m5.2xlarge",
            vcpus=8,
            memory_mib=32768,
            architectures=("x86_64",),
        ),
        Ec2InstanceTypeSpecs(
            instance_type="m5.xlarge",
            vcpus=4,
            memory_mib=16384,
            architectures=("x86_64",),
        ),
        Ec2InstanceTypeSpecs(
            instance_type="m5.large",
            vcpus=2,
            memory_mib=8192,
            architectures=("x86_64",),
        ),
    ]


def make_price_provider():
    """Mock AWS Pricing without making external API calls."""
    provider = Mock()

    prices = {
        "m5.2xlarge": 0.384,
        "m5.xlarge": 0.192,
        "m5.large": 0.096,
    }

    provider.get_hourly_price.side_effect = (
        lambda **kwargs: prices.get(
            kwargs["instance_type"]
        )
    )

    return provider


def test_scanner_creates_oversized_finding():
    """Generate an advisory finding with estimated savings."""
    ec2_client = Mock()
    cloudwatch_client = Mock()
    price_provider = make_price_provider()
    scan_status = {"complete": True}
        # AWS confirms the smaller instance is offered in this AZ.
    ec2_client.describe_instance_type_offerings.return_value = {
        "InstanceTypeOfferings": [
            {
                "InstanceType": "m5.xlarge",
                "LocationType": "availability-zone",
                "Location": "us-east-1a",
            }
        ]
    }

    cache = {
        "i-test123": make_utilization(),
    }

    with patch(
        "aws_cost_waste_detector.ec2_oversized."
        "list_instance_family_specs",
        return_value=make_family_specs(),
    ) as get_family:
        findings = list(
            scan_oversized_ec2(
                ec2_client,
                cloudwatch_client,
                account_id="123456789012",
                region="us-east-1",
                price_provider=price_provider,
                instances=[make_instance()],
                utilization_cache=cache,
                now=NOW,
                scan_status=scan_status,
            )
        )

    assert len(findings) == 1
    assert scan_status["complete"] is True

    finding = findings[0]

    assert finding.rule_id == "EC2_OVERSIZED"
    assert finding.resource_id == "i-test123"
    assert finding.estimated_monthly_savings == 140.16

    assert (
        finding.metadata["instance_type"]
        == "m5.2xlarge"
    )
    assert (
        finding.metadata["candidate_instance_type"]
        == "m5.xlarge"
    )
    assert (
        finding.metadata["requires_workload_review"]
        is True
    )

    # Inventory and metrics were already provided.
    ec2_client.get_paginator.assert_not_called()
    cloudwatch_client.get_metric_data.assert_not_called()

    get_family.assert_called_once_with(
        ec2_client,
        "m5",
    )


def test_idle_instance_is_not_reported_as_oversized():
    """Avoid overlapping savings between idle and oversized rules."""
    ec2_client = Mock()
    cloudwatch_client = Mock()
    price_provider = make_price_provider()

    cache = {
        "i-test123": make_utilization(
            average_cpu=2.0,
            maximum_cpu=10.0,
            network_in=10 * MEBIBYTE,
            network_out=10 * MEBIBYTE,
        )
    }

    with patch(
        "aws_cost_waste_detector.ec2_oversized."
        "list_instance_family_specs"
    ) as get_family:
        findings = list(
            scan_oversized_ec2(
                ec2_client,
                cloudwatch_client,
                account_id="123456789012",
                region="us-east-1",
                price_provider=price_provider,
                instances=[make_instance()],
                utilization_cache=cache,
                now=NOW,
            )
        )

    assert findings == []
    get_family.assert_not_called()
    price_provider.get_hourly_price.assert_not_called()


@pytest.mark.parametrize(
    "changes",
    [
        {"instance_lifecycle": "spot"},
        {"tenancy": "host"},
        {"launch_time": NOW - timedelta(days=2)},
    ],
)
def test_scanner_skips_ineligible_instances(changes):
    """Skip Spot, Dedicated Host, and newly launched instances."""
    instance = make_instance()
    instance.update(changes)

    ec2_client = Mock()
    cloudwatch_client = Mock()
    price_provider = make_price_provider()

    with patch(
        "aws_cost_waste_detector.ec2_oversized."
        "get_ec2_utilization"
    ) as get_metrics:
        findings = list(
            scan_oversized_ec2(
                ec2_client,
                cloudwatch_client,
                account_id="123456789012",
                region="us-east-1",
                price_provider=price_provider,
                instances=[instance],
                now=NOW,
            )
        )

    assert findings == []
    get_metrics.assert_not_called()
    price_provider.get_hourly_price.assert_not_called()


def test_missing_pricing_produces_no_finding():
    """Unknown prices must not become invented cost savings."""
    ec2_client = Mock()
    cloudwatch_client = Mock()
    price_provider = Mock()

    # Simulate AWS confirming that the smaller instance
    # is offered in the current Availability Zone.
    # This allows the scanner to reach the pricing check.
    ec2_client.describe_instance_type_offerings.return_value = {
        "InstanceTypeOfferings": [
            {
                "InstanceType": "m5.xlarge",
                "LocationType": "availability-zone",
                "Location": "us-east-1a",
            }
        ]
    }

    # Simulate unavailable pricing for both instance types.
    # The scanner must not invent potential savings.
    price_provider.get_hourly_price.return_value = None

    scan_status = {"complete": True}

    with patch(
        "aws_cost_waste_detector.ec2_oversized."
        "list_instance_family_specs",
        return_value=make_family_specs(),
    ):
        findings = list(
            scan_oversized_ec2(
                ec2_client,
                cloudwatch_client,
                account_id="123456789012",
                region="us-east-1",
                price_provider=price_provider,
                instances=[make_instance()],
                utilization_cache={
                    "i-test123": make_utilization(),
                },
                now=NOW,
                scan_status=scan_status,
            )
        )

    assert findings == []
    assert scan_status["complete"] is False


def test_candidate_not_offered_in_az_is_rejected():
    """Do not suggest a replacement unavailable in the current AZ."""
    ec2_client = Mock()
    cloudwatch_client = Mock()
    price_provider = make_price_provider()

    # AWS returns no offering for the selected instance type.
    ec2_client.describe_instance_type_offerings.return_value = {
        "InstanceTypeOfferings": [],
    }

    with patch(
        "aws_cost_waste_detector.ec2_oversized."
        "list_instance_family_specs",
        return_value=make_family_specs(),
    ):
        findings = list(
            scan_oversized_ec2(
                ec2_client,
                cloudwatch_client,
                account_id="123456789012",
                region="us-east-1",
                price_provider=price_provider,
                instances=[make_instance()],
                utilization_cache={
                    "i-test123": make_utilization(),
                },
                now=NOW,
            )
        )

    assert findings == []

    # Availability should be checked before pricing.
    price_provider.get_hourly_price.assert_not_called()


def test_missing_availability_zone_is_rejected():
    """Unknown AZ information must not produce a recommendation."""
    ec2_client = Mock()
    cloudwatch_client = Mock()

    instance = make_instance()
    instance["availability_zone"] = None

    with patch(
        "aws_cost_waste_detector.ec2_oversized."
        "list_instance_family_specs",
        return_value=make_family_specs(),
    ):
        findings = list(
            scan_oversized_ec2(
                ec2_client,
                cloudwatch_client,
                account_id="123456789012",
                region="us-east-1",
                price_provider=make_price_provider(),
                instances=[instance],
                utilization_cache={
                    "i-test123": make_utilization(),
                },
                now=NOW,
            )
        )

    assert findings == []

    # No reason to call AWS without an Availability Zone.
    ec2_client.describe_instance_type_offerings.assert_not_called()


def test_availability_lookup_failure_propagates():
    """AWS errors must not silently become successful scans."""
    ec2_client = Mock()
    cloudwatch_client = Mock()

    ec2_client.describe_instance_type_offerings.side_effect = (
        RuntimeError("AWS offering lookup failed")
    )

    with patch(
        "aws_cost_waste_detector.ec2_oversized."
        "list_instance_family_specs",
        return_value=make_family_specs(),
    ):
        with pytest.raises(
            RuntimeError,
            match="AWS offering lookup failed",
        ):
            list(
                scan_oversized_ec2(
                    ec2_client,
                    cloudwatch_client,
                    account_id="123456789012",
                    region="us-east-1",
                    price_provider=make_price_provider(),
                    instances=[make_instance()],
                    utilization_cache={
                        "i-test123": make_utilization(),
                    },
                    now=NOW,
                )
            )


def test_missing_price_provider_marks_scan_incomplete():
    """A scanner without pricing cannot complete its evaluation."""

    ec2_client = Mock()
    cloudwatch_client = Mock()

    scan_status = {"complete": True}

    findings = list(
        scan_oversized_ec2(
            ec2_client,
            cloudwatch_client,
            account_id="123456789012",
            region="us-east-1",
            price_provider=None,
            instances=[],
            scan_status=scan_status,
            now=NOW,
        )
    )

    assert findings == []
    assert scan_status["complete"] is False


@pytest.mark.parametrize(
    "changes",
    [
        {"average_cpu_percent": None},
        {"maximum_cpu_percent": None},
        {"network_in_bytes": None},
        {"network_out_bytes": None},
        {"metric_coverage": 0.5},
        {"metric_coverage": float("nan")},
        {"network_in_bytes": -1.0},
    ],
)
def test_incomplete_cloudwatch_metrics_mark_scan_incomplete(changes):
    """Missing or invalid telemetry must prevent reconciliation."""

    ec2_client = Mock()
    cloudwatch_client = Mock()

    # Modify one metric while preserving the other values
    # from our normal, valid utilization fixture.
    utilization = replace(
        make_utilization(),
        **changes,
    )

    scan_status = {"complete": True}

    findings = list(
        scan_oversized_ec2(
            ec2_client,
            cloudwatch_client,
            account_id="123456789012",
            region="us-east-1",
            price_provider=make_price_provider(),
            instances=[make_instance()],
            utilization_cache={
                "i-test123": utilization,
            },
            scan_status=scan_status,
            now=NOW,
        )
    )

    assert findings == []

    # The scanner lacked enough reliable data to
    # determine whether the instance is oversized.
    assert scan_status["complete"] is False

    # Incomplete metrics should stop evaluation before
    # unnecessary EC2 instance-type API requests.
    ec2_client.describe_instance_type_offerings.assert_not_called()


def test_busy_instance_keeps_scan_complete():
    """Valid high utilization is a conclusive negative result."""

    ec2_client = Mock()
    cloudwatch_client = Mock()

    utilization = replace(
        make_utilization(),
        average_cpu_percent=60.0,
        maximum_cpu_percent=75.0,
    )

    scan_status = {"complete": True}

    findings = list(
        scan_oversized_ec2(
            ec2_client,
            cloudwatch_client,
            account_id="123456789012",
            region="us-east-1",
            price_provider=make_price_provider(),
            instances=[make_instance()],
            utilization_cache={
                "i-test123": utilization,
            },
            scan_status=scan_status,
            now=NOW,
        )
    )

    assert findings == []

    # We have sufficient information to conclude that
    # this instance does not meet right-sizing thresholds.
    assert scan_status["complete"] is True


def test_missing_instance_specs_marks_scan_incomplete():
    """Unavailable hardware specifications prevent reconciliation."""

    ec2_client = Mock()
    cloudwatch_client = Mock()

    scan_status = {"complete": True}

    with patch(
        "aws_cost_waste_detector.ec2_oversized."
        "list_instance_family_specs",
        return_value=[],
    ):
        findings = list(
            scan_oversized_ec2(
                ec2_client,
                cloudwatch_client,
                account_id="123456789012",
                region="us-east-1",
                price_provider=make_price_provider(),
                instances=[make_instance()],
                utilization_cache={
                    "i-test123": make_utilization(),
                },
                scan_status=scan_status,
                now=NOW,
            )
        )

    assert findings == []
    assert scan_status["complete"] is False


def test_unknown_availability_zone_marks_scan_incomplete():
    """Unknown AZ information must preserve existing findings."""

    ec2_client = Mock()
    cloudwatch_client = Mock()

    instance = make_instance()
    instance["availability_zone"] = None

    scan_status = {"complete": True}

    with patch(
        "aws_cost_waste_detector.ec2_oversized."
        "list_instance_family_specs",
        return_value=make_family_specs(),
    ):
        findings = list(
            scan_oversized_ec2(
                ec2_client,
                cloudwatch_client,
                account_id="123456789012",
                region="us-east-1",
                price_provider=make_price_provider(),
                instances=[instance],
                utilization_cache={
                    "i-test123": make_utilization(),
                },
                scan_status=scan_status,
                now=NOW,
            )
        )

    assert findings == []
    assert scan_status["complete"] is False

    ec2_client.describe_instance_type_offerings.assert_not_called()


def test_confirmed_unavailable_candidate_keeps_scan_complete():
    """A definitive AZ rejection is a conclusive evaluation."""

    ec2_client = Mock()
    cloudwatch_client = Mock()

    ec2_client.describe_instance_type_offerings.return_value = {
        "InstanceTypeOfferings": [],
    }

    scan_status = {"complete": True}

    with patch(
        "aws_cost_waste_detector.ec2_oversized."
        "list_instance_family_specs",
        return_value=make_family_specs(),
    ):
        findings = list(
            scan_oversized_ec2(
                ec2_client,
                cloudwatch_client,
                account_id="123456789012",
                region="us-east-1",
                price_provider=make_price_provider(),
                instances=[make_instance()],
                utilization_cache={
                    "i-test123": make_utilization(),
                },
                scan_status=scan_status,
                now=NOW,
            )
        )

    assert findings == []
    assert scan_status["complete"] is True


@pytest.mark.parametrize(
    "current_price,candidate_price",
    [
        (float("nan"), 0.10),
        (0.25, float("inf")),
        (-0.25, 0.10),
        (0.25, -0.10),
    ],
)
def test_invalid_pricing_marks_scan_incomplete(
    current_price,
    candidate_price,
):
    """Invalid prices must not cause existing findings to resolve."""

    ec2_client = Mock()
    cloudwatch_client = Mock()
    price_provider = Mock()

    ec2_client.describe_instance_type_offerings.return_value = {
        "InstanceTypeOfferings": [
            {
                "InstanceType": "m5.xlarge",
                "LocationType": "availability-zone",
                "Location": "us-east-1a",
            }
        ]
    }

    # The scanner retrieves the current instance's price
    # before retrieving the candidate's price.
    price_provider.get_hourly_price.side_effect = [
        current_price,
        candidate_price,
    ]

    scan_status = {"complete": True}

    with patch(
        "aws_cost_waste_detector.ec2_oversized."
        "list_instance_family_specs",
        return_value=make_family_specs(),
    ):
        findings = list(
            scan_oversized_ec2(
                ec2_client,
                cloudwatch_client,
                account_id="123456789012",
                region="us-east-1",
                price_provider=price_provider,
                instances=[make_instance()],
                utilization_cache={
                    "i-test123": make_utilization(),
                },
                scan_status=scan_status,
                now=NOW,
            )
        )

    assert findings == []
    assert scan_status["complete"] is False


def test_valid_non_cheaper_candidate_keeps_scan_complete():
    """A valid but more expensive replacement is a conclusive result."""

    ec2_client = Mock()
    cloudwatch_client = Mock()
    price_provider = Mock()

    ec2_client.describe_instance_type_offerings.return_value = {
        "InstanceTypeOfferings": [
            {
                "InstanceType": "m5.xlarge",
                "LocationType": "availability-zone",
                "Location": "us-east-1a",
            }
        ]
    }

    # The proposed smaller instance is actually more expensive.
    price_provider.get_hourly_price.side_effect = [
        0.10,
        0.25,
    ]

    scan_status = {"complete": True}

    with patch(
        "aws_cost_waste_detector.ec2_oversized."
        "list_instance_family_specs",
        return_value=make_family_specs(),
    ):
        findings = list(
            scan_oversized_ec2(
                ec2_client,
                cloudwatch_client,
                account_id="123456789012",
                region="us-east-1",
                price_provider=price_provider,
                instances=[make_instance()],
                utilization_cache={
                    "i-test123": make_utilization(),
                },
                scan_status=scan_status,
                now=NOW,
            )
        )

    assert findings == []
    assert scan_status["complete"] is True