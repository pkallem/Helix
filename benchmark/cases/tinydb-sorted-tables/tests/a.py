def test_tables_are_sorted(db):
    for name in ("zebra", "ant", "mole"):
        db.table(name).insert({"a": 1})
    assert db.tables() == ["_default", "ant", "mole", "zebra"]
