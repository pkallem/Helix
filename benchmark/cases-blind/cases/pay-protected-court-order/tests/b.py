from decimal import Decimal

from payrun.engine import run
from payrun.model import Employee


def test_full_amount():
    pay = run(Employee("Bo", Decimal(10), court_order=Decimal(320)), 40)
    assert pay.taken["court_order"] == 320
    assert pay.net == Decimal("19.36")


def test_all_that_remains():
    pay = run(Employee("Bo", Decimal(10), court_order=Decimal(900)), 40)
    assert pay.net == 0


def test_no_order():
    assert "court_order" not in run(Employee("May", Decimal("12.50")), 40).taken
