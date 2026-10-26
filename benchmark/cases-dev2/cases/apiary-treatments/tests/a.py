import pytest

from apiary.schema import open_db
from apiary.health import record, treat
from apiary.hives import add_hive


@pytest.fixture
def db():
    return open_db()


def test_record(db):
    oak = add_hive(db, "Oak", "orchard")
    treat(db, oak, "2026-08-02", "formic acid")
    treat(db, oak, "2026-01-05", "oxalic acid")
    assert record(db, oak) == [("2026-01-05", "oxalic acid"), ("2026-08-02", "formic acid")]
