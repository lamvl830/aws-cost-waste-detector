
"""Tests for displaying oversized EC2 findings in HTML reports."""

from aws_cost_waste_detector.html_report import (
    _build_console_url,
    render_html_report,
)


def make_oversized_finding():
    """Create an example right-sizing finding."""
    return {
        "rule_id": "EC2_OVERSIZED",
        "account_id": "123456789012",
        "region": "us-east-1",
        "resource_id": "i-test123",
        "resource_type": "AWS::EC2::Instance",
        "severity": "LOW",
        "priority_label": "LOW",
        "age_days": 7,
        "estimated_monthly_savings": 140.16,
        "recommendation": (
            "Review the smaller instance type and verify "
            "memory utilization and workload compatibility."
        ),
        "metadata": {
            "instance_type": "m5.2xlarge",
            "candidate_instance_type": "m5.xlarge",
            "requires_workload_review": True,
        },
    }


def test_oversized_finding_links_to_ec2_console():
    """Right-sizing findings should link to the EC2 instance."""
    finding = make_oversized_finding()

    url = _build_console_url(finding)

    assert url is not None
    assert "region=us-east-1" in url
    assert "instanceId=i-test123" in url


def test_report_displays_oversized_rule_and_candidate():
    """Users should see which replacement produced the estimate."""
    finding = make_oversized_finding()

    html = render_html_report(
        account_id="123456789012",
        region="us-east-1",
        findings=[finding],
        summary={
            "total_findings": 1,
            "total_monthly_savings": 140.16,
            "total_annual_savings": 1681.92,
        },
    )

    assert "EC2_OVERSIZED" in html
    assert "m5.2xlarge" in html
    assert "m5.xlarge" in html
    assert "$140.16" in html

    # The user must know the replacement requires review.
    assert "workload compatibility" in html


def test_candidate_instance_type_is_html_escaped():
    """Finding metadata must not inject arbitrary HTML."""
    finding = make_oversized_finding()

    finding["metadata"]["candidate_instance_type"] = (
        "<script>alert('test')</script>"
    )

    html = render_html_report(
        account_id="123456789012",
        region="us-east-1",
        findings=[finding],
        summary={
            "total_findings": 1,
            "total_monthly_savings": 140.16,
            "total_annual_savings": 1681.92,
        },
    )

    assert "<script>alert('test')</script>" not in html
    assert "&lt;script&gt;" in html
