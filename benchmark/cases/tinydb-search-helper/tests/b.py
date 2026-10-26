import pytest

from tinydb import TinyDB, where
from tinydb.paging import paginate
from tinydb.storages import MemoryStorage


def test_paginate():
    t = TinyDB(storage=MemoryStorage).table('t')
    t.insert_multiple({'n': n} for n in range(5))
    cond = where('n') > 0
    assert [d['n'] for d in paginate(t, cond, 1, 3)] == [1, 2, 3]
    assert [d['n'] for d in paginate(t, cond, 2, 3)] == [4]
    assert paginate(t, cond, 3, 3) == []
    for page, size in ((0, 1), (1, 0)):
        with pytest.raises(ValueError):
            paginate(t, cond, page, size)
