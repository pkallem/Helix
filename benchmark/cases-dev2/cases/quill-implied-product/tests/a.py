import pytest

from quillc import calc


@pytest.mark.parametrize("text, value", [("2x", 10), ("2(3 + 4)", 14), ("x(y + 1)", 15), ("(x + 1)(x - 1)", 24), ("1 + 2x", 11)])
def test_implied(text, value):
    assert calc(text, x=5, y=2) == value
