def test_drop_tables_except(db):
    db.table("cache").insert({"a": 1})
    db.table("users").insert({"a": 1})
    assert set(db.drop_tables_except("users", "nope")) == {"_default", "cache"}
    assert set(db.tables()) == {"users"}
