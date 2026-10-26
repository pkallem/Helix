def test_tables_is_immutable(db):
    db.table("a").insert({"x": 1})
    assert isinstance(db.tables(), frozenset) and "a" in db.tables()
