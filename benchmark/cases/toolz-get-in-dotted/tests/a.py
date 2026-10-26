from toolz import get_in


def test_dotted():
    assert get_in("a.b", {"a": {"b": 1}}) == 1
    assert get_in("a.c", {"a": {"b": 1}}, 0) == 0
    assert get_in(["a", "b"], {"a": {"b": 1}}) == 1
