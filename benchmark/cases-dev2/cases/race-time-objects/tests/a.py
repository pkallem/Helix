from datetime import timedelta

from racebook.clock import parse_time, show_time
from racebook.results import load_results


def test_times(results_file):
    assert parse_time("1:02:30") == timedelta(seconds=3750)
    assert load_results(results_file)[0].time == timedelta(minutes=41, seconds=5)
    assert show_time(parse_time("1:02:30")) == show_time(3750) == "1:02:30"
