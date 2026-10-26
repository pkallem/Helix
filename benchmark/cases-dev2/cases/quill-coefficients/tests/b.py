import pytest

from quillc import calc


def test_calls():
    assert calc("max(1, 2 * 3) + abs(-x)", x=4) == 10
    assert calc("sqrt(min(9, 16))") == 3


def test_unknown_function():
    with pytest.raises(NameError):
        calc("nope(1)")
