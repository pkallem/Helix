import pytest

from apiary.schema import open_db
from apiary import hives


@pytest.fixture
def db():
    return open_db()


def test_split(db):
    oak = hives.add_hive(db, "Oak", "orchard", queen="B12")
    twig = hives.split(db, oak, "Twig")
    assert hives.queen_of(db, twig) == "B12"
    assert hives.living(db, "orchard") == ["Oak", "Twig"]
    assert db.execute("SELECT split_from FROM hives WHERE id = ?", [twig]).fetchone()[0] == oak
