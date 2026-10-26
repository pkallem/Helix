import pytest

from apiary.schema import open_db
from apiary.hives import add_hive, mark_dead
from apiary.honey import per_yard, record_harvest


@pytest.fixture
def db():
    return open_db()


def test_per_yard(db):
    oak, elm, fir = (add_hive(db, n, y) for n, y in [("Oak", "orchard"), ("Elm", "orchard"), ("Fir", "heath")])
    for hive, kilos in [(oak, 10), (elm, 5), (fir, 7), (oak, 2)]:
        record_harvest(db, hive, 2025, kilos)
    mark_dead(db, elm)
    assert per_yard(db, 2025) == {"orchard": 12, "heath": 7}
    assert per_yard(db, 2024) == {}
