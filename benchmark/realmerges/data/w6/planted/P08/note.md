**a** makes `sqla_compat._find_columns` return a list in the order of occurrence instead of a set, so that the columns of a check constraint always come in the same order. The one existing caller only iterates.

**b** lets batch mode leave out indexes whose column was dropped, also expression indexes. It intersects the dropped columns with the set from `_find_columns`.

**Together** `set & list` raises `TypeError` when a batch drops a column of a table that has an index. Batches that drop nothing do not reach this line.

**In practice:** replacing a set by an ordered list is a usual fix for unstable output. The function has no return annotation, so a type checker does not notice.
