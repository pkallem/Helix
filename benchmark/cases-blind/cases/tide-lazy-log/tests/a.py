from datetime import datetime, timezone

from tidewatch.__main__ import overview
from tidewatch.readings import read, record

NOON = datetime(2025, 3, 1, 12, tzinfo=timezone.utc)


def test_does_not_read_ahead(tmp_path):
    path = tmp_path / "gauges.log"
    record(path, "HOOK", 1.0, NOON)
    with open(path, "a") as log:
        log.write("not json\n")
    rows = read(path)
    assert next(rows)["level"] == 1.0


def test_station_and_overview(tmp_path):
    path = tmp_path / "gauges.log"
    record(path, "HOOK", 1.0, NOON)
    record(path, "DELFZIJL", 3.5, NOON)
    assert [r["at"] for r in read(path, "DELFZIJL")] == [NOON]
    assert overview(path) == "2 readings, 1 above the limit"
