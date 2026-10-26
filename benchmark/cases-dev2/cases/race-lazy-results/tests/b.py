from racebook.announcer import headline
from racebook.results import Result


def test_median():
    results = [Result(n, f"runner {n}", "", 2400 + 60 * n) for n in (4, 1, 3, 2)]
    assert headline(results) == "4 runners have finished, runner 1 leads. Half of them took 0:42:00 or less."
