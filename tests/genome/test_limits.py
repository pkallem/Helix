"""Evaluation stays near-linear on code that is made to blow it up. Work is counted, not timed, so a slow machine does not matter."""

import random

import pytest

from helix.genome import linker as L
from helix.genome.analyzers import default_registry
from helix.genome.linker import MANY, MANY_EXT, Linker, LinkState, merge
from test_incremental_link import PATHS, Backwards, by_id, text

OPS = ["__add__", "__sub__", "__mul__", "__truediv__", "__pow__", "__mod__", "__rshift__", "__and__"]
SIGN = dict(zip(OPS, ["+", "-", "*", "/", "**", "%", ">>", "&"]))


def counted(files, monkeypatch, order=Linker):
    """(linker, edges, evaluation steps, the most values one result had)"""
    reg = default_registry()
    facts = {p: reg.find(p)[0].analyze(t.encode(), reg.find(p)[1]) for p, t in files.items()}
    steps, widest = [0], [0]
    cached = Linker.cached

    def count(self, key, compute, cut=L.NOTHING):
        def one_step():
            steps[0] += 1
            if steps[0] > 3_000_000:
                pytest.fail("evaluation does not end")
            res = compute()
            if isinstance(res, tuple) and isinstance(res[0], list):
                widest[0] = max(widest[0], len(res[0]))
            return res
        return cached(self, key, one_step, cut)

    monkeypatch.setattr(Linker, "cached", count)
    k = order(facts, dict.fromkeys(files, "x"), {}, dict(files), LinkState())
    edges = k.run()[1]
    monkeypatch.setattr(Linker, "cached", cached)
    return k, edges, steps[0], widest[0]


def calls(edges):
    return {(e.src.partition("::")[2], e.dst.partition("::")[2]): e for e in edges if e.kind.value == "calls"}


def test_arithmetic_on_outside_values_keeps_no_history(monkeypatch):
    """Every function gives one of two results of the one before it: 2 ** 40 different ways to get a number."""
    n = 40
    k, edges, steps, widest = counted({"m.py": "import numpy as np\ndef f0(q): return np.zeros(3)\n" + "".join(
        f"def f{i}(q):\n    if q: return f{i - 1}(q) + 1\n    return 2 * f{i - 1}(q)\n" for i in range(1, n))}, monkeypatch)  # fmt: skip
    assert steps < 3000 and widest <= L.MAX_EXT + L.MAX_VALUES
    assert k.limited == {"m.py"}
    assert calls(edges)["f39", "f38"].provenance.value == "resolver"


def classes(n):
    """n classes whose operators give each other, and functions that mix them."""
    out = []
    for i in range(n):
        out.append(f"class C{i}:\n")
        for j, op in enumerate(OPS):
            a, b = (i * 7 + j) % n, (i * 3 + j * 5 + 1) % n
            out.append(f"    def {op}(self, o):\n        if o: return self {SIGN[OPS[(j + 1) % 8]]} C{a}()\n        return C{b}() {SIGN[OPS[(j + 3) % 8]]} self\n")
        out.append(f"    def go(self): return (self + C{(i + 1) % n}()) * self\n")
    out += [f"def f{i}(x): return (C{i}() + x).go() - f{(i + 1) % n}(x)\n" for i in range(n)]
    return "".join(out)


def test_operators_that_call_each_other_across_classes(monkeypatch):
    small, large = (counted({"m.py": classes(n)}, monkeypatch) for n in (40, 80))
    assert large[2] < 3 * small[2], "twice the code, about twice the work"
    large = counted({"m.py": classes(160)}, monkeypatch)  # so deep that evaluation starts again a few times
    assert large[2] < 8 * small[2] + L.MAX_DETOURS * L.MAX_NESTING and large[3] <= L.MAX_EXT + L.MAX_VALUES
    assert large[0].limited == {"m.py"}
    assert ("f3", "C3.__init__") not in calls(large[1])
    assert all(e.provenance.value != "resolver" for (a, b), e in calls(large[1]).items() if b.endswith(".go")), "unknown is never made certain"


def test_a_wide_union_is_unknown_not_a_part_of_it(monkeypatch):
    n = 300
    src = "".join(f"class K{i}:\n    def act(self): return K{i}()\n" for i in range(n))
    src += "def pick(n):\n" + "".join(f"    if n == {i}: return K{i}()\n" for i in range(n)) + "def few(n):\n    if n: return K1()\n    return K2()\n"
    src += "def use(n): pick(n).act()\ndef use_few(n): few(n).act()\ndef more(n):\n    x = pick(n)\n    x = K7()\n    x.act()\n"
    k, edges, steps, widest = counted({"m.py": src}, monkeypatch)
    c = calls(edges)
    assert steps < 12_000 and widest <= L.MAX_EXT + L.MAX_VALUES
    assert {b for a, b in c if a == "use_few"} == {"few", "K1.act", "K2.act"}
    for f in ("use", "more"):
        assert all(e.provenance.value == "heuristic" for (a, b), e in c.items() if a == f and b.endswith(".act"))
    assert ("more", "K7") in c and k.limited == {"m.py"}


@pytest.mark.parametrize("order", [Linker, Backwards])
def test_long_chains_do_not_end_early(monkeypatch, order):
    """Deeper than the interpreter could recurse, in one file and through many; read from either end."""
    n = 6000
    one = "class A:\n    def go(self): return 1\ndef f0(): return A()\n" + "".join(f"def f{i}(): return f{i - 1}()\n" for i in range(1, n)) + f"def end(): f{n - 1}().go()\n"
    files = {"one.py": one, "p0.py": "def h(): return A2()\nclass A2:\n    def go(self): return 1\n"}
    files |= {f"p{i}.py": f"import p{i - 1}\ndef h(): return p{i - 1}.h()\n" for i in range(1, 1200)}
    files["zz.py"] = "import p1199\ndef end2(): p1199.h().go()\n"
    k, edges, _, _ = counted(files, monkeypatch, order)
    c = calls(edges)
    assert c["end", "A.go"].provenance.value == c["end2", "A2.go"].provenance.value == "resolver"
    assert not k.limited


def test_a_long_circle_ends(monkeypatch):
    n = 5000
    k, edges, steps, _ = counted({"m.py": "class A:\n    def go(self): return 1\n" + "".join(
        f"def f{i}(x):\n    if x: return A()\n    return f{(i + 1) % n}(x)\n" for i in range(n)) + "def end(): f0(1).go()\n"}, monkeypatch)  # fmt: skip
    assert steps < 600_000
    assert ("f7", "f8") in calls(edges)


def test_merge_does_not_depend_on_the_order():
    rng = random.Random(5)
    pool = [("inst", f"m::C{i}") for i in range(70)] + [("inst", f"m::C{i}", "+") for i in range(8)] + [("ext", f"x{i}") for i in range(18)]
    for _ in range(300):
        vals = rng.sample(pool, rng.randint(1, len(pool)))
        seen = set()
        for _ in range(4):
            rng.shuffle(vals)
            out: list = []
            at = 0
            while at < len(vals):  # in pieces of any size, each one merged on its own first
                size = rng.randint(1, 40)
                part: list = []
                merge(part, vals[at : at + size])
                merge(out, part)
                at += size
            seen.add(frozenset(out))
        assert len(seen) == 1
    assert not L.one([MANY]) and not L.one([MANY_EXT]) and L.one([("ext", "numpy")])


@pytest.mark.parametrize("seed", range(12))
def test_reused_cells_equal_a_full_link_at_the_limits(seed, monkeypatch):
    """Tiny limits, so that nearly every step runs into one."""
    rng = random.Random(1000 + seed)
    monkeypatch.setattr(L, "MAX_VALUES", rng.choice([1, 2, 3]))
    monkeypatch.setattr(L, "MAX_EXT", rng.choice([1, 2]))
    monkeypatch.setattr(L, "MAX_CUT", rng.choice([0, 3, 10, 40, 150]))
    reg = default_registry()
    parsed, state = {}, LinkState()
    tree = {p: text(rng, p) for p in rng.sample(PATHS, 9)}
    limited = 0
    for step in range(40):
        p = rng.choice(PATHS)
        if p in tree and rng.random() < 0.3:
            del tree[p]
        else:
            tree[p] = text(rng, p) + text(rng, p)
        for q, t in tree.items():
            if (q, t) not in parsed:
                a, v = reg.find(q)
                parsed[q, t] = a.analyze(t.encode(), v)
        order = sorted(tree)
        facts, keys = {q: parsed[q, tree[q]] for q in order}, {q: tree[q] for q in order}
        warm, cold, back = (c(facts, dict.fromkeys(order, "x"), {}, keys, s) for c, s in ((Linker, state), (Linker, LinkState()), (Backwards, LinkState())))
        a, b, c = warm.run(), cold.run(), back.run()
        assert a == b, (seed, step)
        assert by_id(b[1]) == by_id(c[1]), (seed, step)
        assert warm.limited == cold.limited == back.limited, (seed, step)
        limited += len(cold.limited)
    assert limited > 10, "the test must reach the limits"
