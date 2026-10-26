import pytest

from blinker import Signal


def test_everybody_is_called():
    signal, called = Signal(), []

    def first(sender):
        called.append("first")
        raise ValueError("first")

    def second(sender):
        called.append("second")
        raise KeyError("second")

    def third(sender):
        called.append("third")

    for receiver in (first, second, third):
        signal.connect(receiver)
    with pytest.raises(ExceptionGroup) as info:
        signal.send("x")
    assert sorted(called) == ["first", "second", "third"]
    assert {type(e) for e in info.value.exceptions} == {ValueError, KeyError}
