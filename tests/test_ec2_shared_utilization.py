
"""Tests for sharing EC2 inventory and utilization between rules."""

from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

from aws_cost_waste_detector.ec2_idle import (
    Ec2Utilization,
    scan_idle_ec2,
)


NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


def make_instance():
    """Create a running On-Demand instance eligible for analysis."""
    return {
        "instance_id": "i-test123",
        "instance_type": "m5.2xlarge",
        "name": "test-server",
        "launch_time": NOW - timedelta(days=20),
        "availability_zone": "us-east-1a",
        "tenancy": "default",
        "platform_details": "Linux/UNIX",
        "instance_lifecycle": "on-demand",
    }


def make_utilization():
    """Create known metrics without calling AWS."""
    return Ec2Utilization(
        average_cpu_percent=10.0,
        maximum_cpu_percent=30.0,
        network_in_bytes=200 * 1024 * 1024,
        network_out_bytes=150 * 1024 * 1024,
        metric_coverage=0.95,
    )


def test_prefetched_instances_avoid_duplicate_discovery():
    """Use supplied inventory instead of calling DescribeInstances."""
    ec2_client = Mock()
    cloudwatch_client = Mock()
    cache = {}

    with patch(
        "aws_cost_waste_detector.ec2_idle.get_ec2_utilization",
        return_value=make_utilization(),
    ) as get_metrics:
        findings = list(
            scan_idle_ec2(
                ec2_client,
                cloudwatch_client,
                account_id="123456789012",
                region="us-east-1",
                instances=[make_instance()],
                utilization_cache=cache,
                now=NOW,
            )
        )

    # This instance is not idle.
    assert findings == []

    # Its metrics should still be reusable by another rule.
    assert cache["i-test123"] == make_utilization()

    # Inventory was supplied, so EC2 discovery is unnecessary.
    ec2_client.get_paginator.assert_not_called()

    # Only one CloudWatch utilization retrieval was needed.
    get_metrics.assert_called_once()


def test_cached_utilization_avoids_duplicate_cloudwatch_call():
    """Reuse previously fetched utilization for the same instance."""
    ec2_client = Mock()
    cloudwatch_client = Mock()

    cache = {
        "i-test123": Ec2Utilization(
            average_cpu_percent=2.0,
            maximum_cpu_percent=10.0,
            network_in_bytes=0,
            network_out_bytes=0,
            metric_coverage=0.95,
        )
    }

    with patch(
        "aws_cost_waste_detector.ec2_idle.get_ec2_utilization"
    ) as get_metrics:
        findings = list(
            scan_idle_ec2(
                ec2_client,
                cloudwatch_client,
                account_id="123456789012",
                region="us-east-1",
                instances=[make_instance()],
                utilization_cache=cache,
                now=NOW,
            )
        )

    # The cached metrics show an idle instance.
    assert len(findings) == 1
    assert findings[0].rule_id == "EC2_IDLE"

    # Neither EC2 discovery nor CloudWatch retrieval is repeated.
    ec2_client.get_paginator.assert_not_called()
    get_metrics.assert_not_called()
