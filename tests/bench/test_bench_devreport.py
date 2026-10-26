import pytest

from helix.bench import devreport


def row(repo, label, risk):
    found = [{"risk": risk, "symbols": ["m.py::f"], "signals": [{"name": "return_changed", "value": risk}]}] if risk else []
    return {"case": f"{repo}-{label}-{risk}", "repo": repo, "label": label, "split": "dev", "late": {"full": {"risk": risk, "findings": found}}}


@pytest.mark.parametrize("split", ["blind", "heldout"])
def test_only_development_splits_are_reported(monkeypatch, split):
    monkeypatch.setattr("sys.argv", ["devreport", "dev", split])
    monkeypatch.setattr(devreport, "read", lambda path: pytest.fail("a result file was opened"))
    with pytest.raises(SystemExit):
        devreport.main()


def test_the_cut_is_chosen_without_the_repository_it_is_applied_to():
    rows = [row("one", "conflict", 0.9), row("one", "control", 0.6), row("two", "conflict", 0.3), row("two", "control", 0.0)]
    got = devreport.leave_one_repository_out(rows)
    assert got["cuts"] == {"one": 0.3, "two": 0.9}
    assert got["any_report"] == {"recall": "2/2", "false_alarms": "1/2", "f1": 0.8}
    assert got["cut_chosen_elsewhere"] == {"recall": "1/2", "false_alarms": "1/2", "f1": 0.5}


def test_joint_requirements_are_left_out():
    rows = [row(r, label, risk) for r in ("one", "two") for label, risk in (("conflict", 0.9), ("control", 0.0), ("joint", 0.9))]
    got = devreport.leave_one_repository_out(rows)
    assert got["cases"] == 4
    assert got["any_report"]["recall"] == "2/2"
