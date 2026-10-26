import pytest

from apiary.schema import open_db
from apiary import hives


@pytest.fixture
def db():
    return open_db()


def test_line_of_a_queen(db):
    oak = hives.add_hive(db, "Oak", "orchard", queen="b 12")
    hives.split(db, oak, "Twig")
    assert hives.hives_of_queen(db, "b12") == ["Oak", "Twig"]
