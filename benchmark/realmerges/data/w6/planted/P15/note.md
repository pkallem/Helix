**a** changes the key of the module's cache of loaded lexers from the display name ("Transact-SQL") to the class name ("TransactSqlLexer"), which is also the key of `LEXERS`. All lookups in the module are adapted.

**b** adds `find_lexer_class_for_mimetype`, written after the pattern of the other lookups: it takes the display name from `LEXERS.values()`, loads the module if needed and reads the cache with that name.

**Together** the new function looks for the display name in a cache that has class names, and raises `KeyError` for each builtin lexer.

**In practice:** the same four lines are repeated in several lookups. A copy that is made on another branch is missed when the pattern changes.
