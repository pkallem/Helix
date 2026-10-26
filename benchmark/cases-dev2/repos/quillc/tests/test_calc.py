import pytest

from quillc import ParseError, calc


@pytest.mark.parametrize("text, value", [
    ("1 + 2 * 3", 7), ("(1 + 2) * 3", 9), ("8 / 4 / 2", 1), ("-x + 1", -4), ("--2", 2),
])
def test_values(text, value):
    assert calc(text, x=5) == value


@pytest.mark.parametrize("text", ["1 +", "(1", "2 3", "* 4", ""])
def test_errors(text):
    with pytest.raises(ParseError):
        calc(text)
