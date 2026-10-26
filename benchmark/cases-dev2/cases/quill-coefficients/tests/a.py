import pytest

from quillc import ParseError, calc


@pytest.mark.parametrize("text, value", [("2x", 10), ("2(3 + 4)", 14), ("(x + 1)(x - 1)", 24), ("1 + 2x", 11)])
def test_coefficients(text, value):
    assert calc(text, x=5) == value


def test_names_in_a_row():
    with pytest.raises(ParseError):
        calc("x y", x=5, y=2)
