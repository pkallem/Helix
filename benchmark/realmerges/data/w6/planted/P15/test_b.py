import pytest

from pygments import lexers
from pygments.util import ClassNotFound


def test_class_for_mimetype():
    for mime, name in [
        ("text/x-tsql", "Transact-SQL"),
        ("Text/X-Python", "Python"),
        ("application/json; charset=utf-8", "JSON"),
    ]:
        cls = lexers.find_lexer_class_for_mimetype(mime)
        assert isinstance(cls, type)
        assert cls.name == name


def test_unknown_mimetype():
    with pytest.raises(ClassNotFound):
        lexers.find_lexer_class_for_mimetype("text/x-does-not-exist")
