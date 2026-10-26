"""Stage 2 of study W8: the rules on a made-up merge that was repaired by hand."""

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "benchmark"))

from realmerges import study, w8_run  # noqa: E402


def test_interpreter_and_days():
    assert [w8_run.interpreter(d) for d in ("2012-01-01", "2021-05-01", "2022-06-10", "2023-06-10", "2026-12-26")] == ["3.9", "3.9", "3.10", "3.11", "3.12"]
    assert w8_run.ladder({"date": "2022-06-10"}) == ["today", "2022-06-10"]
    assert w8_run.ladder({"date": "2012-01-01"}) == ["today", "2012-01-01", w8_run.OLD_PYTHON]


def test_projects_take_turns():
    found = [{"project": p, "date": d, "sha": p + d} for p, d in (("x", "1"), ("x", "2"), ("y", "1"), ("z", "3"))]
    assert [f["sha"] for f in w8_run.order(found, {"x": 5, "y": 9, "z": 1})] == ["z3", "x2", "y1", "x1"]


@pytest.fixture
def lab(tmp_path, monkeypatch):
    root = tmp_path / "r"
    (root / "pkg").mkdir(parents=True)
    (root / "tests").mkdir()

    def git(*args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=root, check=True, capture_output=True, text=True).stdout.strip()

    def commit(message, tests=None, **files):
        for name, text in files.items():
            (root / "pkg" / name.replace("_txt", ".txt")).with_suffix(".txt" if name.endswith("_txt") else ".py").write_text(text)
        if tests:
            (root / "tests" / "test_x.py").write_text(tests)
        git("add", "-A")
        git("commit", "-qm", message)
        return git("rev-parse", "HEAD")

    git("init", "-qb", "main")
    commit("start", __init__="", a="def size(): return 10\n", c="def c(): return 1\n", table="NAMES = ['one']\n")
    git("checkout", "-qb", "side")
    b = commit("half", b="from pkg.a import size\ndef half(): return size() / 2\n", table="NAMES = ['one', 'two']\n")
    git("checkout", "-q", "main")
    a = commit("text and data", a="def size(): return '10'\n", data_txt="one", c="def c(): return 2\n")
    git("merge", "-q", "--no-ff", "-m", "m", "side")
    automatic = git("rev-parse", "HEAD^{tree}")
    git("reset", "-q", "--hard", "HEAD^1")
    git("merge", "-q", "--no-ff", "--no-commit", "side")
    tests = """
import os
from pkg.a import size
def test_half():
    from pkg.b import half
    assert half() == 5
def test_data():
    from pkg.table import NAMES
    assert open(os.path.join(os.path.dirname(__file__), '..', 'pkg', 'data.txt')).read().split() == NAMES
def test_c():
    from pkg.c import c
    assert c() == 1
def test_new():
    from pkg.new import n
"""
    sha = commit("m", tests, b="from pkg.a import size\ndef half(): return int(size()) / 2\n", data_txt="one two", c="def c(): return 1\n", new="n = 1\n")
    monkeypatch.setattr(study, "CACHE", tmp_path / "cache")
    lab = w8_run.Lab("r", root, {"python": sys.executable, "generated": {}}, sha)
    yield lab, {"sha": sha, "automatic": automatic, "a": a, "b": b}
    lab.close()


def test_a_repair_in_the_merge_is_confirmed(lab):
    lab, m = lab
    row = w8_run.examine(lab, m, lab.run(lab.mixed(m["sha"], m["sha"]), []))
    found = {x["test"].split("::")[1]: x for x in row["found"]}
    assert row["pass on the recorded merge"] == 4 and row["confirmed"]
    assert found["test_half"]["confirmed"]
    data = found["test_data"]  # the file is in the merge and missing on side b
    assert data["confirmed"] and data["states"]["b"]["state"] == "inapplicable" and data["states"]["a"]["state"] == "passes"
    assert found["test_c"]["problems"] == ["a parent fails"]  # an ordinary change of one side
    assert "test_new" not in found  # it needs a name that only the repair added


def test_a_merge_that_equals_a_parent_is_not_run(lab):
    lab, m = lab
    assert w8_run.equal_parent(lab.repo, m) == ""
    tree = subprocess.run(["git", "rev-parse", m["b"] + "^{tree}"], cwd=lab.repo, capture_output=True, text=True, check=True).stdout.strip()
    assert w8_run.equal_parent(lab.repo, {**m, "automatic": tree}) == "b"


def test_tests_outside_the_usual_places():
    out = {k: {"state": "passes"} for k in ("tests.py::A::test_1", "property_tests.py::t", "pkg/latest.py::t", "tests/x.py::t", "collect test.py::t")}
    assert w8_run.collected(out) == {"tests.py", "property_tests.py"}


def test_when_the_study_stops():
    row = lambda hours, turn, ok=False, name="x": {"seconds": hours * 3600, "turn": turn, "confirmed": ok, "project": name}  # noqa: E731
    assert w8_run.more([row(3, 0)], 5)
    assert w8_run.more([row(4.1, 1, True, "pygments")], 1) and not w8_run.more([row(4.1, 1, True, "pygments")], 2)
    assert w8_run.more([row(2, 0, True), row(2.1, 1, True)], 2) and not w8_run.more([row(4, 0, True), row(4.1, 1, True)], 1)
