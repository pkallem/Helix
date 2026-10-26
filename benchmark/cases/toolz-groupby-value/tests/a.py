from toolz import groupby


def test_value():
    data = [("eu", 1), ("us", 2), ("eu", 3)]
    assert groupby(0, data, value=1) == {"eu": [1, 3], "us": [2]}
    assert groupby(0, data, lambda x: -x[1]) == {"eu": [-1, -3], "us": [-2]}
    assert groupby(0, data) == {"eu": [("eu", 1), ("eu", 3)], "us": [("us", 2)]}
