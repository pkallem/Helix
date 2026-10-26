from toolz import groupby


def test_groups_are_tuples():
    groups = groupby(len, ["a", "bb", "c"])
    assert groups == {1: ("a", "c"), 2: ("bb",)}
    assert hash(groups[1]) == hash(("a", "c"))
