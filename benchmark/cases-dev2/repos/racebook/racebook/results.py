from dataclasses import dataclass

from .clock import parse_time


@dataclass(frozen=True)
class Result:
    bib: int
    runner: str
    club: str
    time: int


def load_results(path):
    """The results in a file with the tab separated columns bib, runner, club and time."""
    text = open(path, encoding="utf-8").read()
    results = []
    for row in text.splitlines():
        bib, runner, club, time = row.split("\t")
        results.append(Result(int(bib), runner, club, parse_time(time)))
    return results
