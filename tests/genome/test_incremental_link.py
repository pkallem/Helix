"""The linker reuses per-file results between snapshots. These edits are chosen to break that:
shadowing modules, import cycles, star re-exports, classes whose bases move, unique names that stop
being unique, and fixtures or schema files that appear and disappear."""

import random

import pytest

from helix.core.store import Store
from helix.genome.analyzers import default_registry
from helix.genome.linker import Linker, LinkState
from helix.genome.runtime import RuntimeLinks

PY = [
    "from {m} import *\n", "from .{m} import {n}\n", "from {m} import {n} as {k}\n", "import {m}\n{k} = {m}.{n}\n", "from . import {m}\n",
    "try:\n    from {m} import {n}\nexcept ImportError:\n    from {k} import {n}\n", "__all__ = ['{n}', '{k}']\n",
    "class {n}({k}):\n    def run(self): return self.{m}()\n    def {m}(self): return {k}()\n", "class {n}:\n    peer: {k}\n    def {m}(self): return self.peer.{m}()\n",
    "class {n}(Base):\n    def __init__(self, x: {k}): self.x = x; self.y = self.x.y\n    def go(self): self.x.{m}(); self.y.only_here()\n",
    "def {n}(a): return {k}(a)\n", "def {n}():\n    v = {k}()\n    return v\n", "def {n}() -> '{k}': ...\n", "{n} = {k}\n", "{n} = {k}()\n",
    "def use(z):\n    z.only_here(); {n}().{m}(); {k}.{n}.{m}()\n    return {n}\n", "def only_here(): raise NotImplementedError\n",
    "class Q({n}):\n    def only_here(self): return 1\n", "import pytest\n@pytest.fixture\ndef {n}(): return {k}()\n", "def test_a({n}, {k}): {n}.{m}(); assert {k}\n",
    "q = 'SELECT * FROM {m} WHERE 1'\n", "from django.conf import settings\nx = settings.{n}\n", "@{k}.get('/{m}')\ndef {n}(): ...\n",
    "def s{n}(d):\n    r = d.run('SELECT x.{n}, y FROM {m} x JOIN b ON b.y = x.id')\n    d.run(f'SELECT {n} FROM {m} WHERE {{r}}')\n    return r\n",
    "def mig(d): d.run('CREATE TABLE {m} (id INT, {n} TEXT)')\n", "op.add_column('{m}', sa.Column('{n}', sa.Text()))\n",
    "def f{n}(): return 1\nf{n} = {k}\ndef u(): f{n}()\n", "def g(o): o.peer = {n}(); global {n}; {n} = {k}\n", "import {m}\n{m}.{n} = {k}\n",
    "class {n}({k}, {n}x):\n    def {m}(self): return super().{m}()\n    def __add__(self, o): return self\n", "class {n}x({k}):\n    def {m}(self): ...\n",
    "def ops(x: {n}, y: '{k}'):\n    with x as z: z + y; len(x); x[1]; x == y\n    for i in y: i.{m}()\n    x = {k}(); x.{m}(); cb(x); getattr(x, 'a')()\n",
    "import pytest\n@pytest.fixture(autouse=True)\ndef auto{n}(): return {k}()\n", "class TestZ({n}):\n    def setUp(self): {k}()\n    def test_z(self): self.{m}()\n",
    "class {n}:\n    def setUp(self): {k}()\n    def test_i(self): {k}().{m}()\n", "from typing import Protocol\nclass {n}(Protocol):\n    def {m}(self): ...\n",
    "def p{n}(x, y=None, *, z: Callable = None):\n    x.{m}(); y(); z(); q = x or y\n    for i, j in [(x, y)]: i.{m}(); j()\n    if q: return q\n    return x, y\n",
    "def r{n}():\n    p{k}({n}(), {k}, z={m}); a, b = p{n}({k}, z={n}); a.{m}(); b.{m}()\n    return p{n}\n", "T = {{'a': {n}, 'b': p{k}, **{k}}}\nT['a'](); T.get('b')({n}())\n",
    "@dataclass\nclass {n}:\n    f: Callable\n    {m}: {k} = None\n    def go(self): self.f(); self.{m}.{m}()\n", "{n}({k}, {m}=p{n}).go()\n",
    "def d{n}(fn):\n    def w(*a): return fn(*a)\n    return w\n", "@d{n}\ndef p{k}(x): return x.{m}\n", "@{n}\nclass {k}: pass\n",
    "if {k}:\n    def {n}(a): return a\nelse:\n    class {n}({k}): pass\n", "class {k}:\n    a = {n}()\n    def __set__(self, o, v): v.{m}()\n    def __call__(self): self.a = {k}; return type(self)()\n",
    "class {n}({k}):\n    def setup_method(self): self.{m} = {k}; self.a, self.b = {k}(), {n}\n    def test_z(self): self.{m}().a(); self.b()\n",
    "@pytest.mark.parametrize('{m},z', [({n}, 1), ({k}(), 2)])\ndef test_p({m}, z): {m}(); {m}.a()\n", "def __getattr__(n): return {k}\n",
    "import collections.abc\nclass {n}(collections.abc.Mapping):\n    def __getitem__(self, i): return {k}()\n    def __iter__(self): yield {k}()\n    def __len__(self): return 1\n",
    "{k} = APIRouter(prefix='/{m}')\n", "app.include_router({n}, prefix='/z')\n", "def t(c): c.get('/z/{m}')\n",
    "class {n}({k}, metaclass=M{n}):\n    __radd__ = {m} = {k}\n    def __getattr__(self, x) -> 'T': return {k}()\n    def __neg__(self): return {n}()\n",
    "class M{n}(type):\n    def __call__(cls, *a): return super().__call__(*a)\n", "{k} = {n}\nclass H{n}:\n    A: TypeAlias = {n}\n    {n}: TypeAlias = {k}\nclass {n}(H{k}.A): ...\n",
    "def o(x: {n}):\n    y = {n}() + x; y.{m}(); (-y).go(); abs(x).{m}(); y += x; y.peer.{m}(); {{x: y}}[x]; x in y\n",
    "class C{n}:\n    def __init__(self):\n        self.t = type('{k}', ({n},), {{}}); self.{m} = types.new_class('{n}', ({k},))\n    def mk(self): self.t().{m}(); self.{m}().go()\n",
    "if TYPE_CHECKING:\n    class {n}({k}):\n        def {m}(self) -> {k}: ...\nelse:\n    class {n}({k}): __mul__ = {m}\n", "def odd(z): z.r{n}().{m}(); (r{n}() + 1).go(); {n}().peer.t.{m}()\n",
]  # fmt: skip
JS = [
    "export * from './{m}';\n", "import {{ {n} as {k} }} from './{m}';\n", "import {k} from './{m}';\n", "export {{ {n} }} from './{m}';\n",
    "export class {n} extends {k} {{ {m}() {{ return this.{m}(); }} }}\n", "export const {n} = () => {k}().{m}();\n", "export default {k};\n",
    "module.exports = {{ {n} }};\n", "const {{ {n} }} = require('./{m}');\n", "export function {n}(p: {k}): {n} {{ return p.{m}(); }}\n",
]  # fmt: skip
MODS = ["a", "b", "c"]
PATHS = ["a.py", "b.py", "c.py", "p/__init__.py", "p/a.py", "p/b.py", "a/__init__.py", "src/a.py", "src/b.py", "p/q/a.py", "conftest.py", "tests/conftest.py",
         "tests/test_a.py", "p/settings.py", "w/a.ts", "w/b.ts", "w/c/index.ts", "w/c.js", "s.sql", "p/r.sql"]  # fmt: skip


def text(rng, path):
    if path.endswith(".sql"):
        return rng.choice(("CREATE TABLE {t} (id INT);", "CREATE TABLE {t} (id INT, a TEXT, y INT);", "ALTER TABLE {t} ADD COLUMN b INT;",
                           "ALTER TABLE {t} DROP COLUMN a;", "ALTER TABLE {t} RENAME TO b;", "SELECT a, y FROM {t};")).format(t=rng.choice(MODS))
    pool = PY if path.endswith(".py") else JS
    return "".join(rng.choice(pool).format(m=rng.choice(MODS), n=rng.choice("ABC"), k=rng.choice("ABC")) for _ in range(rng.randint(1, 5)))


class Backwards(Linker):
    """Links files in the opposite order. Cells must not notice."""

    def config_nodes(self):
        out = super().config_nodes()
        self.files = dict(reversed(self.files.items()))
        return out

    def link_endpoints(self):
        self.files = dict(reversed(self.files.items()))
        return super().link_endpoints()


def random_types(rng, blobs) -> RuntimeLinks:
    """What a run may claim to have seen, right or wrong, about names that may or may not exist."""
    out = RuntimeLinks(Store(":memory:"))
    names = lambda *forms: f"{rng.choice([p for p in PATHS if p.endswith('.py')])}::{rng.choice(forms).format(n=rng.choice('ABC'), m=rng.choice(MODS))}"  # noqa: E731
    for _ in range(40):
        ran, attr = names("{n}", "r{n}", "{n}.{m}", "p{n}", "{n}.__getattr__"), rng.choice(["", "", "a", "b", "peer", "t", "f"])
        out.types[names("{n}", "C{n}") if attr else ran, attr] = {ran: {rng.choice("xy"): [(rng.choice(["inst", "cls"]), names("{n}", "C{n}"))]}}
    return out


def by_id(edges):
    return {(e.src, e.dst, e.kind): e for e in edges}


@pytest.mark.parametrize("seed", range(12))
def test_reused_cells_equal_a_full_link(seed):
    rng = random.Random(seed)
    reg = default_registry()
    parsed = {}
    state = LinkState()
    tree = {p: text(rng, p) for p in rng.sample(PATHS, 9)}
    reused = 0
    runtime = None
    for step in range(60):
        for _ in range(rng.choice([1, 1, 2, 4])):
            p, act = rng.choice(PATHS), rng.random()
            if p in tree and act < 0.25:
                del tree[p]
            elif p in tree and act < 0.35:
                tree[rng.choice([q for q in PATHS if q.rpartition(".")[2] == p.rpartition(".")[2]])] = tree.pop(p)
            else:
                tree[p] = text(rng, p) if rng.random() < 0.7 or p not in tree else tree[p] + text(rng, p)
        for p, t in tree.items():
            if (p.rpartition(".")[2], t) not in parsed:
                a, v = reg.find(p)
                parsed[(p.rpartition(".")[2], t)] = a.analyze(t.encode(), v)
        order = sorted(tree)
        facts = {p: parsed[(p.rpartition(".")[2], tree[p])] for p in order}
        blobs, keys = {p: str(hash(tree[p])) for p in order}, {p: tree[p] for p in order}
        if seed % 3 == 0 and step % 5 == 0:  # types seen in runs are one more input
            runtime = rng.choice([None, random_types(rng, blobs)])
        warm = Linker(facts, blobs, {}, keys, state, runtime)
        nodes, edges = warm.run()
        cold = Linker(facts, blobs, {}, keys, LinkState(), runtime)
        nodes2, edges2 = cold.run()
        assert nodes == nodes2, (seed, step)
        assert edges == edges2, (seed, step, [e for e in edges if e not in edges2][:3], [e for e in edges2 if e not in edges][:3])
        if step % 4 == 0:
            assert by_id(Backwards(facts, blobs, {}, keys, LinkState(), runtime).run()[1]) == by_id(edges), (seed, step)
        reused += cold.relinked - warm.relinked
    assert reused > 60, "the test must exercise reuse"


def test_new_override_and_new_fixture_reach_unchanged_files(repo):
    repo.engine.incremental_link = True
    a = repo.commit({
        "base.py": "class P:\n    def go(self): raise NotImplementedError\ndef run(p: P): p.go()\n",
        "tests/test_x.py": "def test_x(thing): thing.act()\n", "conftest.py": "",
    })  # fmt: skip
    b = repo.work({
        "impl.py": "from base import P\nclass Q(P):\n    def go(self): return 1\n",
        "conftest.py": "import pytest\nclass T:\n    def act(self): ...\n@pytest.fixture\ndef thing(): return T()\n",
    })  # fmt: skip
    new = {(e.src, e.dst) for e in b.edges} - {(e.src, e.dst) for e in a.edges}
    assert {("base.py::run", "impl.py::Q.go"), ("tests/test_x.py::test_x", "conftest.py::T.act")} <= new
    gone = repo.work({"impl.py": None, "conftest.py": ""})
    assert {(e.src, e.dst) for e in gone.edges} == {(e.src, e.dst) for e in a.edges}


def test_a_cycle_of_base_classes_does_not_depend_on_who_asks_first(repo):
    text = {
        "a.py": "from b import B\nclass A(B):\n    def go(self): return self.stop()\n",
        "b.py": "from a import A\nclass B(A):\n    def stop(self): return self.go()\n",
        "c.py": "from a import A\nclass C(A):\n    def run(self): return self.stop()\n",
    }
    reg = default_registry()
    facts = {p: reg.find(p)[0].analyze(t.encode(), reg.find(p)[1]) for p, t in text.items()}
    seen = [by_id(kind(facts, dict.fromkeys(facts, "x"), {}, text, LinkState()).run()[1]) for kind in (Linker, Backwards)]
    assert seen[0] == seen[1]
