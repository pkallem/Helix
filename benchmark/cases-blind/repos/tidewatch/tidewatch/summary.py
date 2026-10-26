"""Figures derived from readings."""


def mean(readings):
    levels = [r["level"] for r in readings]
    return sum(levels) / len(levels)


def highest(readings):
    return max(readings, key=lambda r: r["level"])


def range_of(readings):
    levels = [r["level"] for r in readings]
    return round(max(levels) - min(levels), 3)
