import os
import random

import pytest
from genome_kit import Repo, edge, edges

from helix.core.gitio import GitError
from helix.core.models import NodeKind, Provenance
from helix.core.store import Store
from helix.genome.analyzers import Facts, Registry, default_registry
from helix.genome.engine import GenomeEngine
from helix.genome.graph import to_networkx

BASE = {
    "pkg/__init__.py": "from .a import f\n",
    "pkg/a.py": "def f(x): return g(x)\ndef g(x): return x\n",
    "pkg/b.py": "from pkg import f\nclass B:\n    def run(self): return f(1)\n",
    "tests/test_b.py": "from pkg.b import B\ndef test_run():\n    assert B().run() == 1\n",
    "w/x.ts": "import { y } from './y';\nexport const x = () => y(1);\n",
    "w/y.ts": "export function y(a: number) { return a; }\n",
}


def content(snap):
    d = snap.model_dump()
    return {k: d[k] for k in ("nodes", "edges", "file_hashes", "errors")}


def scratch(repo):
    return GenomeEngine(repo.root, Store(":memory:"))


def test_cache_and_stats(repo, tmp_path):
    repo.store = Store(tmp_path / "g.db")
    repo.engine = GenomeEngine(repo.root, repo.store)
    a = repo.commit(BASE)
    assert a.stats["files_parsed"] == 6 and a.stats["seconds"] > 0
    assert repo.engine.snapshot("HEAD") is a
    b = repo.commit({"pkg/a.py": "def f(x): return x\n"})
    assert (b.stats["files_parsed"], b.stats["files_reused"]) == (1, 5)
    other = GenomeEngine(repo.root, Store(tmp_path / "g.db")).snapshot()  # another process, same database
    assert other.stats["files_parsed"] == 0 and content(other) == content(b)
    # a rename needs no parsing at all
    repo.git("mv", "pkg/a.py", "pkg/c.py")
    assert repo.work().stats["files_parsed"] == 0


def test_worktree_sees_uncommitted_and_untracked_but_not_ignored(repo):
    repo.commit({**BASE, ".gitignore": "ignored.py\n"})
    repo.write({"pkg/a.py": "def f(x, y): return 1\n", "new.py": "from pkg.a import f\ndef n(): f(1, 2)\n", "ignored.py": "z = 1\n",
                "pkg/b.py": None, ".helix-state/x.py": "q = 1\n"})  # fmt: skip
    repo.git("add", "pkg/a.py")
    s = repo.engine.snapshot_worktree(label="t")
    assert s.ref == "worktree:t" and "pkg/b.py" not in s.nodes and "ignored.py" not in s.nodes and ".helix-state/x.py" not in s.nodes
    edge(s, "new.py::n", "pkg/a.py::f", "calls")
    assert repo.engine.source("worktree:t", s.nodes["pkg/a.py::f"]) == "def f(x, y): return 1"
    assert repo.engine.source(str(repo.root), s.nodes["new.py::n"]) == "def n(): f(1, 2)"
    assert "return g(x)" in repo.engine.source("HEAD", repo.engine.snapshot().nodes["pkg/a.py::f"])
    repo.write({".helix-state/x.py": None})
    committed = repo.commit()
    assert content(committed) == content(s)


def test_linked_worktree(repo, tmp_path):
    repo.commit(BASE)
    repo.git("worktree", "add", "-q", "-b", "w1", str(tmp_path / "wt"))
    (tmp_path / "wt/pkg/a.py").write_text("def f(x): return 5\n")
    s = repo.engine.snapshot_worktree(tmp_path / "wt", label="w1")
    assert "pkg/a.py::g" not in s.nodes and "pkg/a.py::g" in repo.engine.snapshot_worktree().nodes


SNIPPETS = [
    "def f(x): return g(x)\n", "def g(x, y=1):\n    return x\n", "from .a import f\n", "from pkg.b import *\n", "import pkg.a as q\nq.f(1)\n",
    "class B:\n    def run(self): return f(1)\n", "class C(B):\n    z: int = 1\n", "X = {'a': 1}\n", "__all__ = ['f']\n", "def broken(:\n",
    "@app.get('/x')\ndef h(): ...\n", "import os\nos.environ['K']\n", "def test_q():\n    assert f(1)\n", "x = B()\nx.run()\n",
]  # fmt: skip
TS = ["export const a = () => b();\n", "export function b() {}\n", "import { b } from './y';\n", "export * from './x';\n", "class Q { m() { this.m(); } }\n", "export { b as c };\n"]


@pytest.mark.parametrize("incremental_link", [False, True])
@pytest.mark.parametrize("seed", range(3))
def test_incremental_equals_from_scratch(tmp_path, seed, incremental_link):
    """Random edits, moves and deletions; after each, a warm engine must agree with a cold one."""
    rng = random.Random(seed)
    repo = Repo(tmp_path / "r")
    repo.engine = GenomeEngine(repo.root, repo.store, incremental_link=incremental_link)
    repo.commit(BASE)
    names = ["pkg/__init__.py", "pkg/a.py", "pkg/b.py", "pkg/sub/c.py", "pkg/sub/__init__.py", "tests/test_b.py", "conftest.py", "a.py"]
    for step in range(12):
        for _ in range(rng.randint(1, 3)):
            ts = rng.random() < 0.25
            p = rng.choice(["w/x.ts", "w/y.ts", "w/z/index.ts"] if ts else names)
            f = repo.root / p
            act = rng.random()
            if act < 0.2 and f.exists():
                f.unlink()
            elif act < 0.35 and f.exists():
                f.rename(f.with_name(rng.choice(["m", "n"]) + f.suffix))
            else:
                old = f.read_text() if f.exists() and rng.random() < 0.5 else ""
                repo.write({p: old + "".join(rng.sample(TS if ts else SNIPPETS, 3))})
        warm = repo.engine.snapshot_worktree()
        cold = scratch(repo).snapshot_worktree()
        assert content(warm) == content(cold), f"seed {seed} step {step}"
        assert cold.stats["files_reused"] < 3 or warm.stats["files_reused"] > 0
        ids = set(warm.nodes)
        assert all(e.src in ids and e.dst in ids for e in warm.edges)
        assert all(e.confidence < 0.6 for e in warm.edges if e.provenance == Provenance.HEURISTIC)
        if rng.random() < 0.4:
            assert content(repo.commit()) == content(warm)


def test_hostile_and_odd_files_do_not_fail_a_snapshot(repo):
    deep = "x = " + "(" * 3000 + "1" + ")" * 3000 + "\n"
    chain = "y = " + " + ".join(["1"] * 6000) + "\n"
    (repo.root / "real.py").write_text("def ok(): return 1\n")
    os.symlink("real.py", repo.root / "link.py")
    os.symlink("/etc", repo.root / "etc")
    os.symlink("nowhere", repo.root / "dangling.py")
    s = repo.commit({
        "bad.py": "def f(:\n  x\ndef good(): return 1\n", "latin.py": "# caf\xe9\nname = 'caf\xe9'\n".encode("latin-1"),
        "cookie.py": "# -*- coding: latin-1 -*-\nname = '\xe9'\n".encode("latin-1"), "nul.py": b"x = 1\0\0", "empty.py": "", "bom.py": b"\xef\xbb\xbfz = 1\n",
        "big.py": "x = 1\n" * 300_000, "min.js": "var a=1;" * 20_000, "deep.py": deep, "chain.py": chain, "crlf.py": b"def a():\r\n    return 1\r\n",
        "sp ace/\xfcn\u00ef.py": "def u(): ...\n", "bad.ts": "export function f( { \n", "data.bin": bytes(range(256)) * 10,
    })  # fmt: skip
    assert {"bad.py", "latin.py", "nul.py", "big.py", "min.js", "bad.ts"} <= set(s.errors)
    assert "line 1" in s.errors["bad.py"] and "bad.py::good" in s.nodes
    assert "link.py" not in s.nodes and "etc" not in s.nodes and "cookie.py" not in s.errors
    assert s.nodes["latin.py::name"].value == '"caf\xe9"' and "bom.py::z" in s.nodes and "sp ace/\xfcn\u00ef.py::u" in s.nodes
    assert "big.py" in s.nodes and s.nodes["big.py"].attrs["skipped"]
    assert content(repo.engine.snapshot_worktree()) == content(s)


def test_analyzer_registry_is_open(repo):
    class Lua:
        name, version = "lua", "1"

        def variant(self, path):
            return "lua" if path.endswith(".lua") else None

        def analyze(self, data, variant):
            if b"boom" in data:
                raise RuntimeError("boom")
            return Facts(language="lua", symbols=[{"kind": "function", "name": "f", "qualname": "f", "start_line": 1, "end_line": 1, "signature": None,
                                                   "fields": {}, "value": None, "doc": None, "sig_hash": "", "body_hash": "b", "is_public": True,
                                                   "complexity": 1, "attrs": {}, "sketch": []}])  # fmt: skip

    reg = default_registry()
    reg.register(Lua())
    repo.commit({"a.lua": "x", "b.lua": "boom", "c.py": "y = 1\n"})
    s = GenomeEngine(repo.root, Store(":memory:"), reg).snapshot()
    assert "a.lua::f" in s.nodes and "c.py::y" in s.nodes and "boom" in s.errors["b.lua"]
    assert "c.py::y" not in GenomeEngine(repo.root, Store(":memory:"), Registry([Lua()])).snapshot().nodes


def test_impact_dependencies_tests(repo):
    s = repo.commit(BASE)
    e = repo.engine
    items = {i.symbol_id: i for i in e.impact(s, ["pkg/a.py::g"])}
    assert items["pkg/a.py::f"].distance == 1 and items["pkg/b.py::B.run"].distance == 2
    run = items["tests/test_b.py::test_run"]
    assert run.path == ["pkg/a.py::g", "pkg/a.py::f", "pkg/b.py::B.run", "tests/test_b.py::test_run"]
    assert 0.8 < run.confidence < 1
    assert max(i.distance for i in e.impact(s, ["pkg/a.py::g"], max_depth=1)) == 1
    assert e.impact(s, ["pkg/a.py::g"], min_confidence=0.99) == [] and e.impact(s, ["nope"]) == []
    assert [i.symbol_id for i in e.dependencies(s, ["pkg/b.py::B.run"])] == ["pkg/a.py::f", "pkg/a.py::g"]
    assert e.tests_for(s, ["pkg/a.py::g"]) == ["tests/test_b.py::test_run"]
    assert e.tests_for(s, ["pkg/a.py"]) == ["tests/test_b.py::test_run"]
    assert "pkg/b.py" in {i.symbol_id for i in e.impact(s, ["pkg/__init__.py"])}


def test_search(repo):
    s = repo.commit({"pay.py": "def refund_payment(order_id):\n    '''Return money to a customer.'''\ndef other(): ...\nclass PaymentGateway: ...\n", "t.py": "x = 1\n"})
    ids = [n.id for n in repo.engine.search(s, "refund payment")]
    assert ids[0] == "pay.py::refund_payment"
    assert repo.engine.search(s, "customer money")[0].id == "pay.py::refund_payment"
    assert repo.engine.search(s, "PaymentGateway", limit=1)[0].id == "pay.py::PaymentGateway"
    assert repo.engine.search(s, "  ") == [] and repo.engine.search(s, "zzzqqq") == []


def test_ingest_trace(repo):
    s = repo.commit({"a.py": "def f(cb): return globals()[cb]()\ndef g():\n    def inner(): return 1\n    return f('inner')\ndef h(): return f('g')\n"})
    t = repo.engine.ingest_trace(s, [("a.py::f", "a.py::g.<locals>.inner"), ("a.py::h", "a.py::f"), ("zzz.py::q", "a.py::f"), ("a.py::f", "a.py::g.<locals>.<lambda>")])
    assert edge(t, "a.py::f", "a.py::g.inner", "calls").provenance == Provenance.RUNTIME
    assert edge(t, "a.py::h", "a.py::f", "calls").attrs["static"] == "resolver"
    assert (t.stats["runtime_added"], t.stats["runtime_confirmed"], t.stats["runtime_unknown"]) == (2, 1, 1)
    assert not [e for e in s.edges if e.provenance == Provenance.RUNTIME], "the cached snapshot must stay untouched"
    assert "a.py::f" in {i.symbol_id for i in repo.engine.impact(t, ["a.py::g.inner"])}


def test_networkx_and_bad_refs(repo):
    s = repo.commit(BASE)
    g = to_networkx(s)
    assert g.number_of_nodes() == len(s.nodes) and g.number_of_edges() == len(s.edges)
    assert g["pkg/a.py::f"]["pkg/a.py::g"]["calls"]["provenance"] == "resolver"
    for bad in ("--all", "nope", ""):
        with pytest.raises(GitError):
            repo.engine.snapshot(bad)
    node = s.nodes["pkg/a.py::f"].model_copy(update={"path": "../../etc/passwd"})
    with pytest.raises(ValueError):
        repo.engine.source(repo.root, node)
    assert s.nodes["pkg/b.py::B"].kind == NodeKind.CLASS and not edges(s, "co_changes")


def test_empty_repository_tree(repo):
    s = repo.commit({})
    assert set(s.nodes) == {"."} and s.edges == []
