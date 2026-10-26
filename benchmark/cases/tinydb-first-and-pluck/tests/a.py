from tinydb import TinyDB, where
from tinydb.storages import MemoryStorage
from tinydb.table import Document


def test_first():
    db = TinyDB(storage=MemoryStorage)
    assert db.table('t').first() is None
    db.table('t').insert_multiple([Document({'n': 1}, 7), Document({'n': 1}, 3), Document({'n': 2}, 1)])
    assert db.table('t').first(where('n') == 1).doc_id == 3
    assert db.table('t').first().doc_id == 1
    assert db.table('t').first(where('n') == 9) is None
