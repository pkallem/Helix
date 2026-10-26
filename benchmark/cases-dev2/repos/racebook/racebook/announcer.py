"""What the speaker reads out."""
from .results import load_results


def headline(results):
    runners = 0
    winner = None
    for result in results:
        runners += 1
        if winner is None or result.time < winner.time:
            winner = result
    if winner is None:
        return "Nobody has finished yet."
    return f"{runners} runners have finished, {winner.runner} leads."


def announce(path):
    return headline(load_results(path))
