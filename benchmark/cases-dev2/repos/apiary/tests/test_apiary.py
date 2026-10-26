import pytest

from apiary import hives, honey
from apiary.schema import open_db


@pytest.fixture
def db():
    return open_db()


def test_living_hives(db):
    hives.add_hive(db, "Oak", "orchard", queen="B12")
    elm = hives.add_hive(db, "Elm", "orchard", colour="blue")
    assert hives.colour_of(db, elm) == "blue"
    assert hives.living(db, "orchard") == ["Elm", "Oak"]
    hives.mark_dead(db, elm)
    assert hives.living(db, "orchard") == ["Oak"]


def test_honey(db):
    oak = hives.add_hive(db, "Oak", "orchard")
    honey.record_harvest(db, oak, 2025, 11.5)
    honey.record_harvest(db, oak, 2025, 8)
    assert honey.total(db, 2025) == 19.5 and honey.total(db, 2024) == 0


def test_opening_twice(tmp_path):
    open_db(tmp_path / "bees.db").close()
    assert hives.living(open_db(tmp_path / "bees.db"), "orchard") == []
