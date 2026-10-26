from decimal import Decimal

from payrun.engine import run
from payrun.model import Employee
from payrun.money import money
from payrun.payslip import render

MAY = Employee("May", Decimal("12.50"))


def test_money():
    assert money("2.345") == Decimal("2.35")


def test_week():
    pay = run(MAY, 40)
    assert pay.gross == 500
    assert pay.taken == {"pension": 25, "tax": 47, "national_insurance": Decimal("20.64")}
    assert pay.net == Decimal("407.36")


def test_short_week_pays_no_tax():
    assert set(run(MAY, 16).taken) == {"pension"}


def test_payslip():
    text = render(run(MAY, 40)).splitlines()
    assert text[0] == "May"
    assert text[1].split() == ["Gross", "500.00"]
    assert text[-1].split() == ["Net", "407.36"]
    assert len(text) == 6
