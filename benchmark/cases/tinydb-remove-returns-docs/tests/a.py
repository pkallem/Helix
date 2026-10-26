from tinydb import TinyDB, where
from tinydb.storages import MemoryStorage
from tinydb.table import Document


def make():
    db = TinyDB(storage=MemoryStorage)
    db.insert_multiple({'n': n} for n in range(4))
    return db


def test_remove_by_condition():
    db = make()
    removed = db.remove(where('n') >= 2)
    assert removed == [{'n': 2}, {'n': 3}]
    assert all(isinstance(d, Document) for d in removed)
    assert [d.doc_id for d in removed] == [3, 4]
    assert len(db) == 2


def test_remove_by_id():
    db = make()
    removed = db.remove(doc_ids=[1, 99])
    assert [(d.doc_id, dict(d)) for d in removed] == [(1, {'n': 0})]
