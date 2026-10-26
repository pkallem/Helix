**a** makes `len()` of a `sized_iterator` count down as items are consumed.

**b** adds `mark_progress`, which yields `(fraction_done, item)` for an iterable with a length.

**Compatible because** b reads the length once, before the first item is consumed. At that moment the total and the remaining length are the same.
