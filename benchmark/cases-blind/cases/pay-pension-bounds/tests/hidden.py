from decimal import Decimal

from payrun.engine import run
from payrun.model import Employee


def test_whole_range():
    zed = Employee("Zed", Decimal(10))
    contributions = [run(zed, h).taken.get("pension", 0) for h in (11, 12, 100, 101, 160)]
    assert contributions == [0, 6, 50, 50, 50]
