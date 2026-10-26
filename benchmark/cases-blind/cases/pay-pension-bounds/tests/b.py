from decimal import Decimal

from payrun.engine import run
from payrun.model import Employee


def test_upper_limit():
    ceo = Employee("Zed", Decimal(100))
    assert run(ceo, 10).taken["pension"] == 50
    assert run(ceo, 30).taken["pension"] == 50
    assert run(ceo, 30).taken["tax"] == Decimal("542.00")
