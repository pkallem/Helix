**b** makes `sort_together` return one empty tuple for each input when there is nothing to sort.

**a** adds `first_together`, which returns the first row of the sorted columns, or a default.

**Compatible because** a tests `any(columns)`: that is false for `[]` and for `[(), ()]` alike, and true as soon as there is one row, whatever its items are.
