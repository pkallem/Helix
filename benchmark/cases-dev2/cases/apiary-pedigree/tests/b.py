import pytest

from apiary.schema import open_db
from apiary.hives import add_hive
from apiary.scale import gain, weigh


@pytest.fixture
def db():
    return open_db()


def test_gain(db):
    oak = add_hive(db, "Oak", "orchard")
    assert gain(db, oak) == 0
    for day, kilos in [("2026-05-20", 31), ("2026-05-01", 24), ("2026-05-20", 32.5)]:
        weigh(db, oak, day, kilos)
    assert gain(db, oak) == 8.5
