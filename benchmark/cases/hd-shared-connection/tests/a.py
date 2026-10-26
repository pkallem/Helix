from helpdesk import db


def test_connections_are_reused(tmp_path):
    db.close_all()
    path = str(tmp_path / "t.db")
    first = db.connect(path)
    assert db.connect(path) is first
    assert db.connect() is db.connect() is not first
    db.close_all()
    assert db.connect(path) is not first
    db.close_all()
