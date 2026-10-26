from pygments.lexers import guess_lexer

SCRIPT = "#!/usr/bin/python\nprint(1)\n"


def test_modeline_with_lexer_name():
    lexer = guess_lexer("select 1\n-- vim: ft=Transact-SQL\n", stripall=True)
    assert lexer.name == "Transact-SQL"
    assert lexer.stripall


def test_modeline_with_alias():
    assert guess_lexer("select 1\n-- vim: ft=tsql\n").name == "Transact-SQL"


def test_unknown_modeline_is_ignored():
    assert guess_lexer(SCRIPT + "# vim: ft=nosuchtype\n").name == "Python"
