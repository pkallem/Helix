import json
from datetime import datetime, timezone

from tidewatch.readings import read, record


def test_stored_as_whole_millimetres(tmp_path):
    path = tmp_path / "gauges.log"
    record(path, "HOOK", 0.4 + 0.8, datetime(2025, 3, 1, tzinfo=timezone.utc))
    assert "1200" in path.read_text() and "1.2" not in path.read_text()
    assert 1200 in json.loads(path.read_text()).values()
    assert [r["level"] for r in read(path)] == [1.2]
