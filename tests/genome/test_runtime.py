"""Observed calls as a layer over the static graph."""

import pytest

from helix.core.store import Store
from helix.genome.engine import GenomeEngine

FILES = {
    "m.py": "def pick(n): return globals()[n]()\ndef one(): return 1\ndef two(): return 2\ndef sure(): return one()\n",
    "tests/test_m.py": "from m import pick\ndef test_a(): assert pick('one') == 1\ndef test_b(): assert pick('two') == 2\n",
}


@pytest.fixture
def engine(repo):
    repo.commit(FILES)
    return GenomeEngine(repo.root, Store(), runtime_links=True)


def record(e, calls=None):
    return {
        "format": 1, "commit": e.git.resolve("HEAD"), "tests": ["tests/test_m.py::test_a", "tests/test_m.py::test_b"],
        "calls": calls or [["m.py::pick", "m.py::one", [0]], ["m.py::pick", "m.py::two", [1]], ["m.py::sure", "m.py::one", []], ["gone.py::x", "m.py::one", [0]]],
    }  # fmt: skip


def observed(s):
    return {(e.src, e.dst): e for e in s.edges if e.provenance.value == "runtime"}


def stamped(s):
    return {(e.src, e.dst): e for e in s.edges if "runtime" in e.attrs}


def test_observed_calls_become_edges_with_their_tests(engine):
    before = engine.snapshot()
    assert not observed(before) and not stamped(before)
    assert engine.record_calls(record(engine)) == {"calls": 3, "unknown": 1, "types": 0}
    s = engine.snapshot()
    got = observed(s)
    assert set(got) == {("m.py::pick", "m.py::one"), ("m.py::pick", "m.py::two")}
    e = got["m.py::pick", "m.py::two"]
    assert e.attrs["runtime"] == {"commit": s.ref, "tests": ["tests/test_m.py::test_b"], "tests_total": 1} and "observed" in e.evidence
    assert "tests/test_m.py::test_b" in engine.tests_for(s, ["m.py::two"])


def test_a_static_edge_stays_static(engine):
    old = {(e.src, e.dst, e.kind): e for e in engine.snapshot().edges}
    engine.record_calls(record(engine))
    s = engine.snapshot()
    e = stamped(s)["m.py::sure", "m.py::one"]
    assert (e.provenance.value, e.confidence) == ("resolver", 0.95) and e.evidence == old[e.src, e.dst, e.kind].evidence
    for k, a in old.items():
        b = next(x for x in s.edges if (x.src, x.dst, x.kind) == k)
        assert b.provenance == a.provenance and b.confidence >= a.confidence and a.attrs.items() <= b.attrs.items()


def test_a_confirmed_guess_gains_confidence_but_not_certainty(repo):
    repo.commit({"m.py": "class A:\n    def go_far(self): ...\ndef use(x): x.go_far()\n"})
    e = GenomeEngine(repo.root, Store(), runtime_links=True)
    e.record_calls({"format": 1, "commit": e.git.resolve("HEAD"), "tests": [], "calls": [["m.py::use", "m.py::A.go_far", []]]})
    x = stamped(e.snapshot())["m.py::use", "m.py::A.go_far"]
    assert x.provenance.value == "heuristic" and 0.5 < x.confidence < 0.95


def test_a_changed_function_makes_its_calls_stale(engine, repo):
    engine.record_calls(record(engine))
    (repo.root / "m.py").write_text("\n\n" + FILES["m.py"].replace("return 2", "return 3"))  # moved down as well, which does not matter
    s = engine.snapshot_worktree()
    assert set(observed(s)) == {("m.py::pick", "m.py::one")} and s.stats["runtime_stale"] == 1
    assert engine.runtime.stale(s) == {("m.py::pick", "m.py::two"): ["callee"]}
    hint = stamped(s)["m.py::pick", "m.py::two"]
    assert not hint.provenance.verified and hint.confidence < 0.5 and hint.attrs["runtime"]["stale"] == ["callee"] and "changed since" in hint.evidence
    assert "tests/test_m.py::test_b" in engine.tests_for(s, ["m.py::two"]), "the tests that ran it before the change are still wanted"
    (repo.root / "m.py").write_text(FILES["m.py"])
    assert len(observed(engine.snapshot_worktree())) == 2


def test_a_stale_call_never_hides_a_static_edge(engine, repo):
    engine.record_calls(record(engine))
    (repo.root / "m.py").write_text(FILES["m.py"].replace("def sure(): return one()", "def sure(): return one() + 1"))
    s = engine.snapshot_worktree()
    e = stamped(s)["m.py::sure", "m.py::one"]
    assert (e.provenance.value, e.confidence, e.attrs["runtime"]["stale"]) == ("resolver", 0.95, ["caller"])
    (repo.root / "m.py").write_text("def one(): return 1\n")
    s = engine.snapshot_worktree()
    assert not stamped(s) and s.stats["runtime_gone"] == 3


CLASSES = """class A:
    def run(self): return 1
    def other(self): return 2
class B(A): pass
def use(x, name): return getattr(x, name)()
"""


@pytest.mark.parametrize("old, new, changed", [
    ("return 2", "return 3", None),  # another method of the class
    ("class A:", "class A(dict):", ["class of the callee"]),
    ("class B(A): pass", "class B(A):\n    def run(self): return 9", ["class of the callee"]),  # an override
    ("return getattr", "return  getattr", None),
    ("return getattr(x, name)()", "return None", ["caller"]),
])  # fmt: skip
def test_what_makes_a_call_stale(repo, old, new, changed):
    repo.commit({"m.py": CLASSES})
    e = GenomeEngine(repo.root, Store(), runtime_links=True)
    pair = ("m.py::use", "m.py::A.run")
    e.record_calls({"format": 1, "commit": e.git.resolve("HEAD"), "tests": [], "calls": [[*pair, []]]})
    assert old in CLASSES
    (repo.root / "m.py").write_text(CLASSES.replace(old, new))
    assert stamped(e.snapshot_worktree())[pair].attrs["runtime"].get("stale") == changed


def test_versions_of_two_branches_live_side_by_side(repo):
    repo.commit(FILES)
    e = GenomeEngine(repo.root, Store(), runtime_links=True)
    first = record(e)
    e.record_calls(first)
    repo.commit({"m.py": FILES["m.py"].replace("return 2", "return 3")})
    assert len(observed(e.snapshot())) == 1
    e.record_calls(record(e))
    assert len(observed(e.snapshot())) == len(observed(e.snapshot(first["commit"]))) == 2


def test_incremental_full_and_restarted_engines_agree(repo):
    repo.commit(FILES)
    store = Store()
    full, inc = GenomeEngine(repo.root, store, runtime_links=True), GenomeEngine(repo.root, store, incremental_link=True, runtime_links=True)
    before = inc.snapshot()
    full.record_calls(record(full))
    assert len(before.edges) < len(inc.snapshot().edges), "recorded through another engine"
    for text in (FILES["m.py"], FILES["m.py"].replace("n]()", "n] ()  "), FILES["m.py"].replace("return 1", "return 11"), "def one(): return 1\n"):
        (repo.root / "m.py").write_text(text)
        new = GenomeEngine(repo.root, store, runtime_links=True)
        a, b, c = (x.snapshot_worktree() for x in (full, inc, new))
        assert a.nodes == b.nodes == c.nodes and a.edges == b.edges == c.edges


def test_a_damaged_record_counts_for_nothing(repo):
    repo.commit(FILES)
    store = Store()
    store.cache_put("runtime", "calls:2", b"not zlib")
    e = GenomeEngine(repo.root, store, runtime_links=True)
    assert not stamped(e.snapshot())
    e.record_calls(record(e))
    assert len(observed(e.snapshot())) == 2


@pytest.mark.parametrize("bad", [
    None, {}, {"format": 2}, {"commit": "HEAD"}, {"commit": "--all"}, {"tests": "x"}, {"calls": [["a", "b"]]}, {"calls": [["a", "b", [9]]]}, {"calls": [["a", "b", [-1]]]},
    {"calls": [["a", 1, []]]}, {"calls": [["a" * 501, "b", []]]},
])  # fmt: skip
def test_records_are_checked(engine, bad):
    with pytest.raises(ValueError):
        engine.record_calls(bad if not bad or bad.get("format") == 2 else {**record(engine), **bad})


def test_off_by_default(repo):
    repo.commit(FILES)
    with pytest.raises(ValueError):
        repo.engine.record_calls(record(repo.engine))


SHOP = {
    "shop/__init__.py": "",
    "shop/m.py": "class Money:\n    def __add__(self, o): return self\n    def cents(self): return 1\nclass Coin(Money):\n    pass\n"
    "class Till:\n    def __init__(self, make): self.held = make()\nMAKERS = {}\ndef make(kind): return globals()[kind]()\ndef sure(): return Money()\n",
    "use.py": "from shop.m import Till, make, sure\n"
    "def total(): return make('Money').cents()\ndef add(): return make('Money') + 1\ndef drawer(t: Till): return t.held.cents()\ndef plain(): return sure().cents()\n",
}
TYPES = [["shop/m.py::make", "", "shop/m.py::make", "inst", "shop/m.py::Money"],
         ["shop/m.py::Till", "held", "shop/m.py::Till.__init__", "inst", "shop/m.py::Money"]]  # fmt: skip


def shop(repo, types=TYPES):
    e = GenomeEngine(repo.root, Store(), runtime_links=True)
    before = e.snapshot()
    e.record_calls({"format": 1, "commit": e.git.resolve("HEAD"), "tests": [], "calls": [], "types": types})
    return e, before


def calls(s):
    return {(e.src, e.dst): e for e in s.edges if e.kind.value == "calls"}


def test_an_observed_type_helps_callers_that_never_ran(repo):
    repo.commit(SHOP)
    e, before = shop(repo)
    new = {k: x for k, x in calls(e.snapshot()).items() if k not in calls(before)}
    assert {("use.py::add", "shop/m.py::Money.__add__")} <= set(new)
    x = calls(e.snapshot())["use.py::drawer", "shop/m.py::Money.cents"]
    assert not x.provenance.verified
    assert all(x.provenance.value == "heuristic" and x.attrs["why"] == "type observed in a run" and x.confidence < 0.9 for x in new.values())


def test_observed_types_leave_every_static_edge_as_it_is(repo):
    repo.commit(SHOP)
    # The second one contradicts what the code says.
    e, before = shop(repo, [*TYPES, ["shop/m.py::sure", "", "shop/m.py::sure", "inst", "shop/m.py::Till"]])
    after = {(x.src, x.dst, x.kind): x for x in e.snapshot().edges}
    assert all(after[x.src, x.dst, x.kind] == x for x in before.edges)
    assert calls(before)["use.py::plain", "shop/m.py::Money.cents"].provenance.value == "resolver"


def test_a_type_from_changed_code_says_so_and_goes_with_its_class(repo):
    repo.commit(SHOP)
    e, _ = shop(repo)
    m = repo.root / "shop/m.py"
    m.write_text(SHOP["shop/m.py"].replace("return globals()[kind]()", "return globals()[str(kind)]()"))
    x = calls(e.snapshot_worktree())["use.py::add", "shop/m.py::Money.__add__"]
    assert x.attrs["why"] == "type observed before a change" and not x.provenance.verified
    m.write_text(SHOP["shop/m.py"].replace("class Money", "class Cash").replace("(Money)", "(Cash)"))
    s = e.snapshot_worktree()
    assert not any(k[0] == "use.py::add" and "__add__" in k[1] for k in calls(s))
    full = GenomeEngine(repo.root, e.store, runtime_links=True, incremental_link=False).snapshot_worktree()
    assert [x.model_dump() for x in full.edges] == [x.model_dump() for x in s.edges]


@pytest.mark.parametrize("bad", [
    "x", [1], [["a", "", "a", "inst"]], [["a", "", "a", "other", "b"]], [["a", 1, "a", "inst", "b"]], [["a" * 1000, "", "a", "inst", "b"]],
])  # fmt: skip
def test_malformed_types_are_refused(repo, bad):
    repo.commit(SHOP)
    with pytest.raises(ValueError):
        shop(repo, bad)
