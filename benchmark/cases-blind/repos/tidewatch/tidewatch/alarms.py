"""Flood alarms: a limit in metres for every station."""

LIMITS = {"HOOK": 2.8, "DELFZIJL": 3.0}
DEFAULT_LIMIT = 2.5


def exceeded(readings, limits=LIMITS):
    """Readings at or above the limit of their station."""
    return [r for r in readings if r["level"] >= limits.get(r["station"], DEFAULT_LIMIT)]
