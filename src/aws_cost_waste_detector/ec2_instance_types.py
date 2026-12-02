
"""Retrieve EC2 instance type hardware specifications."""

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Ec2InstanceTypeSpecs:
    """Hardware specifications for an EC2 instance type.

    These describe available capacity, not actual workload usage.
    """

    instance_type: str
    vcpus: int
    memory_mib: int
    architectures: tuple[str, ...]


def _parse_instance_type_specs(
    instance_info: dict[str, Any],
) -> Ec2InstanceTypeSpecs | None:
    """Convert an AWS EC2 instance-type response into validated specs.

    Both single-instance lookup and family discovery reuse this
    function so they apply the same validation rules.
    """
    instance_type = instance_info.get("InstanceType")

    vcpus = instance_info.get(
        "VCpuInfo", {}
    ).get("DefaultVCpus")

    memory_mib = instance_info.get(
        "MemoryInfo", {}
    ).get("SizeInMiB")

    architectures = instance_info.get(
        "ProcessorInfo", {}
    ).get("SupportedArchitectures", [])

    # Incomplete or invalid hardware specifications should
    # never be used for right-sizing comparisons.
    if (
        not isinstance(instance_type, str)
        or not instance_type
        or not isinstance(vcpus, int)
        or isinstance(vcpus, bool)
        or vcpus <= 0
        or not isinstance(memory_mib, int)
        or isinstance(memory_mib, bool)
        or memory_mib <= 0
        or not isinstance(architectures, (list, tuple))
        or not architectures
        or not all(
            isinstance(architecture, str)
            and architecture
            for architecture in architectures
        )
    ):
        return None

    return Ec2InstanceTypeSpecs(
        instance_type=instance_type,
        vcpus=vcpus,
        memory_mib=memory_mib,
        architectures=tuple(architectures),
    )


def get_instance_type_specs(
    ec2_client: Any,
    instance_type: str,
) -> Ec2InstanceTypeSpecs | None:
    """Retrieve specifications for one EC2 instance type.

    Return None when the type is missing or its specifications
    are incomplete. AWS API errors propagate to the caller.
    """
    response = ec2_client.describe_instance_types(
        InstanceTypes=[instance_type],
    )

    instance_types = response.get(
        "InstanceTypes", []
    )

    if not instance_types:
        return None

    return _parse_instance_type_specs(
        instance_types[0]
    )


def list_instance_family_specs(
    ec2_client: Any,
    family: str,
) -> list[Ec2InstanceTypeSpecs]:
    """Discover and validate all instance types in an EC2 family.

    For example, family='m5' searches for types matching 'm5.*'.

    Pagination ensures we examine every AWS response page.
    Invalid specifications and types outside the requested
    family are excluded.
    """
    if not family or "." in family:
        return []

    paginator = ec2_client.get_paginator(
        "describe_instance_types"
    )

    pages = paginator.paginate(
        Filters=[
            {
                "Name": "instance-type",
                "Values": [f"{family}.*"],
            }
        ]
    )

    results: list[Ec2InstanceTypeSpecs] = []

    for page in pages:
        for instance_info in page.get(
            "InstanceTypes", []
        ):
            specs = _parse_instance_type_specs(
                instance_info
            )

            if specs is None:
                continue

            # Verify the family ourselves, even though AWS
            # already applies a server-side filter.
            instance_family, separator, _ = (
                specs.instance_type.partition(".")
            )

            if (
                not separator
                or instance_family != family
            ):
                continue

            results.append(specs)

    # A consistent ordering makes results predictable
    # regardless of AWS pagination order.
    return sorted(
        results,
        key=lambda specs: specs.instance_type,
    )


def is_instance_type_offered_in_az(
    ec2_client: Any,
    instance_type: str,
    availability_zone: str | None,
) -> bool:
    """Check whether an EC2 instance type is offered in an AZ.

    Right-sizing recommendations should not suggest an instance
    type that AWS does not offer in the current Availability Zone.

    Returns:
        True: The instance type is offered in the requested AZ.
        False: The type is not offered, or the AZ is unknown.

    AWS API errors propagate instead of being silently ignored.

    Note: An offering does not guarantee sufficient capacity
    is currently available to launch the instance.
    """

    # Without a valid instance type or Availability Zone,
    # we cannot establish whether the replacement is offered.
    if not instance_type or not availability_zone:
        return False

    request = {
        "LocationType": "availability-zone",
        "Filters": [
            {
                "Name": "instance-type",
                "Values": [instance_type],
            },
            {
                "Name": "location",
                "Values": [availability_zone],
            },
        ],
    }

    while True:
        # Query AWS for instance types offered in this AZ.
        response = ec2_client.describe_instance_type_offerings(
            **request
        )

        offerings = response.get(
            "InstanceTypeOfferings",
            [],
        )

        # Verify both the instance type and AZ explicitly.
        # Never assume the API returned the expected offering.
        for offering in offerings:
            if (
                offering.get("InstanceType") == instance_type
                and offering.get("Location") == availability_zone
            ):
                return True

        # AWS can paginate API results. Continue checking
        # until a match is found or no more pages remain.
        next_token = response.get("NextToken")

        if not next_token:
            return False

        request["NextToken"] = next_token
