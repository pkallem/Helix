import pytest

from apiary.schema import open_db
from apiary import hives


@pytest.fixture
def db():
    return open_db()


def test_search(db):
    oak = hives.add_hive(db, "Oak", "orchard", queen="b-12")
    hives.add_hive(db, "Elm", "orchard")
    assert hives.queen_of(db, oak) == "B12"
    assert hives.hives_of_queen(db, "B 12") == ["Oak"]
    assert hives.hives_of_queen(db, "C1") == []
