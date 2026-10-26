from datetime import datetime, timezone

import pytest

from tidewatch.__main__ import overview
from tidewatch.alarms import exceeded
from tidewatch.readings import read, record
from tidewatch.summary import highest, mean, range_of


def noon(day):
    return datetime(2025, 3, day, 12, tzinfo=timezone.utc)


@pytest.fixture
def log(tmp_path):
    path = tmp_path / "gauges.log"
    record(path, "HOOK", 1.25, noon(1))
    record(path, "DELFZIJL", 3.1, noon(1))
    record(path, "HOOK", 2.75, noon(2))
    return path


def test_round_trip(log):
    first = next(iter(read(log)))
    assert first == {"station": "HOOK", "level": 1.25, "at": noon(1)}


def test_one_station(log):
    assert [r["level"] for r in read(log, "HOOK")] == [1.25, 2.75]


def test_summary(log):
    assert mean(read(log, "HOOK")) == 2.0
    assert highest(read(log))["station"] == "DELFZIJL"
    assert range_of(read(log, "HOOK")) == 1.5


def test_alarms(log):
    assert [r["station"] for r in exceeded(read(log))] == ["DELFZIJL"]
    assert overview(log) == "3 readings, 1 above the limit"
