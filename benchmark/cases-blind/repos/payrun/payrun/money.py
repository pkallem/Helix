from decimal import ROUND_HALF_UP, Decimal

PENNY = Decimal("0.01")


def money(value) -> Decimal:
    """Round to whole pence."""
    return Decimal(value).quantize(PENNY, rounding=ROUND_HALF_UP)
