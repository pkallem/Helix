import more_itertools as mi


def test_length_counts_down():
    it = mi.sized_iterator((x * x for x in range(4)), 4)
    lengths = [len(it)]
    for _ in it:
        lengths.append(len(it))
    assert lengths == [4, 3, 2, 1, 0]


def test_partly_consumed():
    it = mi.sized_iterator(iter('abcde'), 5)
    assert next(it) == 'a'
    assert len(it) == 4
    assert list(it) == list('bcde')


def test_understated_length_is_never_negative():
    it = mi.sized_iterator(iter('abc'), 2)
    assert list(it) == list('abc')
    assert len(it) == 0
