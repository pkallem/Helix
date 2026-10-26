"""The protocol's rules, and one real replay in the sandbox on a small repository made here."""

import subprocess
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "benchmark"))

from realmerges import common, projects, study  # noqa: E402

from helix.verify.trees import Trees  # noqa: E402


def run(n=20, report=True, **extra):
    names = {f"tests/test_m.py::t{i}": "passed" for i in range(n)}
    names |= {k.replace("__", "::"): v for k, v in extra.items()}
    return {"report": report, "timed_out": False, "outcomes": names if report else {}}


@pytest.mark.parametrize(("path", "source"), [
    ("src/pkg/a.py", True), ("pkg/testing/a.py", True), ("tests/a.py", False), ("pkg/tests/a.py", False), ("test_x.py", False),
    ("docs/conf.py", False), ("setup.py", False), ("README.md", False), ("testing/a.py", False), ("pkg/latest.py", True)])  # fmt: skip
def test_what_counts_as_source(path, source):
    assert common.is_source(path) is source


def test_formatting_is_not_a_change():
    assert not common.code_changed(b"x = 1\n", b"x  =  1  # one\n")
    assert common.code_changed(b"x = 1\n", b"x = 2\n")
    assert common.code_changed(b"print 1\n", b"print  1\n")  # does not parse
    assert common.code_changed(None, b"")


@pytest.mark.parametrize(("configs", "options"), [
    ({"pyproject.toml": "[tool.pytest.ini_options]\naddopts = '-ra --cov=x -m \"not stress\" --ignore=tests/slow'\n"}, ["-m", "not stress", "--ignore=tests/slow"]),
    ({"pyproject.toml": "[tool.pytest.ini_options]\naddopts = ['--import-mode=importlib', '-n', 'auto']\n"}, ["--import-mode=importlib"]),
    ({"pytest.ini": "[pytest]\n", "setup.cfg": "[tool:pytest]\naddopts = -m slow\n"}, []),
    ({"pyproject.toml": "[project]\n", "setup.cfg": "[tool:pytest]\naddopts = -k fast -v\n"}, ["-k", "fast"]),
    ({"tox.ini": "[pytest]\naddopts = -m 'unclosed\n"}, []), ({}, [])])  # fmt: skip
def test_only_options_that_select_tests_are_kept(configs, options):
    assert common.kept_options(configs) == options


def test_licences():
    ok = lambda **k: common.permissive(k)  # noqa: E731
    assert ok(license_expression="MIT OR Apache-2.0") and ok(classifiers=["License :: OSI Approved :: BSD License"])
    assert not ok(license_expression="MIT AND GPL-3.0-only") and not ok(license="LGPL") and not ok()


def test_interference_needs_both_parents_to_pass():
    broken = common.classify(run(), run(), {**run(), "outcomes": run()["outcomes"] | {"tests/test_m.py::t3": "failed"}})
    assert broken["class"] == "candidate" and broken["candidates"] == ["tests/test_m.py::t3"] and broken["strict"]
    old = common.classify(run(x="failed"), run(x="passed"), run(x="failed"))
    assert old["class"] == "clean" and old["preexisting"] == 1 and not old["strict"]


def test_a_test_from_one_parent_counts_and_a_new_failing_one_does_not():
    assert common.classify(run(new="passed"), run(), run(new="failed"))["candidates"] == ["new"]
    assert common.classify(run(), run(), run(unknown="failed"))["class"] == "clean"
    assert common.classify(run(new="skipped"), run(), run(new="failed"))["class"] == "clean"


def test_a_module_that_no_longer_loads_fails_its_tests():
    merge = {"report": True, "timed_out": False, "outcomes": {"tests/test_m.py": "error"}}
    got = common.classify(run(), run(), merge)
    assert len(got["candidates"]) == 20 and got["vanished"] == 0
    assert common.classify(run(g="passed"), run(g="passed"), run())["vanished"] == 1


def test_unusable_parents_and_a_suite_that_does_not_start():
    assert common.classify(run(5), run(), run())["reason"] == "fewer than 20 passing tests on a parent"
    assert common.classify(run(), run(report=False), run())["class"] == "unusable"
    bad = run() | {"outcomes": run()["outcomes"] | {f"b{i}": "failed" for i in range(5)}}
    assert common.classify(bad, run(), run())["reason"] == "parent below 90% passing"
    dead = common.classify(run(), run(), run(report=False))
    assert dead["candidates"] == ["<suite>"]
    assert common.reproduced(["<suite>"], [run()] * 3, [run()] * 3, [run(report=False)] * 3) == ["<suite>"]
    assert common.reproduced(["<suite>"], [run()] * 3, [run()] * 3, [run(report=False), run(), run()]) == []


def test_flaky_candidates_are_not_reproduced():
    bad, good = run(x="failed"), run(x="passed")
    assert common.reproduced(["x"], [good] * 3, [run()] * 3, [bad] * 3) == ["x"]
    assert common.reproduced(["x"], [good] * 3, [good] * 3, [bad, good, bad]) == []
    assert common.reproduced(["x"], [good, bad, good], [good] * 3, [bad] * 3) == []


def test_repository_link_and_requirement_names():
    assert projects.repository({"project_urls": {"Funding": "https://github.com/sponsors/x", "Source": "https://github.com/A/B.git"}}) == "https://github.com/a/b"
    assert projects.repository({"home_page": "https://example.org"}) is None
    assert projects._name("Foo_Bar[x]>=1; python_version<'3'") == "foo-bar"
    assert projects.TOOLS.match("pytest-randomly") and not projects.TOOLS.match("pytest-asyncio")


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "r"
    root.mkdir()

    def git(*args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=root, check=True, capture_output=True, text=True).stdout.strip()

    def write(**files):
        for name, text in files.items():
            path = root / (name.replace("__", "/") + ".py")
            path.parent.mkdir(exist_ok=True)
            path.write_text(text)
        git("add", "-A")
        git("commit", "-qm", "c")

    many = "import pytest, lib\n@pytest.mark.parametrize('i', range(20))\ndef test_ok(i): assert lib.size()\n"
    git("init", "-qb", "main")
    write(lib="def size(): return 10\n", other="X = 1\n", tests__test_lib=many)
    git("checkout", "-qb", "side")
    write(other="import lib\ndef half(): return lib.size() / 2\n", tests__test_other="import other\ndef test_half(): assert other.half() == 5\n")
    git("checkout", "-q", "main")
    write(lib="def size(): return '10'\n")
    git("merge", "-q", "--no-ff", "-m", "m", "side")
    write(lib="def size(): return 11\n")
    return root


def test_replay_finds_real_interference(repo, tmp_path, monkeypatch):
    monkeypatch.setattr(study, "CACHE", tmp_path / "cache")
    trees = Trees(repo, publish=True)
    try:
        merges, why = study.select(repo, trees)
        assert len(merges) == 1 and why == Counter(examined=1) and merges[0]["edited_files"] == []
        suite = study.Suite("p", trees, {"python": sys.executable, "generated": {"_version.py": "V = 1\n"}})
        with ThreadPoolExecutor(2) as pool:
            row = study.evaluate(merges[0], suite, trees, pool)
        assert row["class"] == "interference" and row["interference"] == ["tests/test_other.py::test_half"]
        assert "TypeError" in row["messages"]["tests/test_other.py::test_half"]
        assert suite.executed == 10  # four trees, then two more runs of the merge and of each parent
        assert suite.run(merges[0]["merged_tree"])["outcomes"] and suite.executed == 10
        engine = study.GenomeEngine(repo, study.Store(tmp_path / "g.db"))
        assert study.score(merges[0], engine, study.ConflictDetector(engine))["risk"] > 0
    finally:
        trees.close()


def test_version_files_are_not_written_through_links(tmp_path):
    outside, tree = tmp_path / "outside", tmp_path / "tree"
    outside.mkdir(), tree.mkdir()
    (tree / "pkg").symlink_to(outside)
    suite = object.__new__(study.Suite)
    suite.env = {"generated": {"pkg/_version.py": "x"}}
    assert suite._generated(tree) == [] and not list(outside.iterdir())
