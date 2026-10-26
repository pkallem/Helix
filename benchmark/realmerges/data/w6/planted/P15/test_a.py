from pygments import lexers
from pygments.lexers._mapping import LEXERS


def test_cache_has_the_keys_of_the_mapping():
    lexers._lexer_cache.clear()
    cls = lexers.find_lexer_class("Transact-SQL")
    assert cls.__name__ == "TransactSqlLexer"
    assert lexers._lexer_cache["TransactSqlLexer"] is cls
    assert set(lexers._lexer_cache) <= set(LEXERS)


def test_lookups_agree():
    cls = lexers.TransactSqlLexer
    assert lexers.find_lexer_class("Transact-SQL") is cls
    assert lexers.find_lexer_class_by_name("tsql") is cls
    assert type(lexers.get_lexer_by_name("t-sql")) is cls
    assert type(lexers.get_lexer_for_mimetype("text/x-tsql")) is cls
    assert lexers.find_lexer_class_for_filename("x.py") is lexers.PythonLexer
    assert cls in set(lexers._iter_lexerclasses(plugins=False))
