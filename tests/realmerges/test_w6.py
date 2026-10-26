"""Planting tools of study W6: the draw, the conditions run on a small repository, and what may reach a prompt."""

import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "benchmark"))

from realmerges import study, w6, w6_run, w6_sample  # noqa: E402

from helix.verify.trees import merge_commits  # noqa: E402

SUITE = "import pytest\nfrom pkg.a import size\n@pytest.mark.parametrize('n', range(25))\ndef test_size(n): assert size(n + 1) == n + 1\n"


def test_the_stored_sample_is_what_the_rule_gives():
    got = w6_sample.draw(json.loads(w6_sample.FROM.read_text())["merges"])
    assert got == json.loads(w6_sample.SAMPLE.read_text())["merges"] and len(got) == 20
    assert max(Counter(m["project"] for m in got).values()) == 2 and [m["id"] for m in got if m["twin"]] == [f"P{i:02}" for i in range(1, 11)]


def test_the_instructions_do_not_say_what_is_studied():
    text = (Path(w6.__file__).with_name("W6_PLANTING.md").read_text() + Path(w6.__file__).read_text()).lower()
    assert not [x for x in ("prompt", "witness", "model", "provider", "arm 1", "arm 2", "detector", "haiku", "w5") if x in text]


@pytest.fixture
def planted(tmp_path, monkeypatch):
    root = tmp_path / "r"
    (root / "pkg").mkdir(parents=True)
    (root / "tests").mkdir()

    def git(*args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=root, check=True, capture_output=True, text=True).stdout.strip()

    def commit(message, **files):
        for name, text in files.items():
            (root / "pkg" / f"{name}.py").write_text(text)
        git("add", "-A")
        git("commit", "-qm", message)
        return git("rev-parse", "HEAD")

    git("init", "-qb", "main")
    (root / "tests" / "test_a.py").write_text(SUITE)
    base = commit("start", __init__="", a="def size(n):\n    return n\n", b="def other():\n    return 1\n")
    git("checkout", "-qb", "side")
    b = commit("Other", b="def other():\n    return 2\n")
    git("checkout", "-q", "main")
    a = commit("More", c="X = 1\n")
    m = {"id": "P01", "twin": True, "project": "r", "sha": a, "base": base, "a": a, "b": b, "merged_tree": merge_commits(root, a, b)[0]}
    monkeypatch.setattr(w6, "load", lambda _: [{"project": "r", "selected": [], "url": "", "head": "", "version": "", "filterwarnings_cleared": False}])
    monkeypatch.setattr(w6.projects, "clone", lambda *a: root)
    monkeypatch.setattr(w6.projects, "build_env", lambda *a: {"python": sys.executable, "generated": {}})
    monkeypatch.setattr(study, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(w6, "TOP", tmp_path / "w6")
    monkeypatch.setattr(w6, "merges", lambda: [m])

    def write(twin=False, zero="'none'", use="size(0) + 1", test="import pkg.b\ndef test_b():\n    assert pkg.b.after() == 1\n"):
        d = w6.folder("P01", twin)
        d.mkdir(parents=True, exist_ok=True)
        (d / "a.patch").write_text(f"--- a/pkg/a.py\n+++ b/pkg/a.py\n@@ -1,2 +1,2 @@\n def size(n):\n-    return n\n+    return n or {zero}\n")
        (d / "b.patch").write_text(f"--- a/pkg/b.py\n+++ b/pkg/b.py\n@@ -1,2 +1,5 @@\n+from pkg.a import size\n def other():\n     return 2\n+def after():\n+    return {use}\n")
        (d / "test_a.py").write_text(f"import pkg.a\ndef test_a():\n    assert pkg.a.size(0) == {zero}\n")
        (d / "test_b.py").write_text(test)
        (d / "note.md").write_text("a names the empty size and b still adds to it\n")
        (d / "subjects.json").write_text('{"a": "Name the empty size", "b": "Add after"}')
        x = w6.Merge(m)
        try:
            return w6.validate(x, twin)
        finally:
            x.close()

    return write


def test_conditions_are_checked_by_running(planted, capsys):
    assert planted() and w6.valid("P01", False)
    assert planted(twin=True, use="int(0 if size(0) == 'none' else size(0)) + 1") and w6.valid("P01", True)
    capsys.readouterr()
    assert not planted(use="2 - 1")  # no conflict
    assert "FAIL at least one of the tests fails on the merge" in capsys.readouterr().out
    assert not planted(use="size(3)", test="import pkg.b\ndef test_b():\n    assert pkg.b.after() == 4\n")  # wrong already on its own side
    assert "FAIL test_b.py passes on side b" in capsys.readouterr().out and not w6.valid("P01", False)
    assert not planted(zero="n / 0")  # would not even pass for its author
    assert "FAIL test_a.py passes on side a" in capsys.readouterr().out


def test_a_change_after_validation_makes_it_invalid(planted):
    assert planted()
    (w6.folder("P01", False) / "test_a.py").write_text("def test_a(): pass\n")
    assert not w6.valid("P01", False)


def test_the_subject_of_an_edit_is_among_the_others_and_not_always_the_title(planted, monkeypatch):
    assert planted()
    m = w6.merges()[0]
    monkeypatch.setattr(w6_run.w5, "place", lambda m: (w6.projects.clone(), sys.executable))
    import random

    got = [w6_run.words(m, "a", "Name the empty size", random.Random(i)) for i in range(20)]
    assert all(sorted(g["task"].splitlines()) == ["- More", "- Name the empty size"] for g in got)
    assert {g["title"] for g in got} == {"2 commits, the newest: More", "2 commits, the newest: Name the empty size"}
