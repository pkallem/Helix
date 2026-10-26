from datetime import datetime

import pytest

from tidewatch.importer import import_csv
from tidewatch.readings import read, record


def test_import_next_to_strict_record(tmp_path):
    source, path = tmp_path / "old.csv", tmp_path / "gauges.log"
    source.write_text("station,time,level\nHOOK,2024-11-03 06:10,1.35\n")
    assert import_csv(source, path) == 1
    with pytest.raises(ValueError):
        record(path, "HOOK", 1.0, datetime(2024, 11, 3))
    assert [r["at"].utcoffset().total_seconds() for r in read(path)] == [0]
