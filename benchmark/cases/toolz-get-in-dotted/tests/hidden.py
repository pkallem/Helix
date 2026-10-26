from toolz.sandbox.records import pluck_in


def test_dotted_pluck():
    assert list(pluck_in("a.b", [{"a": {"b": 1}}, {}])) == [1, None]
