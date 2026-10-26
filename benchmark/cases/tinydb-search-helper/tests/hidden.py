from tinydb import TinyDB, where
from tinydb.paging import paginate
from tinydb.storages import MemoryStorage


def test_pages_hold_documents():
    t = TinyDB(storage=MemoryStorage).table('t')
    t.insert_multiple({'n': n} for n in range(3))
    assert [d.doc_id for d in paginate(t, where('n') >= 0, 1, 2)] == [1, 2]
    assert t._make_document({'n': 0}, '4').doc_id == 4
