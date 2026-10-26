from tinydb import TinyDB, where
from tinydb.storages import MemoryStorage
from tinydb.table import Document, Table


def test_helper_is_used(monkeypatch):
    t = TinyDB(storage=MemoryStorage).table('t')
    t.insert_multiple([{'n': 1}, {'n': 2}])
    calls = []
    original = Table._make_document
    monkeypatch.setattr(Table, '_make_document',
                        lambda self, doc, doc_id: calls.append(1) or original(self, doc, doc_id))
    assert t.search(where('n') == 1)[0].doc_id == 1
    assert t.get(where('n') == 2).doc_id == 2
    assert [type(d) for d in t] == [Document, Document]
    assert len(calls) == 4
