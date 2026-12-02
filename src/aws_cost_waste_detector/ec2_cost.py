"""EC2 cost estimation helpers."""

from math import isfinite

DEFAULT_HOURS_PER_MONTH = 730


def estimate_monthly_ec2_cost(
    hourly_price: float,
    *,
    hours_per_month: int = DEFAULT_HOURS_PER_MONTH,
) -> float:
    """
    Estimate monthly EC2 compute cost from an hourly On-Demand price.

    AWS months vary in length, so the detector uses approximately
    730 hours per month for consistent savings estimates.
    """
    if hourly_price < 0:
        raise ValueError(
            "hourly_price cannot be negative"
        )

    if hours_per_month <= 0:
        raise ValueError(
            "hours_per_month must be greater than zero"
        )

    return round(
        hourly_price * hours_per_month,
        2,
    )


def estimate_idle_ec2_monthly_savings(
    hourly_price: float,
    *,
    hours_per_month: int = DEFAULT_HOURS_PER_MONTH,
) -> float:
    """
    Estimate monthly savings for an idle EC2 instance.

    An idle-instance recommendation assumes the On-Demand compute charge
    could be avoided if the instance were stopped or terminated after review.

    Attached storage and other AWS charges are intentionally not included.
    """
    return estimate_monthly_ec2_cost(
        hourly_price,
        hours_per_month=hours_per_month,
    )


def estimate_ec2_rightsizing_monthly_savings(
    current_hourly_price: float | None,
    candidate_hourly_price: float | None,
    *,
    hours_per_month: int = DEFAULT_HOURS_PER_MONTH,
) -> float | None:
    """Estimate monthly EC2 savings from switching to a cheaper instance.

    Compare the current instance's hourly On-Demand price against
    the price of a potential replacement instance.

    Return:
    - Positive savings when the candidate is cheaper.
    - 0.0 when the candidate costs the same or more.
    - None when either price is unavailable.

    This function only compares compute pricing. It does not
    determine whether downsizing is safe for the workload.
    """

    # A monthly usage estimate must contain a positive number
    # of hours, regardless of whether pricing is available.
    if hours_per_month <= 0:
        raise ValueError(
            "hours_per_month must be greater than zero"
        )

    # Missing AWS pricing is unknown, not zero.
    # Never invent savings when a price lookup fails.
    if (
        current_hourly_price is None
        or candidate_hourly_price is None
    ):
        return None

    # Reject negative, NaN, and infinite prices to prevent
    # incorrect or misleading financial calculations.
    for price in (
        current_hourly_price,
        candidate_hourly_price,
    ):
        if not isfinite(price) or price < 0:
            raise ValueError(
                "EC2 hourly prices must be finite "
                "and non-negative"
            )

    # Calculate the hourly difference between the two instances.
    hourly_savings = (
        current_hourly_price
        - candidate_hourly_price
    )

    # An equally expensive or more expensive candidate
    # does not provide a compute cost-saving opportunity.
    if hourly_savings <= 0:
        return 0.0

    # Reuse our existing monthly cost calculation to keep
    # the 730-hour convention consistent across detectors.
    return estimate_monthly_ec2_cost(
        hourly_savings,
        hours_per_month=hours_per_month,
    )
