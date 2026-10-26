"""The log of gauge readings: a text file with one JSON object per line."""

import json
from datetime import datetime


def record(path, station, level, at):
    """Append one reading. ``level`` is in metres, ``at`` is the datetime reported by the gauge."""
    entry = {"station": station, "level": level, "at": at.isoformat()}
    with open(path, "a", encoding="utf-8") as log:
        log.write(json.dumps(entry) + "\n")


def read(path, station=None):
    """The readings in the log, in the order they were written, optionally of one station only."""
    found = []
    with open(path, encoding="utf-8") as log:
        for line in log:
            entry = json.loads(line)
            if station is not None and entry["station"] != station:
                continue
            entry["at"] = datetime.fromisoformat(entry["at"])
            found.append(entry)
    return found
