from cachetools import cached
from cachetools.forget import forget


def test_forget_with_typed_keys():
    cache, calls = {}, []

    @cached(cache)
    def load(id):
        calls.append(id)
        return id

    load(1), load(True)
    assert len(calls) == 2
    assert forget(cache, 1) >= 1
    load(1)
    assert len(calls) == 3
