from datetime import date, datetime

from tidewatch.readings import read, record
from tidewatch.summary import daily_extremes


def test_days_at_the_gauge(tmp_path):
    path = tmp_path / "gauges.log"
    for at, level in (("2025-03-01T12:00", 1.0), ("2025-03-01T20:00", 2.0), ("2025-03-02T06:00", 3.0)):
        record(path, "BRISBANE", level, datetime.fromisoformat(at + ":00+10:00"))
    assert daily_extremes(read(path)) == {date(2025, 3, 1): (1.0, 2.0), date(2025, 3, 2): (3.0, 3.0)}
