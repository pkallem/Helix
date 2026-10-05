"""Spellings that mean the same, and Python features that decide what a call runs."""

import ast

import pytest

from helix.core.store import Store
from helix.genome.engine import GenomeEngine

SAME = """
import os
A = 1e6
B = 0xFF + 1_000
C = b"\\x41" b'b'
D = 'a' f'{A}b' "c{}"
def f(a, b):
    if a:
        x = 1e-9
    else:
        if b:
            x = f"it's {a!r:>{b}}\\n" 'more'
        elif a is b:
            x = rf'\\d{a}' 'y'
        else:
            x = 007 if False else 0
    return x
""".replace("007", "0o7")


def both(repo, one, two):
    e = GenomeEngine(repo.root, Store())
    snaps = []
    for text in (one, two):
        (repo.root / "m.py").write_text(text)
        snaps.append(e.snapshot_worktree())
    return e.diff(*snaps).changes


def test_reprinted_code_has_not_changed(repo):
    repo.commit({"m.py": SAME})
    assert both(repo, SAME, ast.unparse(ast.parse(SAME)) + "\n") == []


@pytest.mark.parametrize("old,new", [
    ("1e6", "1e7"), ("0xFF", "0xFE"), (r"\x41", r"\x42"), ("f'{A}b'", "f'{B}b'"), ("f'{A}b'", "f'{A} b'"), ("'c{}'", "'c{}{}'"), ("1e-9", "1e-8"),
    ("!r", "!s"), (">{b}", "<{b}"), ("'more'", "'less'"), (r"rf'\d", r"rf'\s"), ("elif a is b", "elif b is a"), ("0o7", "0o6"), ("if b:", "if not b:"),
    ('b"\\x41" b', '"A" '), ("1e6", "1000000"),
])  # fmt: skip
def test_a_real_change_is_still_seen(repo, old, new):
    src = SAME.replace('"c{}"', "'c{}'")
    assert old in src
    repo.commit({"m.py": src})
    assert both(repo, src, src.replace(old, new, 1))


def test_an_else_that_holds_more_than_an_if_is_not_an_elif(repo):
    a = "def f(a, b):\n    if a:\n        return 1\n    else:\n        if b:\n            return 2\n"
    repo.commit({"m.py": a})
    assert both(repo, a, a + "        b()\n")
    assert both(repo, a, a.replace("else:\n        if b:\n            return 2", "if b:\n        return 2"))


def edges(repo, files):
    repo.commit(files)
    return {(e.src, e.dst): e for e in GenomeEngine(repo.root, Store()).snapshot().edges if e.kind.value == "calls"}


def test_operators_give_what_their_method_returns(repo):
    got = edges(repo, {"m.py": "class N:\n    def __add__(self, o): return N()\n    def __neg__(self): return N()\n    def __abs__(self): return N()\n"
                       "    def go(self): ...\ndef f():\n    a = N()\n    (a + 1).go()\ndef g(): (-N()).go()\ndef h(): abs(N()).go()\n"
                       "def i():\n    a = N()\n    a += 1\n    a.go()\n"})  # fmt: skip
    assert all((f"m.py::{x}", "m.py::N.go") in got for x in "fghi")


def test_a_class_made_from_another_has_its_methods(repo):
    got = edges(repo, {"m.py": "import types\nclass _N:\n    def __new__(cls): return object.__new__(cls)\n    def go(self): ...\n"
                       "class Ctx:\n    def __init__(ctx):\n        ctx.N = type('N', (_N,), {})\n        ctx.M = types.new_class('M', (_N,))\n"
                       "c = Ctx()\nN = c.N\ndef f(): N().go()\ndef g(): Ctx().M().go()\n"})  # fmt: skip
    assert ("m.py::f", "m.py::_N.go") in got and ("m.py::g", "m.py::_N.go") in got
    assert got["m.py::f", "m.py::_N.__new__"].provenance.value == "resolver"
    assert got["m.py::f", "m.py::_N"].provenance.value == "heuristic", "the class that is called is another one"


def test_what_only_type_checkers_see_does_not_hide_a_method(repo):
    got = edges(repo, {"m.py": "from typing import TYPE_CHECKING\nclass A:\n    def go(self): ...\nclass B(A):\n    if TYPE_CHECKING:\n"
                       "        def go(self) -> int: ...\ndef f(): B().go()\n"})  # fmt: skip
    assert ("m.py::f", "m.py::A.go") in got and ("m.py::f", "m.py::B.go") not in got


def test_metaclass_and_getattr(repo):
    got = edges(repo, {"m.py": "class M(type):\n    def __call__(cls, *a): return super().__call__(*a)\nclass U:\n    def go(self): ...\n"
                       "class R(metaclass=M):\n    def own(self): ...\n    def __getattr__(self, name): return U()\nclass S(R): ...\n"
                       "def f():\n    s = S()\n    s.metre.go()\ndef g(): R().own()\n"})  # fmt: skip
    assert ("m.py::f", "m.py::M.__call__") in got and ("m.py::f", "m.py::R.__getattr__") in got and ("m.py::f", "m.py::U.go") in got
    assert ("m.py::g", "m.py::R.__getattr__") not in got
    assert not got["m.py::f", "m.py::U.go"].provenance.verified


def test_bases_aliases_and_type_variables(repo):
    e = repo.engine
    repo.commit({
        "facets.py": "class Plain:\n    def go(self): return 1\nclass Inner:\n    Quantity = Plain\n",
        "m.py": """
from typing import TypeVar
from facets import Inner
T = TypeVar("T")
class Q(Inner.Quantity):
    def __mul__(self, o): return self
    __rmul__ = __mul__
    def __hash__(self): return 1
    def __eq__(self, o): return True
class R: pass
def same(x: int) -> T:
    return R2()
class R2:
    def act(self): return 1
def through_base(q: Q): q.go()
def reflected(q: Q): return 2 * q
def as_key(q: Q): return {q: 1}
def looked_up(q: Q, d: dict): return d[q]
def unknown_result(): same(1).act()
""",
    })
    calls = {(x.src.partition("::")[2], x.dst.partition("::")[2]): x for x in e.snapshot().edges if x.kind.value == "calls"}
    assert ("through_base", "Plain.go") in calls
    assert ("reflected", "Q.__mul__") in calls
    assert ("as_key", "Q.__hash__") in calls
    assert ("looked_up", "Q.__hash__") in calls
    assert calls["unknown_result", "R2.act"].provenance.value == "heuristic", "the annotation alone says nothing"
