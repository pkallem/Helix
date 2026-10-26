from tinydb import TinyDB, where
from tinydb.storages import MemoryStorage


def test_pluck():
    db = TinyDB(storage=MemoryStorage)
    db.insert_multiple([{'a': 1}, {'b': 2}, {'a': None, 'b': 3}])
    assert db.table('_default').pluck('a') == [1, None]
    assert db.table('_default').pluck('b', where('b') > 2) == [3]
