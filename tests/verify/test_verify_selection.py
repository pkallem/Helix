"""Which tests run, on what basis, and what a passing selection is allowed to claim."""

import textwrap

import pytest

from helix.core.store import Store
from helix.genome.engine import GenomeEngine
from helix.verify import Limits, VerifyConfig
from helix.verify.coverage import fingerprint

# test_hidden reaches Loud.sound only through a base class and an operator, which static linking misses.
LIB = {
    "lib/__init__.py": "",
    "lib/shape.py": """
        LIMIT = 3

        class Base:
            def run(self):
                return self.sound() + "!"

            def sound(self):
                return "base"

            def __add__(self, other):
                return combine(self, other)

        class Loud(Base):
            def sound(self):
                return "loud"

        def combine(a, b):
            return a.run() + b.run()

        def alone():
            return 1
        """,
    "lib/far.py": "def far():\n    return 5\n",
    "tests/test_hidden.py": """
        import lib.shape as s

        def test_hidden():
            assert s.Loud() + s.Base() == "loud!base!"

        def test_limit():
            assert s.LIMIT == 3
        """,
    "tests/test_alone.py": "from lib.shape import alone\n\ndef test_alone():\n    assert alone() == 1\n",
    "tests/test_far.py": "from lib.far import far\n\ndef test_far():\n    assert far() == 5\n",
}


def edit(name, old, new):
    text = textwrap.dedent(LIB[name])
    assert old in text
    return {name: text.replace(old, new)}


@pytest.fixture
def lib(repo):
    repo.commit(LIB)
    return repo


def basis(report):
    return next(n for n in report.notes if n.startswith("basis:"))


def ran(report):
    return {o.node_id.split("::")[-1] for r in report.runs if r.label == "combined" for o in r.outcomes}


def test_auto_runs_everything_when_the_suite_is_quick(lib, verifier):
    store = Store()
    v = verifier(engine=GenomeEngine(lib.root, store), store=store)
    pair = lib.tx(edit("lib/far.py", "5", "2 + 3")), lib.tx({"lib/new.py": "N = 1\n"})
    r = v.verify_pair(*pair)
    assert r.verdict == "verified_compatible" and "full suite (measured at" in basis(r) and r.selected_tests == r.total_tests == 4
    assert [x.label for x in r.runs] == ["base", "a", "b", "combined"]  # the trial run is the base run
    assert "it takes about" in basis(v.verify_pair(*pair))  # now from the record


def test_auto_selects_when_the_suite_is_too_slow(lib, verifier):
    lib.commit({"tests/test_slow.py": "import time\n\ndef test_slow():\n    time.sleep(60)\n"})
    store = Store()
    v = verifier(engine=GenomeEngine(lib.root, store), store=store, full_suite_seconds=4)
    pair = lib.tx(edit("lib/far.py", "5", "2 + 3")), lib.tx(edit("lib/shape.py", "return 1", "return 2 - 1"))
    r = v.verify_pair(*pair)
    # The trial was cut off in test_slow, so that test alone has no record. It must not be passed over in silence.
    assert "takes more than 4 s" in basis(r) and "1 of 5 test functions have no recorded coverage" in basis(r)
    assert ran(r) == {"test_far", "test_alone"} and r.verdict == "unverified"
    assert any("not calling it compatible" in n for n in r.notes)


def test_static_only_selection_cannot_say_compatible_but_can_find_a_regression(lib, verifier):
    def fresh():
        return verifier(engine=GenomeEngine(lib.root, Store()), policy="selective")

    a, b = lib.tx(edit("lib/far.py", "5", "2 + 3")), lib.tx(edit("lib/shape.py", "return 1", "return 2 - 1"))
    r = fresh().verify_pair(a, b)
    assert r.verdict == "unverified" and "static selection only, incomplete" in basis(r) and r.runs[0].ok
    a = lib.tx(edit("lib/far.py", "5", "6") | {"tests/test_far.py": LIB["tests/test_far.py"].replace("5", "6")})
    b = lib.tx({"tests/test_new.py": "from lib.far import far\n\ndef test_new():\n    assert far() == 5\n"})
    r = fresh().verify_pair(a, b)
    assert r.verdict == "verified_regression" and r.regressions == ["tests/test_new.py::test_new"]


def test_coverage_finds_what_static_links_miss_and_supports_a_verdict(lib, verifier):
    v = verifier(policy="selective")  # no genome engine at all: coverage alone
    assert v.record_coverage()["tests"] == 4
    quiet = lib.tx({"lib/other.py": "O = 1\n"})
    r = v.verify_pair(lib.tx(edit("lib/shape.py", '"loud"', '"lo" + "ud"')), quiet)
    assert ran(r) == {"test_hidden"} and r.verdict == "verified_compatible" and "coverage-based" in basis(r)
    assert (r.selected_tests, r.total_tests) == (1, 4)
    # A constant is not a function body: everything that imports the file may depend on it.
    r = v.verify_pair(lib.tx(edit("lib/shape.py", "LIMIT = 3", "LIMIT = 2 + 1")), quiet)
    assert ran(r) == {"test_hidden", "test_limit", "test_alone"}


def test_records_are_compared_by_content_and_failures_are_never_skipped(lib, verifier):
    v = verifier(policy="selective")
    v.record_coverage()
    a, b = lib.tx(edit("lib/far.py", "5", "6") | {"tests/test_far.py": None}), lib.tx({"lib/other.py": "O = 1\n"})
    c = lib.tx({"tests/test_two.py": "import lib.far\n\ndef test_two():\n    assert lib.far.far() == 5\n"})
    assert v.verify_pair(b, c).verdict == "verified_compatible"
    for _ in range(2):  # the second time the very same tree is on record, as failing
        assert v.verify_pair(a, c).regressions == ["tests/test_two.py::test_two"]
    # The trunk moves without anybody recording it: the old records no longer match and the tests run.
    lib.commit(edit("lib/shape.py", "return 1", "return 3 - 2"))
    r = v.verify_pair(lib.tx({"x/__init__.py": ""}), lib.tx({"lib/other.py": "O = 1\n"}))
    assert "test_alone" in ran(r)


def selected(v, repo, files):
    """Test names that recorded coverage picks for an edit, without running them."""
    commit = v.trees.snapshot(repo.tx(files).worktree)
    coverage = next(iter(v._maps.values()))
    tests = [k for k in v.names]
    chosen, unknown = coverage.select(commit, tests)
    assert not unknown
    return {t.split("::")[-1] for t in chosen}


def test_shared_work_is_attributed_to_everyone_who_relies_on_it(lib, verifier):
    lib.commit({
        "lib/setup.py": "def at_import():\n    return 1\n\ndef once():\n    return 2\n\ndef each():\n    return 3\n\ndef down():\n    pass\n\ndef lazy():\n    return 4\n",
        "lib/late.py": "from lib.setup import lazy\nL = lazy()\n",
        "lib/maybe.py": "try:\n    from lib import fast\nexcept ImportError:\n    fast = None\n",
        "tests/test_shared.py": """
            import subprocess, sys
            import pytest
            from lib import maybe, setup
            X = setup.at_import()

            @pytest.fixture(scope="module")
            def res():
                yield setup.once()
                setup.down()

            def test_one(res): assert setup.each() == 3
            def test_two(res): assert X
            def test_three():
                import lib.late
            def test_four():
                subprocess.run([sys.executable, "-c", "pass"])
            @pytest.mark.skipif(maybe.fast is None, reason="x")
            def test_five(): pass
            """,
    })  # fmt: skip
    v = verifier(policy="selective")
    v.record_coverage()
    text = (lib.root / "lib/setup.py").read_text()
    v.names = [f"tests/test_shared.py::test_{n}" for n in ("one", "two", "three", "four", "five")] + ["tests/test_far.py::test_far"]
    always = {"test_four", "test_five"}  # another process, skipped
    both = {"test_one", "test_two", "test_three"} | always
    assert selected(v, lib, {"readme.md": "x\n"}) == always
    assert selected(v, lib, {"lib/setup.py": text.replace("return 3", "return 9")}) == {"test_one"} | always
    assert selected(v, lib, {"lib/setup.py": text.replace("return 2", "return 9")}) == both  # module fixture
    assert selected(v, lib, {"lib/setup.py": text.replace("    pass", "    return 9")}) == both  # its teardown
    assert selected(v, lib, {"lib/setup.py": text.replace("return 1", "return 9")}) == both | {"test_far"}  # on import
    assert selected(v, lib, {"lib/setup.py": text.replace("return 4", "return 9")}) == both | {"test_far"}  # on a late import
    assert selected(v, lib, {"lib/fast.py": ""}) == both  # an import that used to fail now works
    assert selected(v, lib, {"tests/conftest.py": ""}) == both | {"test_far"}


def test_fingerprint_sees_every_change_but_formatting():
    def differs(a, b):
        x, y = fingerprint(textwrap.dedent(a).encode()), fingerprint(textwrap.dedent(b).encode())
        return (x["residue"] != y["residue"], x["funcs"] != y["funcs"])

    assert differs("def f(x):\n  return x[1:]", "# c\ndef f(x):\n\n    return (x[1:])") == (False, False)
    assert differs("def f(x):\n  return x[1:]", "def f(x):\n  return x[:1]") == (False, True)
    assert differs("def f(x):\n  return x", "def f(x=1):\n  return x") == (True, False)
    assert differs("@a(1)\ndef f(): pass", "@a(2)\ndef f(): pass") == (True, False)
    assert differs("from a import f", "from b import f") == (True, False)
    assert differs("class A:\n  @property\n  def p(self): return 1\n  @p.setter\n  def p(self, v): pass",
                   "class A:\n  @property\n  def p(self): return 2\n  @p.setter\n  def p(self, v): pass") == (False, True)  # fmt: skip
    assert differs("def f(): pass", "def f(: pass")[0]


def test_policy_settings():
    assert VerifyConfig().policy == "auto" and VerifyConfig(always_full=True).policy == "full"
    with pytest.raises(ValueError):
        VerifyConfig(policy="fast")


def test_full_policy_ignores_records(lib, verifier):
    v = verifier(policy="full", limits=Limits(timeout=30))
    v.record_coverage()
    r = v.verify_against(lib.tx(edit("lib/far.py", "5", "2 + 3")))
    assert "policy is 'full'" in basis(r) and r.selected_tests == 4 and r.verdict == "verified_compatible"
