from cachetools import keys
from cachetools.ignoring import ignoring


def test_same_key_as_hashkey():
    assert ignoring("s")(1, a=2, s=3) == keys.hashkey(1, a=2)
    assert hash(ignoring("s")(1, a=2, s=3)) == hash(keys.hashkey(1, a=2))
