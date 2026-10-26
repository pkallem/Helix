**a** makes `sqla_compat._find_columns` return an ordered list instead of a set.

**b** lets batch mode leave out indexes whose column was dropped.

**Compatible because** b uses `dropped.intersection(...)`, which takes any iterable, where the operator `&` needs a set on both sides.
