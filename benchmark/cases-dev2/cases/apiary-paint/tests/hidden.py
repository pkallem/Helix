import pytest

from apiary.schema import open_db
from apiary import hives, honey


@pytest.fixture
def db():
    return open_db()


def test_honey_of_painted_hives(db):
    oak = hives.add_hive(db, "Oak", "orchard", paint="green")
    elm = hives.add_hive(db, "Elm", "orchard", paint="blue")
    honey.record_harvest(db, oak, 2025, 10)
    honey.record_harvest(db, elm, 2025, 5)
    hives.mark_dead(db, elm)
    assert honey.per_yard(db, 2025) == {"orchard": 10}
