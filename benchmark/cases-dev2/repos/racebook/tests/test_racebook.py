from racebook.announcer import announce, headline
from racebook.clock import parse_time, show_time
from racebook.results import load_results
from racebook.tables import club_sizes, ranking


def test_show_time():
    assert show_time(3750) == "1:02:30"


def test_order_of_times():
    assert parse_time("0:59:59") < parse_time("1:00:00")


def test_tables(results_file):
    assert ranking(load_results(results_file)) == ["Tom", "Noor", "Lea"]
    assert club_sizes(load_results(results_file)) == {"Harriers": 2, "Striders": 1}


def test_announcement(results_file):
    assert announce(results_file).startswith("3 runners have finished, Tom leads.")
    assert headline([]) == "Nobody has finished yet."
