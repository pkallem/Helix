from __future__ import annotations

from decimal import Decimal

from .deductions import RULES
from .model import Employee, Pay
from .money import money


def run(employee: Employee, hours) -> Pay:
    """The pay of one employee for one week."""
    hours = Decimal(hours)
    pay = Pay(employee, hours, gross=money(employee.rate * hours))

    for name, rule in RULES.items():
        amount = money(rule(pay))
        if amount:
            pay.taken[name] = amount

    return pay
