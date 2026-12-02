"""Tests for retrieving EC2 instance type specifications."""

from unittest.mock import Mock

from aws_cost_waste_detector.ec2_instance_types import (
    Ec2InstanceTypeSpecs,
    get_instance_type_specs,
)
from aws_cost_waste_detector.ec2_oversized import (
    compare_instance_type_capacity,
)

def test_get_instance_type_specs():
    """Retrieve vCPU, memory, and architecture information."""

    ec2_client = Mock()

    ec2_client.describe_instance_types.return_value = {
        "InstanceTypes": [
            {
                "InstanceType": "m5.2xlarge",
                "VCpuInfo": {
                    "DefaultVCpus": 8,
                },
                "MemoryInfo": {
                    "SizeInMiB": 32768,
                },
                "ProcessorInfo": {
                    "SupportedArchitectures": ["x86_64"],
                },
            }
        ]
    }

    specs = get_instance_type_specs(
        ec2_client,
        "m5.2xlarge",
    )

    assert specs.instance_type == "m5.2xlarge"
    assert specs.vcpus == 8
    assert specs.memory_mib == 32768
    assert specs.architectures == ("x86_64",)

    ec2_client.describe_instance_types.assert_called_once_with(
        InstanceTypes=["m5.2xlarge"],
    )


def test_unknown_instance_type_returns_none():
    """Do not invent specifications for unknown instance types."""

    ec2_client = Mock()

    ec2_client.describe_instance_types.return_value = {
        "InstanceTypes": [],
    }

    specs = get_instance_type_specs(
        ec2_client,
        "unknown.type",
    )

    assert specs is None


def test_incomplete_specs_returns_none():
    """Missing hardware information must not produce recommendations."""

    ec2_client = Mock()

    ec2_client.describe_instance_types.return_value = {
        "InstanceTypes": [
            {
                "InstanceType": "m5.large",
                "VCpuInfo": {
                    "DefaultVCpus": 2,
                },
                # Missing memory information.
            }
        ]
    }

    specs = get_instance_type_specs(
        ec2_client,
        "m5.large",
    )

    assert specs is None


def make_specs(
    instance_type,
    vcpus,
    memory_mib,
    architectures=("x86_64",),
):
    """Create instance specifications without querying AWS."""
    return Ec2InstanceTypeSpecs(
        instance_type=instance_type,
        vcpus=vcpus,
        memory_mib=memory_mib,
        architectures=architectures,
    )


def test_compare_smaller_instance_capacity():
    """Identify the capacity difference between two instance types."""
    current = make_specs("m5.2xlarge", 8, 32768)
    candidate = make_specs("m5.xlarge", 4, 16384)

    comparison = compare_instance_type_capacity(
        current,
        candidate,
    )

    assert comparison is not None
    assert comparison.current_instance_type == "m5.2xlarge"
    assert comparison.candidate_instance_type == "m5.xlarge"
    assert comparison.vcpu_reduction == 4
    assert comparison.memory_reduction_mib == 16384


def test_identical_instance_capacity_is_rejected():
    """The same size does not represent a reduction."""
    current = make_specs("m5.xlarge", 4, 16384)
    candidate = make_specs("m5.xlarge", 4, 16384)

    assert compare_instance_type_capacity(
        current,
        candidate,
    ) is None


def test_larger_instance_is_rejected():
    """Upsizing is not a right-sizing savings candidate."""
    current = make_specs("m5.xlarge", 4, 16384)
    candidate = make_specs("m5.2xlarge", 8, 32768)

    assert compare_instance_type_capacity(
        current,
        candidate,
    ) is None


def test_mixed_capacity_change_is_rejected():
    """Don't treat a CPU reduction with increased RAM as a simple downsize."""
    current = make_specs("example.current", 8, 16384)
    candidate = make_specs("example.candidate", 4, 32768)

    assert compare_instance_type_capacity(
        current,
        candidate,
    ) is None


def test_incompatible_cpu_architecture_is_rejected():
    """An x86 instance should not blindly be replaced with ARM."""
    current = make_specs(
        "m5.2xlarge",
        8,
        32768,
        architectures=("x86_64",),
    )

    candidate = make_specs(
        "m6g.xlarge",
        4,
        16384,
        architectures=("arm64",),
    )

    assert compare_instance_type_capacity(
        current,
        candidate,
    ) is None