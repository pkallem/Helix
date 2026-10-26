import pytest

from apiary.schema import open_db
from apiary import hives


@pytest.fixture
def db():
    return open_db()


def test_queen_is_in_one_hive(db):
    hives.add_hive(db, "Oak", "orchard", queen="B12")
    with pytest.raises(hives.QueenTaken):
        hives.add_hive(db, "Elm", "heath", queen="B12")
    hives.add_hive(db, "Fir", "heath")
    hives.add_hive(db, "Ash", "heath")
    assert hives.living(db, "heath") == ["Ash", "Fir"]
