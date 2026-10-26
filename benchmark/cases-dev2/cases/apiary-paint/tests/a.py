import pytest

from apiary.schema import open_db
from apiary import hives


@pytest.fixture
def db():
    return open_db()


def test_paint(db):
    assert hives.paint_of(db, hives.add_hive(db, "Oak", "orchard", paint="green")) == "green"
    assert hives.paint_of(db, hives.add_hive(db, "Elm", "orchard")) == "white"
