
"""Tests for the combined EC2 right-sizing analysis."""

from aws_cost_waste_detector.ec2_idle import (
    Ec2Utilization,
    MEBIBYTE,
)
from aws_cost_waste_detector.ec2_instance_types import (
    Ec2InstanceTypeSpecs,
)
from aws_cost_waste_detector.ec2_oversized import (
    analyze_ec2_rightsizing,
)


def make_utilization(
    average_cpu=10.0,
    maximum_cpu=30.0,
    network_in=200 * MEBIBYTE,
    network_out=150 * MEBIBYTE,
    coverage=0.95,
):
    """Create utilization data without calling CloudWatch."""
    return Ec2Utilization(
        average_cpu_percent=average_cpu,
        maximum_cpu_percent=maximum_cpu,
        network_in_bytes=network_in,
        network_out_bytes=network_out,
        metric_coverage=coverage,
    )


def make_specs(
    instance_type,
    vcpus,
    memory_mib,
    architecture="x86_64",
):
    """Create instance hardware specifications for testing."""
    return Ec2InstanceTypeSpecs(
        instance_type=instance_type,
        vcpus=vcpus,
        memory_mib=memory_mib,
        architectures=(architecture,),
    )


def analyze(
    utilization=None,
    current_specs=None,
    candidate_specs=None,
    current_price=0.384,
    candidate_price=0.192,
):
    """Run an analysis using default example instance types."""
    if utilization is None:
        utilization = make_utilization()

    if current_specs is None:
        current_specs = make_specs(
            "m5.2xlarge", 8, 32768
        )

    if candidate_specs is None:
        candidate_specs = make_specs(
            "m5.xlarge", 4, 16384
        )

    return analyze_ec2_rightsizing(
        utilization,
        current_specs,
        candidate_specs,
        current_hourly_price=current_price,
        candidate_hourly_price=candidate_price,
    )


def test_valid_candidate_returns_analysis():
    """Combine utilization, capacity, and pricing results."""
    result = analyze()

    assert result is not None
    assert result.current_instance_type == "m5.2xlarge"
    assert result.candidate_instance_type == "m5.xlarge"
    assert result.vcpu_reduction == 4
    assert result.memory_reduction_mib == 16384
    assert result.estimated_monthly_savings == 140.16

    # CloudWatch CPU/network alone cannot prove that
    # the workload will fit into the smaller instance.
    assert result.requires_workload_review is True


def test_idle_instance_is_excluded():
    """Do not double-count idle and right-sizing savings."""
    utilization = make_utilization(
        average_cpu=2.0,
        maximum_cpu=10.0,
        network_in=10 * MEBIBYTE,
        network_out=10 * MEBIBYTE,
    )

    assert analyze(utilization=utilization) is None


def test_busy_instance_is_excluded():
    """Instances with significant CPU usage are rejected."""
    utilization = make_utilization(
        maximum_cpu=75.0,
    )

    assert analyze(utilization=utilization) is None


def test_incompatible_architecture_is_excluded():
    """Do not suggest an incompatible CPU architecture."""
    arm_candidate = make_specs(
        "m6g.xlarge",
        4,
        16384,
        architecture="arm64",
    )

    assert analyze(
        candidate_specs=arm_candidate
    ) is None


def test_candidate_without_savings_is_excluded():
    """Only retain candidates with positive estimated savings."""
    assert analyze(
        current_price=0.192,
        candidate_price=0.384,
    ) is None


def test_missing_pricing_is_excluded():
    """Do not present an unpriced comparison as savings."""
    assert analyze(
        current_price=None,
    ) is None


def test_missing_metric_data_is_excluded():
    """Incomplete data must not produce a recommendation."""
    utilization = make_utilization(
        average_cpu=None,
    )

    assert analyze(utilization=utilization) is None
