"""Tests for preliminary EC2 right-sizing candidate classification."""

from aws_cost_waste_detector.ec2_idle import (
    Ec2Utilization,
    MEBIBYTE,
)
from aws_cost_waste_detector.ec2_oversized import (
    Ec2RightsizingThresholds,
    is_ec2_rightsizing_candidate,
)

def make_utilization(
    average_cpu=10.0,
    maximum_cpu=30.0,
    network_in=200 * MEBIBYTE,
    network_out=150 * MEBIBYTE,
    coverage=0.95,
):
    """Create repeatable metric samples without calling AWS."""
    return Ec2Utilization(
        average_cpu_percent=average_cpu,
        maximum_cpu_percent=maximum_cpu,
        network_in_bytes=network_in,
        network_out_bytes=network_out,
        metric_coverage=coverage,
    )


def test_low_utilization_instance_is_candidate():
    # Low CPU with some activity should qualify for further review.
    utilization = make_utilization()

    assert is_ec2_rightsizing_candidate(utilization)


def test_already_idle_instance_is_not_candidate():
    # Avoid overlapping idle and right-sizing recommendations.
    utilization = make_utilization(
        average_cpu=2.0,
        maximum_cpu=10.0,
        network_in=10 * MEBIBYTE,
        network_out=10 * MEBIBYTE,
    )

    assert not is_ec2_rightsizing_candidate(utilization)


def test_high_average_cpu_is_not_candidate():
    utilization = make_utilization(average_cpu=35.0)

    assert not is_ec2_rightsizing_candidate(utilization)


def test_high_peak_cpu_is_not_candidate():
    utilization = make_utilization(maximum_cpu=75.0)

    assert not is_ec2_rightsizing_candidate(utilization)


def test_missing_metrics_are_not_treated_as_zero():
    utilization = make_utilization(network_in=None)

    assert not is_ec2_rightsizing_candidate(utilization)


def test_insufficient_metric_coverage_is_not_candidate():
    utilization = make_utilization(coverage=0.50)

    assert not is_ec2_rightsizing_candidate(utilization)


def test_high_network_traffic_is_not_candidate():
    utilization = make_utilization(
        network_out=5 * 1024 * MEBIBYTE,
    )

    assert not is_ec2_rightsizing_candidate(utilization)


def test_utilization_exactly_at_thresholds_is_candidate():
    """Boundary values should qualify because thresholds are inclusive."""
    utilization = make_utilization(
        average_cpu=15.0,
        maximum_cpu=40.0,
        network_in=1024 * MEBIBYTE,
        network_out=1024 * MEBIBYTE,
        coverage=0.80,
    )

    assert is_ec2_rightsizing_candidate(utilization)


def test_negative_metric_is_rejected():
    """Invalid CloudWatch values must not produce recommendations."""
    utilization = make_utilization(network_in=-100)

    assert not is_ec2_rightsizing_candidate(utilization)


def test_nan_metric_is_rejected():
    """NaN must not bypass our utilization comparisons."""
    utilization = make_utilization(average_cpu=float("nan"))

    assert not is_ec2_rightsizing_candidate(utilization)


def test_invalid_metric_coverage_is_rejected():
    """Coverage above 100% indicates invalid summarized data."""
    utilization = make_utilization(coverage=1.5)

    assert not is_ec2_rightsizing_candidate(utilization)


def test_custom_thresholds_are_respected():
    """Users should be able to configure stricter requirements."""
    utilization = make_utilization(
        average_cpu=10.0,
        maximum_cpu=30.0,
    )

    thresholds = Ec2RightsizingThresholds(
        average_cpu_percent=8.0,
        maximum_cpu_percent=25.0,
    )

    assert not is_ec2_rightsizing_candidate(
        utilization,
        thresholds=thresholds,
    )