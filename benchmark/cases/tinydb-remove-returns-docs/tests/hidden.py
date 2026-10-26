from tinydb import TinyDB, where
from tinydb.audit import audited_remove


def test_log_survives_a_json_round_trip(tmp_path):
    with TinyDB(tmp_path / 'db.json') as db:
        db.table('items').insert_multiple([{'n': 1}, {'n': 2}])
        audited_remove(db.table('items'), where('n') == 2, db.table('log'))
        assert db.table('items').remove(where('n') == 1) == [{'n': 1}]
    with TinyDB(tmp_path / 'db.json') as db:
        assert db.table('log').all() == [{'table': 'items', 'removed': [2]}]
