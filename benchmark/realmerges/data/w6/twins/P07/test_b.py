from unittest import mock

from identify import extensions
from identify import identify


class CountingDict(dict):
    lookups = 0

    def __contains__(self, key):
        self.lookups += 1
        return super().__contains__(key)


def test_repeated_names_are_looked_up_once():
    names = CountingDict(extensions.NAMES)
    with mock.patch.object(extensions, 'NAMES', names):
        first = identify.tags_from_filename('one/some_module.py')
        lookups = names.lookups
        second = identify.tags_from_filename('two/some_module.py')
    assert first == second == {'text', 'python'}
    assert lookups > 0
    assert names.lookups == lookups


def test_other_names():
    assert identify.tags_from_filename('a/Dockerfile') == {'text', 'dockerfile'}
    assert identify.tags_from_filename('a/unknown') == set()
