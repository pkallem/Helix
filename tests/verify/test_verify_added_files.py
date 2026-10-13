"""Changed test files that the ordinary run does not reach are run too, or the report says why not."""

import shutil

import pytest

LIB = "def one():\n    return 1\n"
TEST = "from lib import one\n\ndef test_one():\n    assert one() == 1\n"
INI = "[pytest]\ntestpaths = tests\n"
BASE = {"lib.py": LIB, "tests/test_base.py": "def test_base():\n    assert True\n", "pytest.ini": INI}


def note(report, start):
    return next((n for n in report.notes if n.startswith(start)), "")


def check(repo, verifier, a, b, policy="full"):
    return verifier(policy=policy).verify_pair(repo.tx(a), repo.tx(b))


@pytest.mark.parametrize("policy", ["full", "auto"])
def test_new_test_outside_testpaths_finds_the_regression(repo, verifier, policy):
    repo.commit(BASE)
    r = check(repo, verifier, {"test_one.py": TEST}, {"lib.py": LIB.replace("1", "2")}, policy)
    assert r.verdict == "verified_regression" and r.regressions == ["test_one.py::test_one"]
    basis = note(r, "basis:")
    assert "full suite" in basis and "test_one.py: outside testpaths (tests)" in basis
    runs = {x.label: {o.node_id for o in x.outcomes} for x in r.runs}
    assert "test_one.py::test_one" in runs["a"] and "test_one.py::test_one" not in runs["base"] | runs["b"]
    assert "tests/test_base.py::test_base" in runs["combined"]


def test_changed_file_outside_testpaths_runs_on_every_tree_that_has_it(repo, verifier):
    old = TEST.replace("== 1", "== 7")
    repo.commit(BASE | {"other/test_one.py": old, "other/test_same.py": TEST})
    r = check(repo, verifier, {"other/test_one.py": old + "\ndef test_more():\n    assert one()\n"}, {"b.py": ""})
    # It failed before either change, so it is nobody's failure; untouched files stay the repository's business.
    assert r.verdict == "verified_compatible" and "already failing" in " ".join(r.notes)
    by = {x.label: {o.node_id for o in x.outcomes if "other" in o.node_id} for x in r.runs}
    assert by["base"] == by["b"] == {"other/test_one.py::test_one"}
    assert by["combined"] == {"other/test_one.py::test_one", "other/test_one.py::test_more"}


def test_own_failure_is_individual_and_nothing_runs_twice(repo, verifier):
    repo.commit(BASE)
    r = check(repo, verifier, {"test_one.py": TEST.replace("== 1", "== 3"), "tests/test_in.py": TEST}, {"b.py": ""})
    assert r.verdict == "individual_failure" and r.blamed_tx == "tx1"
    ids = [o.node_id for o in next(x for x in r.runs if x.label == "combined").outcomes]
    assert sorted(ids) == ["test_one.py::test_one", "tests/test_base.py::test_base", "tests/test_in.py::test_one"]
    assert "test_in" not in note(r, "basis:")


def test_moved_test_is_followed(repo, verifier):
    repo.commit(BASE | {"tests/test_one.py": TEST})
    move = {"tests/test_one.py": None, "checks/test_one.py": TEST}
    r = check(repo, verifier, move, {"lib.py": LIB.replace("1", "2"), "tests/test_one.py": TEST.replace("== 1", "== 2")})
    assert r.verdict == "verified_compatible"  # Git carried the other side's edit over to the new place
    r = check(repo, verifier, move, {"lib.py": LIB.replace("1", "2")})
    assert r.verdict == "individual_failure" and r.blamed_tx == "tx4"  # its own tree still has the old place
    assert "checks/test_one.py: outside testpaths" in note(r, "basis:")


@pytest.mark.parametrize("rule", ["ignore", "glob", "conftest", "norecurse", "marker"])
def test_explicit_exclusion_is_respected_and_named(repo, verifier, rule):
    how, extra = {
        "ignore": ("addopts = --ignore=slow/test_one.py", {}),
        "glob": ("addopts = --ignore-glob=*/test_o*", {}),
        "conftest": ("", {"slow/conftest.py": "collect_ignore = ['test_one.py']\n"}),
        "norecurse": ("norecursedirs = slow", {}),
        "marker": ("addopts = -m 'not slow'\nmarkers = slow", {}),
    }[rule]
    repo.commit(BASE | {"pytest.ini": INI + how + "\n"} | extra)
    text = "import pytest\npytestmark = pytest.mark.slow\nOPEN = 0\n\ndef test_one():\n    assert OPEN\n"
    r = check(repo, verifier, {"slow/test_one.py": text, "test_two.py": TEST}, {"b.py": ""})
    word = "deselected" if rule == "marker" else "ignored"
    assert f"slow/test_one.py ({word})" in note(r, "the repository's own configuration excludes")
    assert r.verdict == "verified_compatible" and "slow" not in note(r, "basis:") and "test_two.py" in note(r, "basis:")
    assert not any("slow" in o.node_id for x in r.runs for o in x.outcomes)


def test_all_added_files_excluded_does_not_run_the_suite_again(repo, verifier):
    repo.commit(BASE | {"pytest.ini": INI + "addopts = --ignore=slow\n"})
    r = check(repo, verifier, {"slow/test_one.py": "raise SystemExit\n"}, {"b.py": ""})
    assert r.verdict == "verified_compatible" and "slow/test_one.py (ignored)" in " ".join(r.notes)
    assert len(next(x for x in r.runs if x.label == "combined").outcomes) == 1


@pytest.mark.parametrize(("text", "why"), [
    ("import not_installed_anywhere\n\ndef test_x():\n    pass\n", "does not load"),
    ("class TestX:\n    def __init__(self):\n        pass\n    def test_x(self):\n        pass\n", "finds no test"),
])  # fmt: skip
def test_file_that_cannot_be_collected_is_no_complete_pass(repo, verifier, text, why):
    repo.commit(BASE)
    r = check(repo, verifier, {"test_x.py": text, "test_two.py": TEST}, {"b.py": ""})
    assert r.verdict == "unverified" and not r.regressions
    assert "test_x.py" in note(r, "these changed test files could not run") and why in note(r, "these changed test files could not run")


def test_file_that_stops_loading_only_combined_is_a_regression(repo, verifier):
    repo.commit(BASE)
    r = check(repo, verifier, {"test_one.py": TEST}, {"lib.py": "def uno():\n    return 1\n"})
    assert r.verdict == "verified_regression" and "test_one.py::test_one" in r.regressions


def test_broken_conftest_does_not_damage_the_other_files(repo, verifier):
    repo.commit(BASE)
    r = check(repo, verifier, {"bad/conftest.py": "import nope\n", "bad/test_x.py": TEST, "good/test_y.py": TEST}, {"lib.py": LIB.replace("1", "2")})  # fmt: skip
    assert r.verdict == "verified_regression" and r.regressions == ["good/test_y.py::test_one"]
    assert "bad/test_x.py" in note(r, "these changed test files could not run")


def test_conftest_next_to_the_file_and_equal_names(repo, verifier):
    repo.commit(BASE)
    fixture = "import pytest\n\n@pytest.fixture\ndef n():\n    return %d\n"
    files = {f"{d}/conftest.py": fixture % i for i, d in enumerate("xy")}
    files |= {f"{d}/test_n.py": f"def test_n(n):\n    assert n == {i}\n" for i, d in enumerate("xy")}
    r = check(repo, verifier, files, {"b.py": ""})
    assert r.verdict == "verified_compatible" and r.selected_tests == 3


def test_naming_patterns_of_the_repository(repo, verifier):
    ini = "[pytest]\ntestpaths = tests\npython_files = check_*.py\npython_functions = verify_*\n"
    repo.commit({"lib.py": LIB, "tests/check_base.py": "def verify_base():\n    pass\n", "pytest.ini": ini})
    text = "from lib import one\n\ndef verify_one():\n    assert one() == 1\n"
    a = {"check_one.py": text, "check_helper.py": "X = 1\n", "test_util.py": "def helper():\n    pass\n"}
    r = check(repo, verifier, a, {"lib.py": LIB.replace("1", "2")})
    assert r.verdict == "verified_regression" and r.regressions == ["check_one.py::verify_one"]
    assert "helper" not in " ".join(r.notes) and "test_util" not in " ".join(r.notes)


JS_BASE = {"a.py": "", "test_a.py": "def test_a():\n    pass\n", "one.js": "module.exports = 1;\n"}
JS_TEST = "require('assert').strictEqual(require('../one.js'), 1);\n"


def test_javascript_without_a_command_is_no_complete_pass(repo, verifier):
    repo.commit(JS_BASE)
    r = check(repo, verifier, {"web/one.test.js": JS_TEST, "tests/helper.js": ""}, {"b.py": ""})
    assert r.verdict == "unverified" and "web/one.test.js: no verify.command" in " ".join(r.notes) and "helper.js" not in " ".join(r.notes)


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
@pytest.mark.parametrize("place", [True, False])
def test_javascript_file_that_the_command_leaves_out(repo, verifier, place):
    # With no file given, the command only looks at main.js, like a runner with a narrow include pattern.
    main = "const f = process.argv.slice(2); for (const t of f) require('./' + t);\n"
    command = '[node, main.js, "{tests}"]' if place else "[node, main.js]"
    repo.commit(JS_BASE | {"main.js": main, ".helix.yml": f"verify:\n  command: {command}\n"})
    r = check(repo, verifier, {"web/one.test.js": JS_TEST}, {"one.js": "module.exports = 2;\n"})
    if place:
        assert r.verdict == "verified_regression" and r.regressions == ["web/one.test.js::command"]
    else:
        assert "does not say whether it ran" in " ".join(r.notes)
