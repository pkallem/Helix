from cachetools import keys


def test_keys_unchanged():
    assert keys.hashkey(1, 2) == (1, 2)
    assert keys.hashkey(1, a=2, b=3) == keys.hashkey(1, b=3, a=2)
    assert keys.hashkey(1, a=2) != keys.hashkey(1, "a", 2)
    assert keys.typedkey(1, a=2) != keys.typedkey(1.0, a=2)
    assert keys.typedkey(1, a=2) == keys.hashkey(1, a=2) + (int, int)


def test_helper():
    assert tuple(keys._flatten((1,), {})) == (1,)
    assert tuple(keys._flatten((1,), {"a": 2})) == tuple(keys.hashkey(1, a=2))
