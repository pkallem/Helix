from decimal import Decimal

from payrun.engine import run
from payrun.model import Employee


def test_small_wages():
    ada = Employee("Ada", Decimal(10))
    assert run(ada, Decimal("11.9")).taken == {}
    assert run(ada, 12).taken == {"pension": 6}
