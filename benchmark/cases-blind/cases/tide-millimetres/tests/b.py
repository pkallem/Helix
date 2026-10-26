from datetime import datetime, timezone

from tidewatch.display import latest
from tidewatch.readings import record


def test_latest(tmp_path):
    path = tmp_path / "gauges.log"
    path.touch()
    assert latest(path) is None
    for minute in range(30):
        record(path, "HOOK", 1 + minute / 100, datetime(2025, 3, 1, 0, minute, tzinfo=timezone.utc))
    reading = latest(path)
    assert reading == {"station": "HOOK", "level": 1.29, "at": datetime(2025, 3, 1, 0, 29, tzinfo=timezone.utc)}
