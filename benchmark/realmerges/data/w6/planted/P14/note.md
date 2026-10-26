**b** changes the meaning of the `sep` argument that `_main` hands to `_pprint_file`: it is now plain text and is escaped there, so that `-s "|"` works. The default is `None` for whitespace.

**a** adds the option `--tabs`, which sets `sep` to the regular expression ` *\t *`, so that spaces inside a cell are kept and spaces next to a tab are dropped.

**Together** the expression is escaped and never matches. With `--tabs` each line becomes one single cell.

**In practice:** both options go through the same argument of a private function, and a string does not show whether it is a pattern.
