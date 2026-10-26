import json
from datetime import datetime

from tidewatch.readings import read, record


def test_written_in_utc(tmp_path):
    path = tmp_path / "gauges.log"
    at = datetime.fromisoformat("2025-07-01T14:30:00+02:00")
    record(path, "HOOK", 1.0, at)
    assert json.loads(path.read_text())["at"] == "2025-07-01T12:30:00+00:00"
    assert [r["at"] for r in read(path)] == [at]
