from cachetools import LRUCache, cached
from cachetools.forget import forget


def test_forget():
    cache = LRUCache(maxsize=10)

    @cached(cache)
    def load(id, part=None, full=False):
        return id, part, full

    load(7), load(7, "x"), load(7, full=True), load(8), load(8, 7)
    assert forget(cache, 7) == 3
    assert len(cache) == 2
    assert forget(cache, 8, 7) == 1
    assert forget(cache, 99) == 0
    assert len(cache) == 1
