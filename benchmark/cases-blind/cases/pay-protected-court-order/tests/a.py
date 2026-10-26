from decimal import Decimal

from payrun.engine import run
from payrun.model import Employee


def test_deduction_is_reduced():
    pay = run(Employee("Al", Decimal("9.20")), 10)
    assert pay.taken == {"pension": 2}
    assert pay.net == 90


def test_deduction_is_dropped():
    pay = run(Employee("Al", Decimal(9)), 5)
    assert pay.taken == {}
    assert pay.net == 45


def test_ordinary_week():
    assert run(Employee("May", Decimal("12.50")), 40).net == Decimal("407.36")
