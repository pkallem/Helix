import pytest

import tabulate as T

TABLE = [["foo", 1], ["spam", 23]]


def test_unknown_format_is_an_error():
    for name in ["w6_unknown", "Grid", None]:
        with pytest.raises(ValueError):
            T.tabulate(TABLE, tablefmt=name)


def test_known_formats():
    for name in T.tabulate_formats:
        assert "spam" in T.tabulate(TABLE, tablefmt=name)
    separated = T.simple_separated_format(";")
    assert T.tabulate(TABLE, tablefmt=separated) == "foo ; 1\nspam;23"
