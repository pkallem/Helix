"""Stage 1 of study W8 on made-up repositories."""

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "benchmark"))

from realmerges import w8  # noqa: E402


@pytest.mark.parametrize(
    ("before", "after", "result"),
    [
        (b"x = 1\n", b"# why\n\nx = 1  # one\n", False),
        (b"__version__ = '1'\nx = 1\n", b"__version__ = '2'\nx = 1\n", False),
        (b"class A:\n    version = (1, 2)\n", b"class A:\n    version = (1, 3)\n", False),
        (b"version = f(1)\n", b"version = f(2)\n", True),
        (b"x = 1\n", b"x = 2\n", True),
        (b"def f():\n    'a'\n", b"def f():\n    'b'\n", True),
        (b"print 'a'\n", b"# c\nprint 'a' # b\n\n", False),
        (b"print 'a'\n", b"print 'b'\n", True),
        (b"print 'a'\nx = 0777\n", b"# c\nprint 'a'\nx = 0777\n", False),
        (None, b"# nothing\n", False),
        (None, b"x = 1\n", True),
    ],
)
def test_what_counts_as_code(before, after, result):
    assert w8.differs(before, after) is result
    assert w8.differs(after, before) is result


def test_docstrings_are_only_marked():
    assert w8.only_docstrings(b"def f():\n    'a'\n", b"def f():\n    'b'\n")
    assert not w8.only_docstrings(b"x = 1\n", b"x = 2\n")


@pytest.fixture
def history(tmp_path, monkeypatch):
    """Seven merges; ``at`` names them."""
    root = tmp_path / "r"
    root.mkdir()

    def git(*args, ok=True):
        p = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=root, capture_output=True, text=True)
        assert not ok or p.returncode == 0, p.stderr
        return p.stdout.strip()

    def put(**files):
        for name, text in files.items():
            (root / f"{name}.py").write_text(text)
        git("add", "-A")

    def merge(name, side, main, fix):
        git("checkout", "-qb", name)
        put(**side)
        git("commit", "-qm", "side")
        git("checkout", "-q", "main")
        put(**main)
        git("commit", "-qm", "main")
        git("merge", "--no-ff", "--no-commit", name, ok=False)
        put(**fix)
        git("commit", "-qm", name)
        at[name] = git("rev-parse", "HEAD")

    at = {}
    git("init", "-qb", "main")
    put(a="x = 1\n", b="y = 1\n", c="z = 1\n", test_a="t = 1\n")
    git("commit", "-qm", "start")
    merge("equal", {"a": "x = 2\n"}, {"b": "y = 2\n"}, {})
    merge("code", {"a": "x = 3\n"}, {"b": "y = 3\n"}, {"c": "z = 5\n"})
    merge("comment", {"a": "x = 4\n"}, {"b": "y = 4\n"}, {"c": "# new\nz = 5\n__version__ = '2'\n"})
    merge("comment2", {"a": "x = 5\n"}, {"b": "y = 5\n"}, {"c": "z = 5\n\n__version__ = '3'  # new\n"})
    merge("test", {"a": "x = 6\n"}, {"b": "y = 6\n"}, {"test_a": "t = 2\n"})
    merge("conflict", {"a": "x = 7\n"}, {"a": "x = 8\n"}, {"a": "x = 9\n", "c": "z = 6\n"})
    for side in "pq":
        git("checkout", "-qb", side, "main")
        put(**{side: "s = 1\n"})
        git("commit", "-qm", side)
    git("checkout", "-q", "main")
    git("merge", "-q", "--no-ff", "-m", "octopus", "p", "q")
    git("checkout", "-q", "--orphan", "other")
    git("rm", "-rfq", ".")
    put(o="o = 1\n")
    git("commit", "-qm", "root")
    git("checkout", "-q", "main")
    git("merge", "-q", "--allow-unrelated-histories", "--no-commit", "other")
    put(o="o = 2\n")
    git("commit", "-qm", "unrelated")
    monkeypatch.setattr(w8, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(w8, "PATCHES", tmp_path / "patches")
    (tmp_path / "cache" / "w8").mkdir(parents=True)
    return root, at


def test_only_changed_code_in_a_clean_merge_is_kept(history):
    root, at = history
    before = sorted(p.name for p in (root / ".git/objects").rglob("*"))
    counts, found = w8.sift(w8.Repo(root), "r")
    assert {f["sha"] for f in found} == {at["code"]}
    assert counts == {"merges": 8, "more than two parents": 1, "textual conflict": 1, "clean, same tree": 1, "no common history": 1, "clean, no program file differs": 1,
                      "clean, only comments, layout or version differ": 2, "clean, code differs": 1}  # fmt: skip
    code = next(f for f in found if f["sha"] == at["code"])
    assert code["code"] == ["c.py"] and (code["plus"], code["minus"]) == (1, 1) and not code["recorded equals a parent"]
    assert "+z = 5" in (w8.PATCHES / f"r-{at['code'][:12]}.diff").read_text()
    assert sorted(p.name for p in (root / ".git/objects").rglob("*")) == before
