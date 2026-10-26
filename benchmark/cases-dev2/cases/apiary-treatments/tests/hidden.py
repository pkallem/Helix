from apiary.health import record, treat
from apiary.hives import add_hive
from apiary.scale import gain, weigh
from apiary.schema import open_db


def test_both_tables_after_reopening(tmp_path):
    open_db(tmp_path / "bees.db").close()
    db = open_db(tmp_path / "bees.db")
    oak = add_hive(db, "Oak", "orchard")
    treat(db, oak, "2026-08-02", "formic acid")
    weigh(db, oak, "2026-08-02", 30)
    assert record(db, oak) == [("2026-08-02", "formic acid")] and gain(db, oak) == 0
