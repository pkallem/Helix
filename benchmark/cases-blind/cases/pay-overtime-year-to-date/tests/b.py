from decimal import Decimal

from payrun.engine import run
from payrun.model import Employee
from payrun.payslip import render, year_to_date

MAY = Employee("May", Decimal("12.50"))


def test_totals():
    totals = year_to_date([run(MAY, 40), run(MAY, 16)])
    assert totals["gross"] == 700
    assert totals["pension"] == 35
    assert totals["tax"] == 47


def test_slip():
    slip = render(run(MAY, 40), [run(MAY, 40)]).splitlines()
    assert slip[-2].split() == ["Gross", "to", "date", "1000.00"]
    assert slip[-1].split() == ["Net", "to", "date", "814.72"]
    assert "date" not in render(run(MAY, 40))
