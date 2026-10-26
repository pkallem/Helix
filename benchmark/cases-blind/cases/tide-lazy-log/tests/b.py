from datetime import datetime, timezone

from tidewatch.readings import read, record
from tidewatch.summary import residuals


def test_residuals(tmp_path):
    path = tmp_path / "gauges.log"
    for hour, level in enumerate((1.0, 2.0, 3.3)):
        record(path, "HOOK", level, datetime(2025, 3, 1, hour, tzinfo=timezone.utc))
    record(path, "DELFZIJL", 9.0, datetime(2025, 3, 1, 5, tzinfo=timezone.utc))
    assert residuals(read(path, "HOOK")) == [-1.1, -0.1, 1.2]
