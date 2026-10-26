import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "benchmark"))

from realmerges import common, report  # noqa: E402


def test_intervals_match_published_values():
    assert report.wilson(0, 300) == pytest.approx((0, 0.01264), abs=1e-4)
    assert report.wilson(5, 10) == pytest.approx((0.2366, 0.7634), abs=1e-4)
    assert report.exact(0, 300) == pytest.approx((0, 0.01222), abs=1e-4)


def test_bootstrap_is_wide_when_one_project_has_all_the_positives():
    groups = {"a": [True] * 10, **{f"p{i}": [False] * 10 for i in range(9)}}
    low, high = report.bootstrap(groups, 2000)
    assert low == 0 and high >= 0.3 > report.wilson(10, 100)[1]


def test_auroc_counts_ties_as_half():
    assert report.auroc([1, 0.5], [0.5, 0]) == pytest.approx(0.875)
    assert report.auroc([], [1]) is None


def test_records_survive_a_torn_line(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "DATA", tmp_path)
    common.append("x", {"a": 1})
    with (tmp_path / "x.jsonl").open("a") as f:
        f.write('{"a": 2, "b')
    common.append("x", {"a": 3})
    assert common.load("x") == [{"a": 1}, {"a": 3}]


def test_a_merge_that_equals_a_parent_is_not_in_the_denominator():
    left_out = {r["sha"] for r in common.load("contained")}
    usable = [r for r in common.load("merges") if r["class"] != "unusable"]
    s = report.summary()
    assert s["left_out_merge_equals_a_parent"] == sum(r["sha"] in left_out for r in usable) == 1
    assert (s["usable"]["x"], s["usable"]["n"]) == (12, 380)
