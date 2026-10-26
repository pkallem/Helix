from apiary.breeding import ancestors
from apiary.hives import add_hive
from apiary.scale import gain, weigh
from apiary.schema import open_db


def test_both_after_reopening(tmp_path):
    open_db(tmp_path / "bees.db").close()
    db = open_db(tmp_path / "bees.db")
    oak = add_hive(db, "Oak", "orchard")
    twig = add_hive(db, "Twig", "orchard", split_from=oak)
    weigh(db, twig, "2026-05-01", 12)
    weigh(db, twig, "2026-06-01", 20)
    assert ancestors(db, "Twig") == ["Oak"] and gain(db, twig) == 8
