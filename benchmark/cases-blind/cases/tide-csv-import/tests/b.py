from datetime import datetime, timezone

from tidewatch.importer import import_csv
from tidewatch.readings import read


def test_import(tmp_path):
    source = tmp_path / "old.csv"
    source.write_text("station,time,level\nHOOK,2024-11-03 06:10,1.35\nHOOK,2024-11-03 06:20,1.4\n")
    path = tmp_path / "gauges.log"
    assert import_csv(source, path) == 2
    first, second = read(path)
    assert first == {"station": "HOOK", "level": 1.35, "at": datetime(2024, 11, 3, 6, 10, tzinfo=timezone.utc)}
    assert second["level"] == 1.4
