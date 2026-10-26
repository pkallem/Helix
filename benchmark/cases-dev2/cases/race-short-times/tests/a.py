from racebook.clock import parse_time


def test_new_formats():
    assert parse_time("41:05") == parse_time("0:41:05") == 2465
    assert parse_time("41:05.1") == 2466
    assert parse_time("1:02:30.0") == 3750
