import pytest

from pygments.lexers import find_lexer_class
from pygments.util import ClassNotFound


def test_unknown_name_raises():
    for name in ["no such lexer", "python", ""]:
        with pytest.raises(ClassNotFound):
            find_lexer_class(name)


def test_known_name():
    assert find_lexer_class("Python").__name__ == "PythonLexer"
    assert find_lexer_class("Elm").__name__ == "ElmLexer"
