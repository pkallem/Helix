import pytest

from apiary.schema import open_db
from apiary import hives


@pytest.fixture
def db():
    return open_db()


def test_splits_and_mistyped_numbers(db):
    oak = hives.add_hive(db, "Oak", "orchard", queen="B12")
    hives.split(db, oak, "Twig")
    with pytest.raises(hives.QueenTaken):
        hives.add_hive(db, "Elm", "heath", queen="B12")
