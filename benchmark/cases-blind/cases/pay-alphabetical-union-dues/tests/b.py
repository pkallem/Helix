from decimal import Decimal

from payrun.engine import run
from payrun.model import Employee


def test_dues_are_taken_and_not_taxed():
    pay = run(Employee("Jo", Decimal("12.50"), union_dues=Decimal(10)), 40)
    assert pay.taken["union_dues"] == 10
    assert pay.taken["tax"] == 45  # 20% of 500 - 25 - 10 - 240


def test_nobody_else_pays():
    assert "union_dues" not in run(Employee("May", Decimal("12.50")), 40).taken
