from tinydb import TinyDB, where
from tinydb.storages import MemoryStorage


def test_first_and_pluck_together():
    t = TinyDB(storage=MemoryStorage).table('t')
    t.insert_multiple([{'n': 5}, {'n': 6}])
    assert t.first(where('n') == 6)['n'] == t.pluck('n')[1]
