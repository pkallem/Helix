from tinydb import TinyDB, where
from tinydb.audit import audited_remove
from tinydb.storages import MemoryStorage


def test_audited_remove():
    db = TinyDB(storage=MemoryStorage)
    items, log = db.table('items'), db.table('log')
    items.insert_multiple({'n': n} for n in range(4))
    assert audited_remove(items, where('n') != 1, log) == 3
    assert log.all() == [{'table': 'items', 'removed': [1, 3, 4]}]
    assert items.all() == [{'n': 1}]


def test_nothing_removed():
    db = TinyDB(storage=MemoryStorage)
    assert audited_remove(db.table('items'), where('n') == 1, db.table('log')) == 0
    assert db.table('log').all() == []
