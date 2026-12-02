
"""Tests for selecting conservative EC2 right-sizing candidates."""

from aws_cost_waste_detector.ec2_instance_types import (
    Ec2InstanceTypeSpecs,
)
from aws_cost_waste_detector.ec2_oversized import (
    select_rightsizing_candidate,
)


def make_specs(
    instance_type: str,
    vcpus: int,
    memory_gib: int,
    architecture: str = "x86_64",
) -> Ec2InstanceTypeSpecs:
    """Create test specifications without AWS API calls."""
    return Ec2InstanceTypeSpecs(
        instance_type=instance_type,
        vcpus=vcpus,
        memory_mib=memory_gib * 1024,
        architectures=(architecture,),
    )


def test_select_closest_smaller_instance():
    """Prefer the closest capacity reduction, not the smallest."""
    current = make_specs("m5.2xlarge", 8, 32)

    candidates = [
        make_specs("m5.large", 2, 8),
        make_specs("m5.xlarge", 4, 16),
    ]

    result = select_rightsizing_candidate(
        current,
        candidates,
    )

    assert result is not None
    assert result.instance_type == "m5.xlarge"


def test_reject_different_instance_family():
    """Keep initial comparisons within the same EC2 family."""
    current = make_specs("m5.2xlarge", 8, 32)

    candidates = [
        make_specs("c5.xlarge", 4, 8),
    ]

    assert select_rightsizing_candidate(
        current,
        candidates,
    ) is None


def test_reject_burstable_instance_family():
    """T instances require CPU-credit-aware analysis."""
    current = make_specs("t3.large", 2, 8)

    candidates = [
        make_specs("t3.medium", 2, 4),
    ]

    assert select_rightsizing_candidate(
        current,
        candidates,
    ) is None


def test_reject_incompatible_architecture():
    """Do not select ARM for an x86-only workload."""
    current = make_specs("m5.2xlarge", 8, 32)

    candidates = [
        make_specs(
            "m5.xlarge",
            4,
            16,
            architecture="arm64",
        ),
    ]

    assert select_rightsizing_candidate(
        current,
        candidates,
    ) is None


def test_reject_larger_instance():
    """Never select an instance with increased capacity."""
    current = make_specs("m5.xlarge", 4, 16)

    candidates = [
        make_specs("m5.2xlarge", 8, 32),
    ]

    assert select_rightsizing_candidate(
        current,
        candidates,
    ) is None


def test_no_candidates_returns_none():
    """An empty candidate list must not produce a recommendation."""
    current = make_specs("m5.2xlarge", 8, 32)

    assert select_rightsizing_candidate(
        current,
        [],
    ) is None
