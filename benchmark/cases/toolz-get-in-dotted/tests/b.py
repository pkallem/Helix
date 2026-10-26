from toolz.sandbox.records import pluck_in


def test_messy_records():
    records = [{"owner": {"name": "ann"}}, {"owner": "bob"}, {"owner": None}, {}]
    assert list(pluck_in(["owner", "name"], records, default="?")) == ["ann", "?", "?", "?"]
