from decimal import Decimal

from payrun.engine import run
from payrun.model import Employee
from payrun.payslip import year_to_date


def test_overtime_counts_to_date():
    may = Employee("May", Decimal(10))
    weeks = [run(may, 40), run(may, 44)]
    totals = year_to_date(weeks)
    assert totals["gross"] == 860
    assert totals["net"] == weeks[0].net + weeks[1].net
