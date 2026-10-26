from racebook.limits import load_limits, within_limit
from racebook.results import load_results


def test_limit_with_the_new_mats(tmp_path):
    times, limits = tmp_path / "mile.tsv", tmp_path / "limits.txt"
    times.write_text("1\tAna\t\t10:00.0\n2\tBo\t\t10:00.2\n")
    limits.write_text("mile 0:10\n")
    assert within_limit(load_results(times), load_limits(limits)["mile"]) == ["Ana"]
