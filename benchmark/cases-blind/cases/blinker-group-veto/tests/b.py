import pytest

from blinker import Signal, Veto


def test_permits():
    signal = Signal()

    def guard(sender, amount):
        if amount > 100:
            raise Veto("too much")

    signal.connect(guard)
    assert signal.permits("till", amount=5) is True
    assert signal.permits("till", amount=500) is False


def test_other_errors():
    signal = Signal()

    def broken(sender):
        raise ZeroDivisionError

    signal.connect(broken)
    with pytest.raises(Exception):
        signal.permits("till")
