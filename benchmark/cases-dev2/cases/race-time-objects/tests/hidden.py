from datetime import timedelta

from racebook.limits import load_limits, within_limit
from racebook.results import Result


def test_limit_applies_to_time_objects(tmp_path):
    path = tmp_path / "limits.txt"
    path.write_text("mile 0:10\n")
    results = [Result(1, "Ana", "", timedelta(minutes=9)), Result(2, "Bo", "", timedelta(minutes=11))]
    assert within_limit(results, load_limits(path)["mile"]) == ["Ana"]
