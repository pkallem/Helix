from decimal import Decimal

from payrun.engine import run
from payrun.model import Employee
from payrun.payslip import render


def test_alphabetical():
    pay = run(Employee("May", Decimal("12.50")), 40)
    assert list(pay.taken) == ["national_insurance", "pension", "tax"]
    assert pay.net == Decimal("407.36")
    assert [row.split()[0] for row in render(pay).splitlines()[2:]] == ["National", "Pension", "Tax", "Net"]
