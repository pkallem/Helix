"""Collection of study W7 on a made-up history: a conflict, an ordinary regression, and a fault that one side brought along."""

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "benchmark"))

from realmerges import study, w7  # noqa: E402

TEST = "from pkg.a import size\nfrom pkg.late import late\n\ndef test_late():\n    assert late() == 1\n\n"


def test_imports_become_lenient_and_the_rest_stays():
    source = b"from __future__ import annotations\nimport os, sys\nfrom pkg import (\n    a,\n    b as c,\n)\nfrom pkg.x import *\nimport json; import re\n\ndef test_1():\n    import late\n"
    new = w7.lenient(source).decode()
    assert new.count("try:") == 4 and "    from pkg import b as c\nexcept ImportError" in new
    assert new.startswith("from __future__ import annotations\n") and "\nfrom pkg.x import *\nimport json; import re\n" in new
    assert new.endswith("def test_1():\n    import late\n") and compile(new, "x", "exec")
    assert w7.lenient(b"def broken(:\n") == b"def broken(:\n"


@pytest.fixture
def lab(tmp_path, monkeypatch):
    root = tmp_path / "r"
    (root / "pkg").mkdir(parents=True)
    (root / "tests").mkdir()

    def git(*args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=root, check=True, capture_output=True, text=True).stdout.strip()

    def commit(message, tests=None, **files):
        for name, text in files.items():
            (root / "pkg" / f"{name}.py").write_text(text)
        if tests:
            (root / "tests" / "test_x.py").write_text(tests)
        git("add", "-A")
        git("commit", "-qm", message)
        return git("rev-parse", "HEAD")

    at = {}
    git("init", "-qb", "main")
    commit("start", __init__="", a="def size(): return 10\n", b="", c="def c(): return 1\n", d="def d(): return 1\n")
    git("checkout", "-qb", "side")
    at["b"] = commit("half", b="from pkg.a import size\ndef half(): return size() / 2\n", d="def d(): return 2\n")
    git("checkout", "-q", "main")
    at["a"] = commit("text", a="def size(): return '10'\n")
    git("merge", "-q", "--no-ff", "-m", "m", "side")
    at["m"] = git("rev-parse", "HEAD")
    commit("regression", c="def c(): return 2\n")
    commit("later", late="def late(): return 1\n")
    at["f"] = commit("repair", late="def late(): return 1\n", b="from pkg.a import size\ndef half(): return int(size()) / 2\n", c="def c(): return 1\n", d="def d(): return 1\n",
                     tests=TEST + "def test_half():\n    from pkg.b import half\n    assert half() == 5\n\ndef test_c():\n    from pkg.c import c\n    assert c() == 1\n\ndef test_d():\n    from pkg.d import d\n    assert d() == 1\n")  # fmt: skip
    head = commit("only a test", tests=TEST)
    row = {"project": "r", "head": head, "url": "", "version": ""}
    monkeypatch.setattr(w7, "load", lambda name: [row] if name == "projects" else [])
    monkeypatch.setattr(w7.projects, "clone", lambda *a: root)
    monkeypatch.setattr(w7.projects, "build_env", lambda *a: {"python": sys.executable, "generated": {}})
    monkeypatch.setattr(w7, "STORE", tmp_path / "store")
    monkeypatch.setattr(study, "CACHE", tmp_path / "cache")
    lab = w7.Lab("r")
    yield lab, at
    lab.close()


def test_a_later_test_leads_back_to_the_merge(lab):
    lab, at = lab
    assert w7.repairs(lab) == [(at["f"], ["tests/test_x.py"])]
    row = w7.examine(lab, at["f"], ["tests/test_x.py"])
    found = {x["test"].split("::")[1]: x for x in row["found"]}
    half = found["test_half"]
    assert half["end"] == w7.CONFLICT and half["way"][0]["x"] == at["m"] and half["confirmed"], half
    assert {k: v["state"] for k, v in half["states"].items()} == {"F": "passes", "F^": "fails", "M": "fails", "automatic": "fails", "A": "passes", "B": "passes", "base": "passes"} or half["states"]["base"]["state"] == "inapplicable"
    assert found["test_c"]["end"] == w7.PLAIN
    assert found["test_d"]["way"][0]["end"] == w7.SIDE and found["test_d"]["end"] == w7.PLAIN and found["test_d"]["way"][1]["x"] == at["b"]
    assert "test_late" not in found  # it passes before the repair as well


def test_only_missing_names_make_a_test_inapplicable(lab):
    lab, at = lab
    text = b"""
import pkg.a
def test_name(): pkg.a.nothing
def test_argument(): pkg.a.size(big=1)
def test_none(): (None).x
def test_text(): pkg.a.size().nothing
def test_count(): pkg.a.size(1, 2)
def test_value(): assert pkg.a.size() == 3
def test_import():
    from pkg import nowhere
"""
    sha = lab.trees.git("hash-object", "-w", "--stdin", input=text).decode().strip()
    tree = lab.trees.git("mktree", input=(lab.trees.git("ls-tree", at["m"]) + f"100644 blob {sha}\ttest_y.py\n".encode())).decode().strip()
    got = {k.split("::")[1]: v["state"] for k, v in lab.run(tree, ["test_y.py"]).items() if "::" in k}
    assert {k for k, v in got.items() if v == "inapplicable"} == {"test_name", "test_argument", "test_import"} and len(got) == 7
    assert set(got.values()) == {"inapplicable", "fails"}
