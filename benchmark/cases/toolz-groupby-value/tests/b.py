from toolz.sandbox.ranking import top_by_group


def test_top_by_group():
    sales = [("eu", 3), ("us", 9), ("eu", 8), ("eu", 5), ("us", 1)]
    top = top_by_group(2, lambda s: s[0], lambda s: s[1], sales)
    assert {k: list(v) for k, v in top.items()} == {"eu": [("eu", 8), ("eu", 5)], "us": [("us", 9), ("us", 1)]}
