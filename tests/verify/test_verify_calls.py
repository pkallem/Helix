"""Calls seen in coverage runs, from the sandbox to the graph."""

import json

import pytest

from helix.core.store import Store
from helix.genome.engine import GenomeEngine
from helix.verify.calls import Calls
from helix.verify.runner import Plan, Runner

FILES = {
    "lib/__init__.py": "",
    "lib/m.py": """
        import functools
        import operator

        class V:
            def __init__(self, n):
                self.n = n
            def __add__(self, o):
                return V(self.n + o.n)

        def pick(table, k):
            return operator.itemgetter(k)(table)()

        def one():
            return 1

        def two():
            return 2

        def gen():
            yield one()

        def lazy(g):
            return list(g)

        def hot(i):
            return i

        def early():
            return hot(0)

        def late():
            return hot(1)

        async def co():
            return two()

        def through(xs):
            return functools.reduce(lambda a, b: a + b, xs)

        AT_IMPORT = one()
        """,
    "tests/test_m.py": """
        import asyncio
        import pytest
        import lib.m as m

        @pytest.fixture(scope="module")
        def shared():
            return m.pick({"k": m.two}, "k")

        @pytest.mark.parametrize("k", ["a", "b"])
        def test_pick(k):
            assert m.pick({"a": m.one, "b": m.two}, k)

        def test_shared(shared):
            assert shared == 2

        def test_operators():
            assert m.through([m.V(1), m.V(2)]).n == 3

        def test_generators():
            assert m.lazy(m.gen()) == [1]

        def test_hot():
            for _ in range(150):
                m.early()
            m.late()

        def test_async():
            assert asyncio.run(m.co()) == 2

        def test_fails():
            m.early()
            assert False
        """,
}


@pytest.fixture
def traced(repo, verifier):
    repo.commit(FILES)
    store = Store()
    engine = GenomeEngine(repo.root, store)
    v = verifier(engine, store, record_calls=True)
    return v, engine, v.record_coverage()


def observed(s):
    return {(e.src, e.dst): e for e in s.edges if e.provenance.value == "runtime"}


def test_a_coverage_run_supplies_links(traced):
    v, engine, said = traced
    assert said["tests"] == 7 and said["calls"].split()[0].isdigit() and "0 refused" in said["calls"], said
    s = engine.snapshot()
    got = observed(s)
    e = got["lib/m.py::pick", "lib/m.py::two"]
    assert e.attrs["runtime"]["tests"] == ["tests/test_m.py::test_pick"], "a shared fixture belongs to no single test"
    assert ("lib/m.py::pick", "lib/m.py::one") in got and "tests/test_m.py::test_pick" in engine.tests_for(s, ["lib/m.py::one"])
    seen = {(e.src, e.dst) for e in s.edges if e.attrs.get("runtime")}
    assert ("lib/m.py::through", "lib/m.py::V.__add__") in seen and ("lib/m.py::V.__add__", "lib/m.py::V.__init__") in seen
    assert ("lib/m.py::co", "lib/m.py::two") in seen and ("lib/m.py::late", "lib/m.py::hot") in seen
    assert ("lib/m.py", "lib/m.py::one") in seen, "called on import"
    assert ("lib/m.py::lazy", "lib/m.py::gen") not in seen, "it resumes the generator, but did not call it"


def test_recording_starts_no_run_and_is_off_by_default(repo, verifier, monkeypatch):
    repo.commit(FILES)
    runs, original = [], Runner.run

    def spy(self, box, label, plan, files):
        runs.append(plan)
        return original(self, box, label, plan, files)

    monkeypatch.setattr(Runner, "run", spy)
    results = []
    for on in (False, True):
        runs.clear()
        store = Store()
        engine = GenomeEngine(repo.root, store)
        v = verifier(engine, store, **({"record_calls": True} if on else {}))
        r = v.verify_pair(repo.tx({"lib/x.py": "X = 1\n"}), repo.tx({"lib/y.py": "Y = 1\n"}))
        results.append((r.verdict, sorted(r.regressions), len(runs)))
        traced = [p for p in runs if p.cover]
        assert traced and all(p.calls is on for p in traced)
        assert bool(observed(engine.snapshot())) is on
    assert results[0] == results[1]


def test_calls_seen_in_a_private_commit_reach_the_users_engine(repo, verifier):
    repo.commit(FILES)
    store = Store()
    engine = GenomeEngine(repo.root, store)
    v = verifier(engine, store, record_calls=True)
    a = repo.tx({"lib/m.py": FILES["lib/m.py"].replace("return 2", "return 2 + 0")})
    commit = v.trees.snapshot(a.worktree)
    runner = v._runner(v._settings(commit)[0])
    v._learn(runner, commit, v._execute(runner, commit, "x", Plan(None, None, cover=True, calls=True)), full=False)
    pair = ("lib/m.py::pick", "lib/m.py::two")
    assert pair in observed(engine.snapshot_worktree(a.worktree)) and pair not in observed(engine.snapshot())


def test_a_broken_engine_does_not_disturb_the_run(repo, verifier, monkeypatch):
    repo.commit(FILES)
    store = Store()
    monkeypatch.setattr(GenomeEngine, "record_calls", lambda *_: 1 / 0)
    said = verifier(GenomeEngine(repo.root, store), store, record_calls=True).record_coverage()
    assert said["tests"] == 7 and "ZeroDivisionError" in said["calls"]


PAIR = ("a.py::f", "a.py::g")
FOUND = {PAIR: {"t.py::test_a"}}


def line(**kw):
    return json.dumps({"test": "t.py::test_a", "new": [[0, *PAIR]], "calls": [0], **kw}).encode() + b"\n"


@pytest.mark.parametrize("data, pairs, refused", [
    (line(), FOUND, 0),
    (line(test="t.py::test_a[x::y]"), FOUND, 0),
    (None, {}, 0),
    (b"\xff\n[1]\n7\n" + line()[:-9] + b"\n" + line(), FOUND, 4),
    (b"[" * 100_000 + b"\n" + line(), FOUND, 1),
    (line(new=[[0, "../a.py::f", "a.py::g"]]), {}, 1),
    (line(new=[[0, "/etc/a.py::f", "a.py::g"]]), {}, 1),
    (line(new=[[0, "a.py::f", "b.py::g"]]), {}, 1),  # not in the tree
    (line(new=[[0, "a.py::f", "a.py"]]), {}, 1),  # a file is not called
    (line(new=[[0, "a.py", "a.py::g"]]), {("a.py", "a.py::g"): {"t.py::test_a"}}, 0),
    (line(new=[[0, "a.py::f\n", "a.py::g"]]), {}, 1),
    (line(new=[[0, "a.py::f", "a.py::" + "g" * 500]]), {}, 1),
    (line(new=[[True, *PAIR], ["0", *PAIR], 5]), {}, 3),
    (line(calls=[0, -1, 9, "0", None, 1e99]), FOUND, 0),
    (line(test="../x.py::test"), {PAIR: set()}, 1),
    (line(test="t.py::\x1b[31m"), {PAIR: set()}, 1),
    (line(test=["t.py"]), {}, 1),
])  # fmt: skip
def test_what_the_sandbox_reports_is_checked(data, pairs, refused):
    got = Calls.read(data, {"a.py", "t.py", "x.txt"})
    assert (got.pairs, got.refused) == (pairs, refused)
    assert len(got.record("0" * 40)["calls"]) == len(pairs)


def test_limits(monkeypatch):
    import helix.verify.calls as c

    monkeypatch.setattr(c, "MAX_PAIRS", 2)
    monkeypatch.setattr(c, "MAX_LINKS", 5)
    many = b"".join(line(test=f"t.py::test_{i}", new=[[i, "a.py::f", f"a.py::g{i}"]], calls=list(range(i + 1))) for i in range(9))
    got = Calls.read(many, {"a.py", "t.py"})
    assert got.cut and len(got.pairs) == 2


def test_types_seen_in_a_run(repo, verifier):
    repo.commit({
        "lib/m.py": """
            class Base:
                def go(self):
                    return 1

            class Box:
                def __init__(self, kind):
                    self.held = globals()[kind]()
                    self.made = type("Made", (Base,), {})

            class Nosy:
                def __init__(self):
                    self.n = 1
                def __getattribute__(self, name):
                    raise RuntimeError("nobody may look")

            def make(kind):
                return globals()[kind]()

            def key():
                f = lambda: Base()
                return f() and None

            def nosy():
                return Nosy
            """,
        "tests/test_m.py": """
            import lib.m as m

            def test_make():
                assert m.make("Base").go() == 1
                assert m.Box("Base").made().go() == 1
                m.key()
                try:
                    m.nosy()()
                except RuntimeError:
                    pass
            """,
        "use.py": "from lib.m import make, Box\ndef never_runs(t):\n    make(t).go()\ndef nor_this(b: Box): b.held.go()\n",
    })  # fmt: skip
    store = Store()
    engine = GenomeEngine(repo.root, store)
    v = verifier(engine, store, record_calls=True)
    said = v.record_coverage()
    assert said["tests"] == 1 and "0 refused" in said["calls"], said
    calls = {(e.src, e.dst): e for e in engine.snapshot().edges if e.kind.value == "calls"}
    held = {k: next(iter(next(iter(x.values())).values())) for k, x in engine.runtime.types.items()}
    assert held["lib/m.py::make", ""] == [("inst", "lib/m.py::Base")]
    assert held["lib/m.py::Box", "made"] == [("cls", "lib/m.py::Base")], "a class made at run time counts as its base"
    assert ("lib/m.py::key", "") not in held
    for src in ("use.py::never_runs", "use.py::nor_this"):
        e = calls[src, "lib/m.py::Base.go"]
        assert e.provenance.value == "heuristic" and "observed" in e.attrs["why"]


@pytest.mark.parametrize("line", [
    '{"types": 5}', '{"types": [["x"]]}', '{"types": [["../a.py::f", "", "../a.py::f", "inst", "a.py::B"]]}',
    '{"types": [["a.py::f", "x y", "a.py::f", "inst", "a.py::B"]]}', '{"types": [["a.py::f", "", "a.py::f", "both", "a.py::B"]]}',
])  # fmt: skip
def test_forged_types_are_refused(line):
    c = Calls.read(line.encode(), {"a.py"})
    assert c.refused == 1 and not c.types
