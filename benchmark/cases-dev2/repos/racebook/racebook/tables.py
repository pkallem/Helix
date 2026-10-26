from collections import Counter


def ranking(results):
    return [r.runner for r in sorted(results, key=lambda r: r.time)]


def club_sizes(results):
    return dict(Counter(r.club for r in results))
