"""The runner of study W5: drawing, the scripted provider in a real environment, resuming, and what readers see."""

import json
import subprocess
import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "benchmark"))

from realmerges import w5, w5_sample  # noqa: E402

from helix.core.gitio import Git  # noqa: E402
from helix.verify.trees import merge_commits  # noqa: E402


def test_the_stored_sample_is_what_the_rule_gives():
    stored = json.loads(w5_sample.SAMPLE.read_text())
    got = w5_sample.draw(w5_sample.load("merges"))
    assert got == stored["merges"] and len({m["sha"] for m in got}) == 100
    assert max(Counter(m["project"] for m in got).values()) == 10


@pytest.fixture
def merge(tmp_path, monkeypatch):
    root = tmp_path / "r"
    root.mkdir()

    def git(*args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=root, check=True, capture_output=True, text=True).stdout.strip()

    def commit(message, **files):
        for name, text in files.items():
            (root / "pkg").mkdir(exist_ok=True)
            (root / "pkg" / f"{name}.py").write_text(text)
        git("add", "-A")
        git("commit", "-qm", message)
        return git("rev-parse", "HEAD")

    git("init", "-qb", "main")
    git("config", "remote.origin.url", "https://example.org/r")
    base = commit("start", __init__="", a="def size(): return 10\n", b="def other(): return 1\n")
    git("checkout", "-qb", "side")
    commit("Halve", b="from pkg.a import size\ndef other(): return size() / 2\n")
    b = commit("Halve again", b="from pkg.a import size\ndef other(): return size() / 4\n")
    git("checkout", "-q", "main")
    a = commit("Size as text", a="def size(): return '10'\n")
    git("merge", "-q", "--no-ff", "-m", "merge message that must not be shown", "side")
    sha = git("rev-parse", "HEAD")
    commit("Fix the size", a="def size(): return 10\n")
    commit("Unrelated", c="Z = 1\n")
    monkeypatch.setattr(w5, "place", lambda m: (root, sys.executable))
    return root, {"project": "r", "sha": sha, "base": base, "a": a, "b": b, "merged_tree": merge_commits(root, a, b)[0]}


def test_titles_come_from_the_commits_of_each_side(merge):
    root, m = merge
    a, b = (w5.change(Git(root), m, s) for s in "ab")
    assert (a.title, a.task) == ("Size as text", "- Size as text")
    assert (b.title, b.task) == ("2 commits, the newest: Halve again", "- Halve\n- Halve again")


def test_dry_run_exercises_rule_and_repair(merge):
    root, m = merge
    scripted = w5.Scripted(root, m)
    report = w5.examine(m, scripted)
    assert report.status == "done" and len(scripted.prompts) == 2 and w5.coverage(report, scripted.prompts) == "everything"
    assert [w.reason for w in report.witnesses] == ["knows the merged state"]
    assert {d.reason: d.why for d in report.dropped}["imports the package"] == "it passes on the combination"
    assert "must not be shown" not in scripted.prompts[0].text


def test_readers_get_no_label_and_the_key_has_the_aftermath(merge, tmp_path):
    root, m = merge
    test = "from pkg.b import other\ndef test_1():\n    # THE COMMENT\n    assert other() == 2.5, 'THE MESSAGE'\n"
    w = {"test": test, "failing": ["test_1"], "reason": "THE MODEL SAYS SO", "outcomes": {}}
    rows = [{"arm": "witness", "requests": [], "report": {"witnesses": [w], "dropped": []}},
            {"arm": "asked", "claims": [{"first": 1, "second": 2, "reason": "THE REASON", "use": "call other()", "correct": "2.5", "given": "AN ERROR"}]}]
    w5.write_sheets(tmp_path / "out", [(m, w5.scenarios(rows))])
    text = (tmp_path / "out/sheets/W01.md").read_text()
    assert "Fix the size" in text and "Unrelated" not in text and "pkg/a.py::size" in text and "1 commit(s)" in text
    assert "call other()" in text and "assert other() == 2.5" in text and "W01.2" in text
    assert not [x for x in ("THE MODEL SAYS SO", "THE REASON", "THE COMMENT", "THE MESSAGE", "AN ERROR", "fails", "arm", "accepted") if x in text]
    keys = json.loads((tmp_path / "out/key.json").read_text())
    assert sorted(k["kind"] for k in keys.values()) == ["accepted", "claim"]
    key = next(k for k in keys.values() if k["kind"] == "accepted")
    assert key["recorded_merge"] == {"test_1": "fails"} and key["latest"] == {"test_1": "passes"} and key["base"] == {"test_1": "fails"}


def test_only_unanswered_requests_are_repeated():
    assert w5.finished([]) and w5.finished([{"error": "x"}, {"usage": {}}])
    assert not w5.finished([{"unanswered": "HTTP 529"}])


def test_members_are_named_and_not_their_class(merge):
    old = w5.functions(b"class A:\n    def f(self): return 1\n    def g(self): return 1\nX = 1\n")
    new = w5.functions(b"class A:\n    def f(self): return 2\n    def g(self): return 1\nX = 1\n")
    assert {n for n in old if old[n] != new[n]} == {"A", "A.f"}


@pytest.mark.parametrize("path, expected", [("src/pkg/test.py", "a source patch left out"), ("tests/helper.py", "a patch to another file left out"), ("uv.lock", "a patch to another file left out")])
def test_a_lost_source_patch_is_counted_apart(path, expected):
    report = SimpleNamespace(omitted=[SimpleNamespace(path=path, why="the patch of a to it does not fit")])
    assert w5.coverage(report, ["prompt"]) == expected


CLAIM = {"first": 2, "second": 1, "reason": "r", "use": "u", "correct": "c", "given": "g"}


def test_both_arms_see_the_same_material_and_a_stop_hits_both(merge, tmp_path):
    root, m = merge
    made = {}

    def providers(m, arm):
        made[arm] = w5.Scripted(root, m) if arm == "witness" else w5.Fixed(json.dumps({"conflicts": [CLAIM, {**CLAIM, "second": 7}], "addressed_to_you": []}))
        return made[arm]

    path, book = tmp_path / "r.jsonl", tmp_path / "ledger.json"
    with pytest.raises(SystemExit, match="either arm"):
        w5.ask([m], providers, w5.Ledger(book, 0.05), path)
    assert not made and not path.exists()
    w5.ask([m], providers, w5.Ledger(book, 1.0), path)
    a, b = map(json.loads, path.read_text().splitlines())
    assert (a["arm"], b["arm"]) == ("witness", "asked") and a["material"] == b["material"] != ""
    assert b["claims"] == [CLAIM] and len(a["report"]["witnesses"]) == 1 and a["finished"] and b["finished"]
    one, two = made["witness"].prompts[0], made["asked"].prompts[0]
    assert (one.stable, one.text, one.max_tokens) == (two.stable, two.text, two.max_tokens) and one.system != two.system
    assert w5.material(w5.first_prompt(m)) == a["material"]
    w5.ask([m], providers, w5.Ledger(book, 0.0), path)  # everything is there: nothing is asked, whatever is left
    assert len(path.read_text().splitlines()) == 2


def test_the_ledger_is_the_one_of_the_project():
    assert w5.LEDGER == Path(__file__).resolve().parents[2] / "benchmark" / "live" / "ledger.json"


def test_a_repaired_test_is_shown_in_its_last_version():
    lost = [{"pair": ["a", "b"], "why": "sent back once: x", "test": "OLD = 1", "reason": ""}, {"pair": ["a", "b"], "why": "it passes on the combination", "test": "NEW = 1", "reason": ""}]
    row = {"arm": "witness", "requests": [{"usage": {}}, {"usage": {}}], "report": {"witnesses": [], "dropped": lost}}
    assert [(x["test"], x["kind"]) for x in w5.scenarios([row])] == [("NEW = 1", "rejected")]
    row["report"]["dropped"] = lost[:1]
    assert [(x["test"], x["kind"]) for x in w5.scenarios([row])] == [("OLD = 1", "withdrawn")]
