from cachetools import cached, keys


def test_types_are_kept_apart():
    calls = []

    @cached({})
    def f(x, y=0):
        calls.append((x, y))
        return x

    for x in (1, 1.0, True, 1):
        f(x)
    f(1, y=1)
    f(1, y=True)
    assert len(calls) == 5


def test_equal_calls_equal_keys():
    assert keys.hashkey("a", b=1, c=2) == keys.hashkey("a", c=2, b=1)
    assert keys.hashkey(1) != keys.hashkey(True)
    assert hash(keys.hashkey(1, a=2)) == hash(keys.hashkey(1, a=2))
