import pytest

import tabulate as T

TABLE = [["foo", 1], ["spam", 23]]


def test_registered_format_is_used_by_name():
    T.register_format("w6_bars", T.simple_separated_format("|"))
    try:
        assert T.tabulate(TABLE, tablefmt="w6_bars") == "foo | 1\nspam|23"
    finally:
        T._table_formats.pop("w6_bars")


def test_only_table_formats_can_be_registered():
    with pytest.raises(TypeError):
        T.register_format("w6_wrong", "|")
