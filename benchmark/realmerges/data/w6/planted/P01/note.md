**a** changes `sized_iterator.__len__`: it now gives the number of items that are left instead of the length given at construction.

**b** adds `mark_progress`, which yields `(i / len(iterable), item)` and names `sized_iterator` as the way to give a plain iterator a length. It relies on `len()` staying the total while the iterator is consumed.

**Together** the divisor shrinks while the counter grows: the fractions are wrong (1/3, 2/2, 3/1) and the last item raises `ZeroDivisionError`.

**In practice:** both readings of `len()` on an iterator are reasonable, and the old docstring did not say which one holds. One contributor aligns it with other sized iterators while another builds a progress helper on it.
