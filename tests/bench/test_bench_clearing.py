import textwrap

import pytest

from helix.bench import clearing
from helix.bench.cases import commit_all, git
from helix.core.models import InteractionCoverage

BRANCH = """
class Box:
    def __init__(self):
        self.items = []

def f(x):
    return x

def put(box, x):
    box.items.append(x)

def odd():
    return object()

def go():
    return 0

def extra():
    return 1
"""
MERGED = """
class Box:
    def __init__(self):
        self.items = []
        self.unrelated = 1

def f(x):
    if x > 5:
        raise ValueError(x)
    return x * 100

def put(box, x):
    box.items.append(x)

def odd():
    return object()

def go():
    return extra() - 1

def extra():
    return 1
"""
READER = """
import m

def g(x):
    return m.f(x)

def h(x):
    b = m.Box()
    m.put(b, x)
    return b

def k():
    return m.odd()

def calls_extra():
    return m.go()
"""
TESTS = """
import m, r

def test_sees_another_value():
    assert r.g(1) > 0

def test_value_is_the_same():
    assert r.g(0) == 0

def test_not_below_the_reader():
    assert m.f(2) > 0

def test_field_that_is_merely_there():
    assert r.h(1).items == [1]

def test_address_only():
    assert r.k() is not None

def test_one_sided():
    assert r.calls_extra() == 0
"""


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    d = tmp_path_factory.mktemp("clear") / "r"
    d.mkdir()
    git(d, "init", "-q", "-b", "main")
    for name, text in (("m.py", BRANCH), ("r.py", READER), ("test_r.py", TESTS)):
        (d / name).write_text(textwrap.dedent(text))
    branch = commit_all(d, "reader")
    (d / "m.py").write_text(MERGED)
    return d, branch, commit_all(d, "merged")


def pair(changed, reader):
    return InteractionCoverage(writer_tx="a", reader_tx="b", changed_symbol=f"m.py::{changed}", reader_symbol=f"r.py::{reader}")


def test_exposed_only_by_a_test_that_saw_a_difference(repo):
    d, branch, merged = repo
    got = clearing.exposure(d, {"b": branch}, merged, [pair("f", "g"), pair("put", "h"), pair("odd", "k"), pair("extra", "calls_extra")])

    def about(i):
        return {t.split("::")[1]: x[i] for t, x in got.items() if x[i] != {"not called"}}

    assert about(0) == {"test_sees_another_value": {"exposed"}, "test_value_is_the_same": {"same"}}
    assert about(1) == {"test_field_that_is_merely_there": {"not comparable"}}  # an object of the repository
    assert about(2) == {"test_address_only": {"not comparable"}}
    assert about(3) == {"test_one_sided": {"called on one side only"}}


@pytest.mark.parametrize("one, again, merged, want", [
    ("a", "a", "a", "same"), ("a", "a", "b", "exposed"), ("ab", "ab", "ba", "exposed"), ("a", "a", "aa", "exposed"), ("", "", "a", "called on one side only"),
    ("a", "a", "", "called on one side only"), ("a", "b", "c", "unstable"), ("ax", "ay", "bz", "exposed"), ("a", "aa", "a", "unstable"), ("?", "?", "?", "not comparable"),
    ("?a", "?a", "?b", "exposed"), ("a", "a", "?", "exposed"), ("", "", "", "not called")])
def test_comparing_sequences_of_calls(one, again, merged, want):
    assert clearing.compare(*([[x, x == "?"] for x in calls] for calls in (one, again, merged))) == want


def test_lines_below_the_reader(repo):
    d, branch, merged = repo
    lines = clearing.changed_lines(d, branch, merged)
    got = clearing.trace_lines(d, merged, {"a": lines, "b": {}}, [pair("f", "g")])
    ran = {t.split("::")[-1]: {n for _, n in x} for t, x in got["under"].items() if x}
    text = MERGED.splitlines()
    assert {text[n - 1].strip() for n in ran["test_value_is_the_same"]} == {"if x > 5:", "return x * 100"}
    assert "test_not_below_the_reader" not in ran
    assert any("raise" in text[n - 1] for n in got["inner"][0])


def test_a_signature_line_is_not_expected_below_the_reader():
    source = "def f(\n    x,\n) -> int:\n    y = x\n    return y\n\nclass C:\n    a = 1\n"
    assert clearing.body(source, "f") == {4, 5}
    assert clearing.body(source, "C") == set()


def row(tests, pairs=1):
    lines = {"a": [["m.py", 1], ["m.py", 2]], "b": [["r.py", 5]]}
    full = {"ok": True, "lines": [], "pairs": [], "under": [], "outcomes": {}}
    return {"case": "c", "split": "dev", "label": "conflict", "category": "api_change", "risk": 0.5, "repo": "r", "task_key": "t", "changed_lines": lines, "at_import": [], "certain": 0, "suspicions": [{"risk": 0.5, "pairs": list(range(pairs)), "only_tests": False}],
            "pairs": [{"changed": "x", "reader": "y", "covered": True, "lines": [1, 2]}] * pairs, "tests": {k: {**full, **v} for k, v in tests.items()}}


def cleared(r):
    return {k for k, v in clearing.variants(r)[0]["cleared"].items() if v}


def test_rules_on_known_suites():
    assert cleared(row({"t": {}})) == {"always"}
    assert cleared(row({"t": {"pairs": [0], "under": [[0, 1]]}})) == {"always", "pair"}
    assert cleared(row({"t": {"pairs": [0], "under": [[0, 1]]}, "u": {"under": [[0, 2]]}})) == {"always", "pair", "lines_under_reader"}
    assert cleared(row({"t": {"lines": [["m.py", 1], ["m.py", 2], ["r.py", 5]]}})) == {"always", "changed_lines"}
    failing = row({"t": {"pairs": [0], "outcomes": {"0": ["exposed"]}, "ok": False}, "u": {}})
    assert cleared(failing) == {"always"}
    assert clearing.variants(failing)[0]["tests"] == 1


def test_empty_suites_are_counted_and_left_out():
    got = clearing.analyse([row({"t": {}})])["dev_conflict"]["keep_0.25"]
    assert 0 < got["empty_suites"] < got["suites"] == clearing.DRAWS
    assert got["mean_tests"] == 1 and got["always"]["cleared"] == 1


def test_weakened_suites_are_reproducible():
    r = row({f"t{i}": {} for i in range(20)})
    assert clearing.variants(r) == clearing.variants(r)
    assert len(clearing.variants(r)) == 1 + 3 * clearing.DRAWS


def test_the_choice_follows_the_written_criterion():
    def case(name, label, **t):
        return {**row({"t": t}), "case": name, "label": label}

    seen = {"pairs": [0], "outcomes": {"0": ["exposed"]}}
    rows = [case("c1", "conflict", **seen), case("c2", "conflict", pairs=[0]), *[case(f"n{i}", "control", **seen) for i in range(3)], case("n3", "control", pairs=[0])]
    got = clearing.choose(rows)
    assert got["rules"]["exposure"]["false_clearing"] == 0.5 and got["rules"]["exposure"]["needless_open"] == 0.25
    assert got["allowed"] == ["always", "pair", "exposure"] and got["chosen"] == "exposure"
    with pytest.raises(ValueError):
        clearing.choose([{**rows[0], "split": "blind"}])


def test_a_suspicion_with_tests_as_only_readers_stays_open():
    r = row({"t": {"pairs": [0], "under": [[0, 1], [0, 2]], "outcomes": {"0": ["exposed"]}, "lines": [["m.py", 1], ["m.py", 2], ["r.py", 5]]}})
    assert cleared(r) == set(clearing.RULES) - {"never"}
    r["suspicions"].append({"risk": 0.2, "pairs": [], "only_tests": True})
    assert cleared(r) == {"always"}
    assert not clearing.only_tests(r)


def test_not_traced_is_not_the_same_as_not_run():
    ran, unrun = row({"t": {"pairs": [0]}}), row({"t": {}})
    unrun["pairs"][0]["covered"] = False
    unknown = row({"t": {}})
    unknown["pairs"][0]["covered"] = None
    from_tests = row({"t": {}}, pairs=0)
    from_tests["suspicions"][0]["only_tests"] = True
    assert [clearing.what_is_left(r) for r in (ran, unrun, unknown, from_tests)] == list(clearing.LEFT)
    assert clearing.what_is_left(row({"t": {"pairs": [0], "ok": False}, "u": {}})) == clearing.LEFT[1]


def test_a_change_outside_the_body_stays_open_below_the_reader():
    r = row({"t": {"pairs": [0], "under": [[0, 1], [0, 2]]}})
    r["pairs"][0]["lines"] = []  # only a signature, annotation or decorator changed: nothing to see is not harmless
    assert "lines_under_reader" not in cleared(r)
