from inflection import count_noun


def test_count_noun():
    assert [count_noun(n, "post") for n in (0, 1, 2, -1)] == ["0 posts", "1 post", "2 posts", "-1 post"]
    assert count_noun(3, "person") == "3 people"
    assert count_noun(3, "sheep") == "3 sheep"
