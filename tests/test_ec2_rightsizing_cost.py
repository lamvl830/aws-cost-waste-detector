
"""Tests for EC2 right-sizing savings calculations."""

import pytest

from aws_cost_waste_detector.ec2_cost import (
    estimate_ec2_rightsizing_monthly_savings,
)


def test_cheaper_instance_produces_monthly_savings():
    """A cheaper instance should produce positive savings."""
    savings = estimate_ec2_rightsizing_monthly_savings(
        current_hourly_price=0.384,
        candidate_hourly_price=0.192,
    )

    assert savings == 140.16


def test_equal_prices_produce_no_savings():
    """Identical prices do not offer cost savings."""
    savings = estimate_ec2_rightsizing_monthly_savings(
        current_hourly_price=0.192,
        candidate_hourly_price=0.192,
    )

    assert savings == 0.0


def test_more_expensive_candidate_produces_no_savings():
    """A more expensive alternative is not a savings opportunity."""
    savings = estimate_ec2_rightsizing_monthly_savings(
        current_hourly_price=0.192,
        candidate_hourly_price=0.384,
    )

    assert savings == 0.0


def test_missing_current_price_returns_none():
    """Unknown current cost must not be treated as zero."""
    savings = estimate_ec2_rightsizing_monthly_savings(
        current_hourly_price=None,
        candidate_hourly_price=0.192,
    )

    assert savings is None


def test_missing_candidate_price_returns_none():
    """Do not invent savings when candidate pricing is unavailable."""
    savings = estimate_ec2_rightsizing_monthly_savings(
        current_hourly_price=0.384,
        candidate_hourly_price=None,
    )

    assert savings is None


def test_custom_monthly_hours():
    """Allow callers to customize the monthly usage estimate."""
    savings = estimate_ec2_rightsizing_monthly_savings(
        current_hourly_price=0.384,
        candidate_hourly_price=0.192,
        hours_per_month=100,
    )

    assert savings == 19.20


def test_negative_price_is_rejected():
    """Negative AWS pricing is invalid."""
    with pytest.raises(ValueError):
        estimate_ec2_rightsizing_monthly_savings(
            current_hourly_price=-0.10,
            candidate_hourly_price=0.05,
        )


def test_nan_price_is_rejected():
    """NaN must not produce an invalid savings estimate."""
    with pytest.raises(ValueError):
        estimate_ec2_rightsizing_monthly_savings(
            current_hourly_price=float("nan"),
            candidate_hourly_price=0.05,
        )


def test_infinite_price_is_rejected():
    """Infinite pricing values must not produce savings estimates."""
    with pytest.raises(ValueError):
        estimate_ec2_rightsizing_monthly_savings(
            current_hourly_price=0.384,
            candidate_hourly_price=float("inf"),
        )


def test_invalid_monthly_hours_are_rejected():
    """The monthly usage period must be positive."""
    with pytest.raises(ValueError):
        estimate_ec2_rightsizing_monthly_savings(
            current_hourly_price=0.384,
            candidate_hourly_price=0.192,
            hours_per_month=0,
        )
