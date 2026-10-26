import more_itertools as mi


def test_sequence():
    assert list(mi.mark_progress('ABCD')) == [
        (0.25, 'A'),
        (0.5, 'B'),
        (0.75, 'C'),
        (1.0, 'D'),
    ]


def test_empty():
    assert list(mi.mark_progress([])) == []


def test_sized_iterator():
    squares = mi.sized_iterator((x * x for x in range(4)), 4)
    assert list(mi.mark_progress(squares)) == [
        (0.25, 0),
        (0.5, 1),
        (0.75, 4),
        (1.0, 9),
    ]
