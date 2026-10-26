import pytest

from apiary.schema import open_db
from apiary import hives, honey


@pytest.fixture
def db():
    return open_db()


def test_honey_of_sold_hives_still_counts(db):
    oak, elm = hives.add_hive(db, "Oak", "orchard"), hives.add_hive(db, "Elm", "orchard")
    honey.record_harvest(db, oak, 2025, 10)
    honey.record_harvest(db, elm, 2025, 5)
    hives.mark_sold(db, oak)
    hives.mark_dead(db, elm)
    assert honey.per_yard(db, 2025) == {"orchard": 10}
