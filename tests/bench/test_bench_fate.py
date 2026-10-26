"""What became of a conflict, the patches that are kept, and the blind set that stays closed."""

import json

import pytest

from helix.bench import cases, live, report
from helix.bench.cases import Case, git, load_cases, materialize, repos
from helix.bench.conditions import CONDITIONS, VARIANTS, head_of, snapshot
from helix.bench.scripted import scripted


def test_the_blind_list_is_opened_only_for_the_blind_split(tmp_path, monkeypatch):
    blind = tmp_path / "blind"
    blind.mkdir()
    (blind / "repos.json").write_text("not json: whoever opens this fails")
    monkeypatch.setattr(cases, "BLIND", blind)
    assert "shopkit" in repos() and "shopkit" in repos("dev") and "shopkit" in repos("heldout")
    for split, name in (("dev", "shop-cents"), ("dev2", "press-cards")):
        case = load_cases(split, [name])[0]
        assert case.synthetic
        materialize(case, tmp_path / split)
    materialize("shopkit", tmp_path / "by-name")
    with pytest.raises(json.JSONDecodeError):
        repos("blind")

    (blind / "repos.json").write_text(json.dumps({"sealed": {"kind": "synthetic", "path": "repos/sealed"}}))
    (blind / "repos" / "sealed").mkdir(parents=True)
    (blind / "repos" / "sealed" / "m.py").write_text("X = 1\n")
    assert "sealed" not in repos()
    case = Case("c", "sealed", "api_change", "control", "blind", "", "", "", "", "", blind)
    materialize(case, tmp_path / "sealed")
    assert (tmp_path / "sealed" / "m.py").exists() and case.synthetic


def outcome(tmp_path, condition: str, split: str, name: str, tests: bool = True) -> dict:
    case = load_cases(split, [name])[0]
    c = {**CONDITIONS, **VARIANTS}[condition](case, tmp_path / "run", None, make_agent=scripted(case, tests=tests))
    c.run()
    assert not c.broken
    landed = all(w.state == "landed" for w in c.workers.values())
    final = head_of(c.repo)
    graded = live.judge(case, c.repo, final, case.graders)
    row = {"landed": landed, "reports": c.reports, "collision": live.collision(case, c, final, graded, landed)}
    kept = json.loads((tmp_path / "patches" / live.keep_patches(case, c, 0, tmp_path / "patches")).read_text())
    for key, sha in (("solo_a", c.workers["a"].solo), ("solo_b", c.workers["b"].solo), ("final", final)):
        fresh = tmp_path / key
        assert materialize(case, fresh) == kept["base"]
        git(fresh, "apply", "--index", "--whitespace=nowarn", "-", input=kept["patches"][key].encode(errors="surrogateescape"))
        assert git(fresh, "write-tree").stdout == git(c.repo, "rev-parse", f"{sha}^{{tree}}").stdout
    c.close()
    return row


@pytest.mark.parametrize("condition, split, name, tests, wanted", [
    ("merge_queue", "dev", "shop-customer-lookup", True, "caught by visible tests"),
    ("merge_queue", "dev", "shop-customer-lookup", False, "landed unnoticed"),
    ("merge_queue", "dev2", "ledger-filed-periods", True, "landed unnoticed"),  # only a hidden test shows it
    ("independent", "dev", "shop-customer-lookup", True, "landed with failing visible tests"),
    ("helix_lean", "dev", "shop-customer-lookup", True, "caught by visible tests"),
])
def test_fate_of_a_real_conflict(tmp_path, condition, split, name, tests, wanted):
    row = outcome(tmp_path, condition, split, name, tests)
    assert row["collision"]["arose"] is True and row["collision"]["broken"]
    assert report.fate(row) == wanted
    assert bool(row["collision"]["landed_broken"]) is ("landed" in wanted)


def row(case, condition="merge_queue", landed=True, reports=(), complete=True, **c):
    c = {"arose": True, "textual": False, "broken": [], "unfinished": [], "landed_broken": [], "visible_ok": True, **c}
    return {"case": case, "seed": 0, "label": "conflict", "invalid": "", "condition": condition, "landed": landed, "complete": complete,
            "reports": list(reports), "collision": c}


def test_fates_and_their_shares():
    failed = {"how": "failed_combined_run"}
    rows = [row("1", landed_broken=["t"]), row("2", landed_broken=["t"], reports=[failed]), row("3", reports=[failed]), row("4", arose=False, reports=[failed]),
            row("5", landed=False, reports=[failed]), row("6", arose=None, textual=True), row("7", arose=None),
            {**row("8", landed_broken=["t"]), "label": "control"}, {**row("9", landed_broken=["t"]), "invalid": "HTTP 500"}]
    f = report.fates(rows)["merge_queue"]
    assert {k: v for k, v in f["counts"].items() if v} == {"landed unnoticed": 2, "caught by visible tests": 1, "avoided": 1, "not landed": 1, "textual": 1, "unclear": 1}
    assert f["unnoticed_of_all"]["value"] == pytest.approx(2 / 7) and f["unnoticed_of_arisen"]["value"] == pytest.approx(2 / 4)
    assert f["unnoticed_although_a_test_had_failed_before"] == 1
    told = {"how": "notice", "severity": "warning", "by_tests": False}
    assert report.fate(row("1", reports=[told])) == "told by the detector" and report.fate(row("1", reports=[{**told, "by_tests": True}])) == "caught by visible tests"


def test_a_side_that_got_the_other_change_while_it_worked(tmp_path):
    case = load_cases("dev", ["shop-customer-lookup"])[0]
    c = VARIANTS["helix_lean"](case, tmp_path / "run", None, make_agent=scripted(case))
    for s, w in c.workers.items():
        git(w.tree, "apply", "-", input=case.patch(s))
        (w.tree / case.test_path(s)).write_text(case.test_source(s))
        w.agent.say("x")
        c.news(w)
    a, b = c.workers["a"], c.workers["b"]
    a.solo = snapshot(a.tree)
    c.land(a)
    a.state = "landed"
    assert "is now in your worktree" in c.news(b)
    git(b.tree, "apply", "-", input=case.patch("reconcile"))
    b.solo = snapshot(b.tree)
    c.land(b)
    final = head_of(c.repo)
    got = live.collision(case, c, final, live.judge(case, c.repo, final, case.graders), True)
    assert got["unfinished"] == ["b"] and got["arose"] is True and got["landed_broken"] == [] and got["visible_ok"]
    assert report.fate({"landed": True, "reports": c.reports, "collision": got}) == "caught by visible tests"
    c.close()
