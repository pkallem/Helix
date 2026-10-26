from decimal import Decimal

from payrun.engine import run
from payrun.model import Employee


def test_overtime():
    may = Employee("May", Decimal(10))
    assert run(may, 40).gross == 400
    assert run(may, 44).gross == 460
