
"""Tests for discovering EC2 instance types within a family."""

from unittest.mock import Mock

from aws_cost_waste_detector.ec2_instance_types import (
    list_instance_family_specs,
)


def make_instance_type(
    instance_type: str,
    vcpus: int,
    memory_mib: int,
) -> dict:
    """Build a realistic EC2 instance-type API response."""
    return {
        "InstanceType": instance_type,
        "VCpuInfo": {
            "DefaultVCpus": vcpus,
        },
        "MemoryInfo": {
            "SizeInMiB": memory_mib,
        },
        "ProcessorInfo": {
            "SupportedArchitectures": ["x86_64"],
        },
    }


def test_lists_family_across_multiple_pages():
    """Collect all matching instance types, not just the first page."""
    ec2_client = Mock()

    paginator = ec2_client.get_paginator.return_value

    paginator.paginate.return_value = [
        {
            "InstanceTypes": [
                make_instance_type("m5.large", 2, 8192),
                make_instance_type("m5.xlarge", 4, 16384),
            ]
        },
        {
            "InstanceTypes": [
                make_instance_type("m5.2xlarge", 8, 32768),
            ]
        },
    ]

    specs = list_instance_family_specs(
        ec2_client,
        "m5",
    )

    assert len(specs) == 3

    assert {
        item.instance_type for item in specs
    } == {
        "m5.large",
        "m5.xlarge",
        "m5.2xlarge",
    }

    ec2_client.get_paginator.assert_called_once_with(
        "describe_instance_types",
    )

    paginator.paginate.assert_called_once_with(
        Filters=[
            {
                "Name": "instance-type",
                "Values": ["m5.*"],
            }
        ]
    )


def test_skips_incomplete_instance_specs():
    """Bad AWS responses should not become resize candidates."""
    ec2_client = Mock()

    paginator = ec2_client.get_paginator.return_value

    paginator.paginate.return_value = [
        {
            "InstanceTypes": [
                make_instance_type("m5.large", 2, 8192),
                {
                    "InstanceType": "m5.xlarge",
                    "VCpuInfo": {"DefaultVCpus": 4},
                    # Memory information is missing.
                },
            ]
        },
    ]

    specs = list_instance_family_specs(
        ec2_client,
        "m5",
    )

    assert len(specs) == 1
    assert specs[0].instance_type == "m5.large"


def test_rejects_unexpected_family():
    """Only return types belonging to the requested family."""
    ec2_client = Mock()

    paginator = ec2_client.get_paginator.return_value

    paginator.paginate.return_value = [
        {
            "InstanceTypes": [
                make_instance_type("m5.large", 2, 8192),
                make_instance_type("c5.large", 2, 4096),
            ]
        }
    ]

    specs = list_instance_family_specs(
        ec2_client,
        "m5",
    )

    assert len(specs) == 1
    assert specs[0].instance_type == "m5.large"


def test_empty_family_returns_empty_list():
    """No AWS matches means there are no candidates."""
    ec2_client = Mock()

    paginator = ec2_client.get_paginator.return_value

    paginator.paginate.return_value = [
        {"InstanceTypes": []}
    ]

    specs = list_instance_family_specs(
        ec2_client,
        "m5",
    )

    assert specs == []
