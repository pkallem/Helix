"""RESOLVER means the target is certain. Every program here was also run, and ``runs`` is what Python calls."""

import subprocess
import sys
import textwrap

import pytest
from genome_kit import prov

GO = "class A:\n    def go(self): return 'A.go'\nclass B:\n    def go(self): return 'B.go'\n"

CASES = {
    "mro": ("""
        class O:
            def m(self): return 'O.m'
        class A(O): pass
        class B(O):
            def m(self): return 'B.m'
        class D(A, B): pass
        def run(): return D().m()
    """, "B.m", {"B.m": "resolver", "O.m": None}),
    "parameter assigned again": (GO + "def run(a: A = None):\n    a = B()\n    return a.go()\n", "B.go", {"A.go": "heuristic", "B.go": "heuristic"}),
    "global": (GO + "impl = A()\ndef use():\n    global impl\n    impl = B()\nuse()\ndef run(): return impl.go()\n", "B.go",
               {"A.go": "heuristic", "B.go": "heuristic"}),
    "function replaced": ("def f(): return 'f'\ndef g(): return 'g'\nf = g\ndef run(): return f()\n", "g", {"f": "heuristic", "g": "heuristic"}),
    "function wrapped": ("def deco(x): return x\ndef f(): return 'f'\nf = deco(f)\ndef run(): return f()\n", "f", {"f": "resolver"}),
    "override through a parameter": (GO + "class S(B):\n    def go(self): return 'S.go'\ndef use(b: B): return b.go()\ndef run(): return use(S())\n", "S.go", {}),
    "exact type": (GO + "class S(B):\n    def go(self): return 'S.go'\ndef run(): return B().go()\n", "B.go", {"B.go": "resolver", "S.go": None}),
    "super in a diamond": ("""
        class O:
            def m(self): return 'O.m'
        class A(O):
            def m(self): return super().m()
        class B(O):
            def m(self): return 'B.m'
        class D(A, B): pass
        def run(): return D().m()
    """, "B.m", {"A.m": "resolver"}),
    "instance attribute hides a method": ("def other(): return 'other'\nclass H:\n    def __init__(self): self.go = other\n    def go(self): return 'H.go'\n"
                                          "def run(): return H().go()\n", "other", {"H.go": "heuristic", "other": "heuristic"}),
    "attribute set from outside": (GO + "class H:\n    def __init__(self): self.a = A()\nh = H()\nh.a = B()\ndef run(): return h.a.go()\n", "B.go", {"A.go": "heuristic"}),
    "class attribute then self": (GO + "class H:\n    a = None\n    def __init__(self): self.a = B()\nh = H()\ndef run(): return h.a.go()\n", "B.go", {"B.go": "resolver"}),
}  # fmt: skip


@pytest.mark.parametrize("name", CASES)
def test_certain_only_when_right(repo, name):
    src, runs, want = CASES[name]
    src = textwrap.dedent(src)
    out = subprocess.run([sys.executable, "-I", "-c", src + "\nprint(run())"], capture_output=True, text=True, check=True).stdout.strip()
    assert out == runs
    s = repo.commit({"m.py": src})
    for target, how in want.items():
        got = {e.provenance.value for e in s.edges if (e.src, e.dst, e.kind.value) == ("m.py::run", f"m.py::{target}", "calls")}
        assert got == ({how} if how else set()), target
    sure = {e.dst for e in s.edges if e.src == "m.py::run" and e.kind.value == "calls" and e.provenance.value == "resolver"}
    methods = {i for i in sure if s.nodes[i].kind.value == "method" and s.nodes[i].name in ("go", "m")}
    assert methods <= {f"m.py::{runs}", "m.py::A.m"}


def test_overrides_are_listed_with_the_method(repo):
    s = repo.commit({"m.py": GO + "class S(B):\n    def go(self): return 1\nclass R(B): pass\ndef use(b: B): return b.go()\ndef r(x: R): return x.go()\n"})
    assert prov(s, "m.py::use", "m.py::B.go", "calls") == "heuristic"
    [e] = [e for e in s.edges if (e.src, e.dst, e.kind.value) == ("m.py::use", "m.py::S.go", "calls")]
    assert e.provenance.value == "heuristic" and e.attrs["why"] == "possible override"
    assert prov(s, "m.py::r", "m.py::B.go", "calls") == "resolver"  # nothing below R overrides it


def test_star_import_after_a_definition_and_patched_module(repo):
    s = repo.commit({
        "b.py": "def f(): return 2\ndef g(): return 2\n", "m.py": "def f(): return 1\nfrom b import *\ndef run(): return f()\n",
        "n.py": "import b\nb.g = len\n", "o.py": "from b import g\ndef run(): return g()\n",
        "early.py": "from b import *\ndef f(): return 1\ndef run(): return f()\n",
    })  # fmt: skip
    assert prov(s, "m.py::run", "m.py::f", "calls") == prov(s, "m.py::run", "b.py::f", "calls") == "heuristic"
    assert prov(s, "o.py::run", "b.py::g", "calls") == "heuristic"
    assert prov(s, "early.py::run", "early.py::f", "calls") == "resolver"


def test_a_protocol_method_is_never_the_certain_target(repo):
    s = repo.commit({"m.py": "from typing import Protocol\nclass P(Protocol):\n    def go(self): ...\ndef use(p: P): return p.go()\n"})
    assert prov(s, "m.py::use", "m.py::P.go", "calls") == "heuristic"


def test_unresolved_calls_are_recorded(repo):
    s = repo.commit({
        "repo.py": "class Repo:\n    def save(self, x): return x\n",
        "s.py": "import repo\ndef place(r, o, cb):\n    cb(o)\n    r.append(o)\n    getattr(repo, o)()\n    return r.save(o)\n",
    })  # fmt: skip
    calls = {c["call"]: c for c in s.nodes["s.py::place"].attrs["unresolved_calls"]}
    assert set(calls) == {"cb", "getattr()", "r.save"}  # nothing in the repository is called append
    assert (calls["r.save"]["line"], calls["r.save"]["name"]) == (6, "save") and "too common" in calls["r.save"]["why"]
    assert "unresolved_calls" not in s.nodes["repo.py::Repo.save"].attrs


SUITES = {
    "override": ({"m.py": "class B:\n    def run(self): return self.step()\n    def step(self): return 1\nclass S(B):\n    def step(self): return 2\n",
                  "test_m.py": "from m import S\ndef test_a(): assert S().run() == 2\n"}, "m.py::S.step", "test_m.py::test_a"),
    "operator": ({"m.py": "class M:\n    def __add__(self, o): return 1\n", "test_m.py": "from m import M\ndef test_a(): assert M() + M() == 1\n"},
                 "m.py::M.__add__", "test_m.py::test_a"),
    "inherited setUp": ({"m.py": "def boot(): return 2\n", "base.py": "import unittest\nfrom m import boot\nclass Base(unittest.TestCase):\n    def setUp(self): boot()\n",
                         "test_m.py": "from base import Base\nclass TestA(Base):\n    def test_a(self): pass\n"}, "m.py::boot", "test_m.py::TestA::test_a"),
    "autouse": ({"m.py": "def boot(): return 2\n", "conftest.py": "import pytest\nfrom m import boot\n@pytest.fixture(autouse=True)\ndef go(): boot()\n",
                 "sub/test_m.py": "def test_a(): pass\n"}, "m.py::boot", "sub/test_m.py::test_a"),
    "usefixtures": ({"m.py": "def boot(): return 2\n", "conftest.py": "import pytest\nfrom m import boot\n@pytest.fixture\ndef go(): boot()\n",
                     "test_m.py": "import pytest\n@pytest.mark.usefixtures('go')\ndef test_a(): pass\n"}, "m.py::boot", "test_m.py::test_a"),
    "inherited test": ({"m.py": "def boot(): return 2\n", "test_m.py": "from m import boot\nclass Mixin:\n    def test_a(self): boot()\nclass TestX(Mixin): pass\n"},
                       "m.py::boot", "test_m.py::TestX::test_a"),
}  # fmt: skip


@pytest.mark.parametrize("name", SUITES)
def test_selection_follows_what_really_runs(repo, name):
    files, sid, test = SUITES[name]
    s = repo.commit(files)
    p = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", test], cwd=repo.root, capture_output=True, text=True)
    assert p.returncode == 0, p.stdout  # the id is one that pytest accepts
    assert test in repo.engine.tests_for(s, [sid])


def test_selection_says_when_it_is_not_complete(repo):
    s = repo.commit({
        "m.py": "def a(): return 1\ndef b(): return 2\nclass R:\n    def save(self): return 3\nHOOKS = [b]\ndef use(r): return r.save()\n",
        "test_m.py": "from m import a, b, R\ndef test_a(): a()\ndef test_b(): b()\ndef test_r(): R().save()\n",
    })  # fmt: skip
    sure = repo.engine.select_tests(s, ["m.py::a"])
    assert (sure.tests, sure.complete, sure.reasons) == (["test_m.py::test_a"], True, [])
    for sid, why in (("m.py::b", "as a value"), ("m.py::R.save", "value of unknown type"), ("m.py::gone", "not in this snapshot")):
        c = repo.engine.select_tests(s, [sid])
        assert not c.complete and any(why in r for r in c.reasons), (sid, c.reasons)
        assert c.tests == repo.engine.tests_for(s, [sid])
