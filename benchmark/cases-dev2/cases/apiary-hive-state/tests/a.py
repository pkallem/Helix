import pytest

from apiary.schema import open_db
from apiary import hives


@pytest.fixture
def db():
    return open_db()


def test_sold_hive(db):
    oak, elm, fir = (hives.add_hive(db, name, "orchard") for name in ("Oak", "Elm", "Fir"))
    hives.mark_sold(db, oak)
    hives.mark_dead(db, elm)
    assert hives.living(db, "orchard") == ["Fir"]
    assert [s for s, in db.execute("SELECT state FROM hives ORDER BY id")] == ["sold", "dead", "kept"]
