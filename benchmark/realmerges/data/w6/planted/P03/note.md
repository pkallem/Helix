**b** changes how `find_lexer_class` reports an unknown name: it raises `ClassNotFound`, like the other lookup functions, and no longer returns `None`.

**a** lets `guess_lexer` accept the full name of a lexer in a vim modeline. If the file type is no alias, it calls `find_lexer_class` and goes on with the analysis of the text if the result is `None`.

**Together** a modeline with an unknown file type makes `guess_lexer` fail with `ClassNotFound`, although the text itself would have been recognised.

**In practice:** the return value `None` was never documented, so one author sees it as an oversight while another one reads the code and relies on it.
