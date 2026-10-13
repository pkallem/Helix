"""Interaction coverage: True and False must both be earned; anything doubtful stays None."""

import textwrap

import pytest

from helix.core.models import InteractionCoverage, VerificationReport
from helix.core.store import Store
from helix.verify.interactions import Locator
from helix.verify.static import StaticChecker
from helix.verify.trees import Trees

CORE = """
    import functools

    LIMIT = 10
    RATE = 2
    UNUSED = 1

    class Config:
        size = 4

    class Item:
        def __init__(self, n):
            self.n = n

    def price(x):
        return x + 1

    def helper(x):
        return price(x)

    def numbers():
        yield 1
        yield 2

    async def fetch():
        return 5

    @functools.lru_cache
    def slow():
        return 7

    def broken():
        return 0
    """
USE = """
    import asyncio
    import threading
    from core import LIMIT as TOP, Config, Item, broken, fetch, helper, numbers, price, slow
    import core

    def direct(): return price(1)
    def apart(): return 3
    def through(): return helper(1)
    def through_library(): return list(map(price, [1]))
    def eats_generator(): return sum(numbers())
    def gives_generator(): return numbers()
    def lazy_reader():
        yield 0
        yield price(5)
    async def awaits(): return await fetch()
    async def gathers(): return await asyncio.gather(fetch(), fetch())
    async def elsewhere(): return 1
    def in_thread():
        out = []
        t = threading.Thread(target=lambda: out.append(price(1)))
        t.start(); t.join()
        return out[0]
    def hands_off():
        t = threading.Thread(target=price, args=(1,))
        t.start(); t.join()
        return 1
    def cached(): return slow()
    def only_failing(): return broken()
    def limited(x):
        return x > TOP
    def branch(x):
        if x:
            return core.RATE
        return 0
    def shortcut(x): return x and core.UNUSED
    def sized(): return Config.size
    def vague(c): return c.size
    def builds(): return Item(1).n
    def given(item): return item.n
    """
TESTS = """
    import asyncio
    import pytest
    import use, core

    def test_direct(): assert use.direct() == 2
    def test_apart(): assert use.apart() == 3
    def test_price_elsewhere(): assert core.price(0) == 1
    def test_through(): assert use.through() == 2
    def test_library(): assert use.through_library() == [2]
    def test_eats(): assert use.eats_generator() == 3
    def test_gives(): assert list(use.gives_generator()) == [1, 2]
    def test_lazy():
        it = use.lazy_reader()
        next(it)
        assert core.price(1) == 2  # the reader is suspended here, not running
    def test_awaits(): assert asyncio.run(use.awaits()) == 5
    def test_gathers(): assert asyncio.run(use.gathers()) == [5, 5]
    def test_elsewhere(): assert asyncio.run(use.elsewhere()) == 1
    def test_thread(): assert use.in_thread() == 2
    def test_hands_off(): assert use.hands_off() == 1
    def test_cache_filled(): assert core.slow() == 7
    def test_cached(): assert use.cached() == 7
    def test_failing(): assert use.only_failing() == 1
    @pytest.mark.parametrize("x, y", [(5, False), (11, True)])
    def test_limited(x, y): assert use.limited(x) is y
    def test_branch(): assert use.branch(0) == 0
    def test_shortcut(): assert use.shortcut(0) == 0
    def test_sized(): assert use.sized() == 4
    def test_vague(): assert use.vague(core.Config()) == 4
    def test_builds(): assert use.builds() == 1
    def test_given(): assert use.given(core.Item(2)) == 2
    """

# reader, changed symbol, covered, tests
EXPECTED = [
    ("direct", "price", True, ["test_direct"]),
    ("apart", "price", False, []),  # both run, in different tests
    ("through", "price", True, ["test_through"]),
    ("through_library", "price", True, ["test_library"]),
    ("eats_generator", "numbers", True, ["test_eats"]),
    ("gives_generator", "numbers", None, []),  # consumed after the reader returned
    ("lazy_reader", "price", False, []),
    ("awaits", "fetch", True, ["test_awaits"]),
    ("gathers", "fetch", True, ["test_gathers"]),
    ("elsewhere", "fetch", False, []),
    ("in_thread", "price", True, ["test_thread"]),  # the reader's own lambda is on that thread's stack
    ("hands_off", "price", None, []),
    ("cached", "slow", None, []),
    ("only_failing", "broken", False, []),
    ("limited", "LIMIT", True, ["test_limited[5-False]", "test_limited[11-True]"]),
    ("branch", "RATE", False, []),  # the reader ran, the line that reads the value did not
    ("shortcut", "UNUSED", False, []),  # not even on the same line
    ("sized", "Config.size", True, ["test_sized"]),
    ("vague", "Config.size", None, []),
    ("builds", "Item", True, ["test_builds"]),
    ("given", "Item", None, []),
    ("direct", "gone", None, []),
]


def pair(changed, reader):
    return InteractionCoverage(writer_tx="w", reader_tx="r", changed_symbol=changed, reader_symbol=reader)


@pytest.fixture
def code(repo):
    repo.commit({"core.py": CORE, "use.py": USE, "test_use.py": TESTS})
    return repo


def test_every_kind_of_interaction(code, verifier):
    wanted = [pair(f"core.py::{c}", f"use.py::{r}") for r, c, _, _ in EXPECTED]
    wanted += [pair("config:DEBUG", "use.py::direct"), pair("ui/a.ts::f", "ui/b.ts::g"), pair("core.py::price", "use.py")]
    r = verifier().verify_pair(code.tx({"x.py": ""}), code.tx({"y.py": ""}), interactions=wanted)
    assert r.verdict == "verified_compatible" and all(w.covered is None for w in wanted), "the input is not modified"
    got = [(w.reader_symbol[8:], w.changed_symbol[9:], w.covered, [t.split("::")[1] for t in w.tests]) for w in r.interactions]
    assert got[: len(EXPECTED)] == EXPECTED
    assert [w.covered for w in r.interactions[len(EXPECTED) :]] == [None] * 3
    assert not any(x.label == "trace" for x in r.runs) and any(n.startswith("interaction coverage: 10 of 25") for n in r.notes)


def test_tracing_never_changes_the_verdict_or_counts_a_test_that_notices_it(code, verifier):
    """test_shy fails only under the tracer, test_bold passes only under it."""
    code.commit({"test_use.py": """
        import sys, use, core
        traced = any(sys.monitoring.get_tool(i) == "helix" for i in range(6))
        def test_shy(): assert use.direct() == 2 and not traced
        def test_bold(): assert use.through() == 2 and traced
        """})  # fmt: skip
    wanted = [pair("core.py::price", "use.py::direct"), pair("core.py::price", "use.py::through")]
    a, b = code.tx({"x.py": ""}), code.tx({"y.py": ""})
    plain, watched = verifier(), verifier()
    r, s = plain.verify_pair(a, b), watched.verify_pair(a, b, interactions=wanted)
    assert r.verdict == s.verdict == "verified_compatible"
    outcomes = [[(x.label, o.node_id, o.outcome) for x in rep.runs for o in x.outcomes] for rep in (r, s)]
    assert outcomes[0] == outcomes[1] and ("combined", "test_use.py::test_shy", "passed") in outcomes[1]
    assert [w.covered for w in s.interactions] == [None, None] and any("differently when traced" in n for n in s.notes)


def test_another_process_leaves_the_question_open(code, verifier):
    code.commit({"test_use.py": "import subprocess, sys, use\n\ndef test_p():\n    subprocess.run([sys.executable, '-c', 'pass'])\n    assert use.direct()\n"})
    wanted = [pair("core.py::price", "use.py::direct"), pair("core.py::price", "use.py::through")]
    r = verifier().verify_against(code.tx({"x.py": ""}), interactions=wanted)
    assert [w.covered for w in r.interactions] == [True, None] and any("start other processes" in n for n in r.notes)


def test_only_candidates_are_traced_once_coverage_is_known(code, verifier):
    v = verifier(policy="selective")
    v.record_coverage()
    wanted = [pair("core.py::price", "use.py::direct"), pair("core.py::price", "use.py::apart")]
    r = v.verify_pair(code.tx({"x.py": ""}), code.tx({"y.py": ""}), interactions=wanted)
    note = next(n for n in r.notes if n.startswith("interaction coverage"))
    # test_direct has both symbols on record; the failing and the uncertain tests are always run.
    assert [w.covered for w in r.interactions] == [True, False], r.notes
    assert "traced 2 test functions" in note, note
    assert r.interactions[0].tests == ["test_use.py::test_direct"]


def test_conflict_leaves_interactions_undecided(code, verifier):
    a, b = code.tx({"core.py": "x = 1\n"}), code.tx({"core.py": "x = 2\n"})
    r = verifier().verify_pair(a, b, interactions=[pair("core.py::price", "use.py::direct")])
    assert r.verdict == "textual_conflict" and r.interactions[0].covered is None


def test_names_are_resolved_before_they_count(repo):
    files = {
        "pkg/__init__.py": "from pkg.conf import LIMIT\nfrom . import conf\n",
        "pkg/conf.py": "LIMIT = 1\nTWICE = 1\ndef TWICE(): pass\n",
        "other.py": "LIMIT = 2\n",
        "a.py": textwrap.dedent("""
            from pkg import LIMIT, conf
            import pkg.conf as c
            import other
            def three(): return LIMIT + conf.LIMIT + c.LIMIT
            def mine(LIMIT): return LIMIT
            def also_mine():
                LIMIT = 3
                return LIMIT
            def foreign(): return other.LIMIT
            """),
    }
    trees = Trees(repo.root) if repo.commit(files) else None
    find = Locator(StaticChecker(trees, []), repo.git.head()).locate
    assert len(find("pkg/conf.py::LIMIT", "a.py::three").sites) == 3
    for reader in ("mine", "also_mine", "foreign", "absent"):
        assert find("pkg/conf.py::LIMIT", f"a.py::{reader}") is None
    assert find("pkg/conf.py::TWICE", "a.py::three") is None  # ambiguous definition
    trees.close()


def test_changed_lines_are_attributed_to_the_reader(repo, verifier):
    base = """
        def fee(x):
            if x > 5:
                return 1
            return 2

        def reader(x): return fee(x)
        def other(x): return fee(x)
        """
    repo.commit({"m.py": base, "test_m.py": "import m\n\ndef test_low(): assert m.other(9) and m.reader(1)\n\ndef test_bad():\n    assert m.reader(9) == 0\n"})
    a = repo.tx({"m.py": base.replace("return 1", "return 3").replace("return 2", "return 4")})
    store = Store()
    r = verifier(store=store).verify_pair(a, repo.tx({"y.py": ""}), interactions=[pair("m.py::fee", "m.py::reader"), pair("m.py::fee", "m.py::other")])
    low, high = store.get(VerificationReport, r.id).interactions  # it is kept with the report
    assert low.changed_lines == [4, 5] and low.covered and high.covered
    # test_low runs line 4 through ``other`` first; test_bad runs it through ``reader`` but fails.
    assert (low.lines_run, high.lines_run) == ([5], [4])


def test_only_lines_that_can_run_are_changed_lines(repo, verifier):
    """The def line, its decorators and its signature never raise a LINE event when the function runs."""
    old = """
        import functools
        def deco(f): return f

        def typed(x) -> int:
            return x

        @deco
        def plain(x):
            return x

        def wide(
            x,
            y=1,
        ):
            return x

        def short(x): return x

        def items(x) -> list:
            yield x

        def outer(x) -> int:
            def inner() -> int:
                return x
            return inner()

        def reader(x):
            return typed(x), plain(x), wide(x), short(x), list(items(x)), outer(x)
        """
    new = old
    for a, b in [("typed(x) -> int:", "typed(x) -> float:"), ("@deco\n", "@functools.cache\n"), ("y=1", "y=2"), ("short(x): return x", "short(x): return x + 0"),
                 ("-> list", "-> object"), ("outer(x) -> int", "outer(x) -> float"), ("inner() -> int", "inner() -> float")]:  # fmt: skip
        assert new.count(a) == 1
        new = new.replace(a, b)
    lines = textwrap.dedent(new).splitlines()
    at = {name: next(i for i, line in enumerate(lines, 1) if f"def {name}(" in line) for name in ("short", "inner")}
    repo.commit({"m.py": old, "test_m.py": "import m\n\ndef test_m():\n    assert m.reader(1)\n"})
    names = ["typed", "plain", "wide", "short", "items", "outer"]
    wanted = [pair(f"m.py::{n}", "m.py::reader") for n in names]
    r = verifier().verify_pair(repo.tx({"m.py": new}), repo.tx({"y.py": ""}), interactions=wanted)
    got = {n: (w.changed_lines, w.lines_run) for n, w in zip(names, r.interactions, strict=True)}
    # A one-line function does run its line, and the def of an inner function runs as part of the outer one.
    ran = {"short": [at["short"]], "outer": [at["inner"]]}
    assert got == {n: (ran.get(n, []), ran.get(n, [])) for n in names}
    assert all(w.covered for w in r.interactions)
