from cachetools import cached
from cachetools.ignoring import ignoring


def test_ignoring():
    calls = []

    @cached({}, key=ignoring("session"))
    def load(id, session=None, full=False):
        calls.append(id)
        return id

    load(1, session="a")
    load(1, session="b")
    load(1, session="b", full=True)
    assert calls == [1, 1]
