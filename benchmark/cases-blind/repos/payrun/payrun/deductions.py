"""The deductions. A rule gets the pay so far and returns the amount to take."""

from __future__ import annotations

from decimal import Decimal
from typing import Callable

from .model import Pay

RULES: dict[str, Callable[[Pay], Decimal]] = {}


def deduction(name: str):
    def register(rule):
        RULES[name] = rule
        return rule

    return register


@deduction("pension")
def pension(pay: Pay) -> Decimal:
    """Five percent of the gross."""
    rate = Decimal("0.05")
    basis = pay.gross
    return basis * rate


TAX_FREE = Decimal(240)


@deduction("tax")
def tax(pay: Pay) -> Decimal:
    """Twenty percent of the gross above the weekly allowance; pension contributions are not taxed."""
    exempt = pay.taken.get("pension", Decimal(0))
    taxable = pay.gross - exempt - TAX_FREE
    return max(taxable, Decimal(0)) * Decimal("0.20")


@deduction("national_insurance")
def national_insurance(pay: Pay) -> Decimal:
    """Eight percent of the gross above the threshold."""
    return max(pay.gross - Decimal(242), Decimal(0)) * Decimal("0.08")
