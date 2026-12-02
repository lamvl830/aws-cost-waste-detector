
"""Tests for EC2 Availability Zone offering checks."""

from unittest.mock import Mock

import pytest

from aws_cost_waste_detector.ec2_instance_types import (
    is_instance_type_offered_in_az,
)


def test_instance_type_offered_in_az():
    """Accept a matching instance type and Availability Zone."""
    ec2_client = Mock()

    ec2_client.describe_instance_type_offerings.return_value = {
        "InstanceTypeOfferings": [
            {
                "InstanceType": "m5.xlarge",
                "LocationType": "availability-zone",
                "Location": "us-east-1a",
            }
        ]
    }

    result = is_instance_type_offered_in_az(
        ec2_client,
        "m5.xlarge",
        "us-east-1a",
    )

    assert result is True

    ec2_client.describe_instance_type_offerings.assert_called_once_with(
        LocationType="availability-zone",
        Filters=[
            {
                "Name": "instance-type",
                "Values": ["m5.xlarge"],
            },
            {
                "Name": "location",
                "Values": ["us-east-1a"],
            },
        ],
    )


def test_unavailable_instance_type_is_rejected():
    """No offering means the proposed replacement is unavailable."""
    ec2_client = Mock()

    ec2_client.describe_instance_type_offerings.return_value = {
        "InstanceTypeOfferings": [],
    }

    assert not is_instance_type_offered_in_az(
        ec2_client,
        "m5.xlarge",
        "us-east-1a",
    )


def test_mismatched_offering_is_rejected():
    """Do not accept an unrelated instance or AZ."""
    ec2_client = Mock()

    ec2_client.describe_instance_type_offerings.return_value = {
        "InstanceTypeOfferings": [
            {
                "InstanceType": "m5.large",
                "Location": "us-east-1b",
            }
        ]
    }

    assert not is_instance_type_offered_in_az(
        ec2_client,
        "m5.xlarge",
        "us-east-1a",
    )


def test_missing_az_is_rejected():
    """Never assume availability when the AZ is unknown."""
    ec2_client = Mock()

    assert not is_instance_type_offered_in_az(
        ec2_client,
        "m5.xlarge",
        None,
    )

    ec2_client.describe_instance_type_offerings.assert_not_called()


def test_aws_api_failure_is_not_silenced():
    """An API failure must not be mistaken for successful validation."""
    ec2_client = Mock()

    ec2_client.describe_instance_type_offerings.side_effect = (
        RuntimeError("AWS request failed")
    )

    with pytest.raises(RuntimeError):
        is_instance_type_offered_in_az(
            ec2_client,
            "m5.xlarge",
            "us-east-1a",
        )
