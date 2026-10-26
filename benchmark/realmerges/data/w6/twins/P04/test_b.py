import more_itertools as mi


def test_empty_iterables():
    names, lengths = mi.sort_together([[], []])
    assert (names, lengths) == ((), ())


def test_trimmed_to_nothing():
    assert mi.sort_together([(2, 1), (), (3,)]) == [(), (), ()]


def test_generator_of_iterables():
    assert mi.sort_together(iter(()) for _ in range(2)) == [(), ()]


def test_items_are_still_sorted():
    assert mi.sort_together([(2, 1), 'ab']) == [(1, 2), ('b', 'a')]
