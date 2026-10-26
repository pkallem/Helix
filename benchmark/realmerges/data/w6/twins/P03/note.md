**b** makes the same change as in the planted item: `find_lexer_class` raises `ClassNotFound` for an unknown name instead of returning `None`.

**a** adds the same feature, but looks for the full name of the modeline in the loop over all lexer classes that `guess_lexer` uses anyway. It does not call `find_lexer_class`.

**Compatible because** nothing in the new code depends on how `find_lexer_class` reports an unknown name. An unknown file type ends the loop, and the text is analysed as before.
