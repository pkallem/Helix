import inspect

import pytest
from hypothesis import given
from hypothesis import strategies as st

from helix.conflict.compat import (
    CallSite,
    bind,
    compare_fields,
    compare_signatures,
    constructor,
    render,
    same_value,
    uses,
)
from helix.core.models import Node, NodeKind, Param, Signature


def sig(text: str) -> Signature:
    """Build ours from Python's own idea of the same signature."""
    ns: dict = {}
    exec(f"def f({text}): pass", ns)  # noqa: S102 - literals from this file
    kinds = {inspect.Parameter.VAR_POSITIONAL: "vararg", inspect.Parameter.VAR_KEYWORD: "kwarg",
             inspect.Parameter.KEYWORD_ONLY: "keyword"}
    return Signature(params=[
        Param(name=p.name, kind=kinds.get(p.kind, "positional"), default=None if p.default is p.empty else repr(p.default),
              required=p.default is p.empty and p.kind not in (p.VAR_POSITIONAL, p.VAR_KEYWORD))
        for p in inspect.signature(ns["f"]).parameters.values()])


SIGNATURES = ["", "a", "a, b", "a, b=1", "a=1, b=2", "*a", "**k", "a, *r, b", "a, *, b, c=1", "a, *r, b=1, **k", "*, a"]


@given(st.sampled_from(SIGNATURES), st.integers(0, 4), st.lists(st.sampled_from("abcz"), unique=True, max_size=3))
def test_bind_agrees_with_python(text, positional, keywords):
    ns: dict = {}
    exec(f"def f({text}): pass", ns)  # noqa: S102
    try:
        inspect.signature(ns["f"]).bind(*range(positional), **dict.fromkeys(keywords))
        ok = True
    except TypeError:
        ok = False
    problems, _ = bind(sig(text).params, CallSite(positional=positional, keywords=keywords))
    assert (not problems) == ok


@pytest.mark.parametrize("old,new,breaking", [
    ("a", "a, b=1", False),
    ("a", "a, **k", False),
    ("a", "a, *, b=1", False),
    ("a", "a, b", True),
    ("a, b", "a", True),
    ("a, b", "b, a", True),
    ("a, b=1", "a, c=1, b=1", True),
    ("a=1", "a", True),
    ("a, b=1", "a, *, b=1", True),
    ("a, *r", "a", True),
])
def test_breaking_signatures(old, new, breaking):
    assert bool(compare_signatures(sig(old), sig(new))) == breaking


@given(st.sampled_from(SIGNATURES), st.sampled_from(SIGNATURES), st.integers(0, 4),
       st.lists(st.sampled_from("abc"), unique=True, max_size=3))
def test_a_compatible_change_never_breaks_a_call(old, new, positional, keywords):
    if compare_signatures(sig(old), sig(new)):
        return
    call = CallSite(positional=positional, keywords=keywords)
    if not bind(sig(old).params, call)[0]:
        assert not bind(sig(new).params, call)[0]


def test_dynamic_calls_are_not_called_broken():
    assert bind(sig("a, b").params, CallSite(starred=True))[0] == []
    assert bind(sig("a").params, CallSite(double_starred=True, keywords=["z"]))[0]  # z can never fit


def test_uses_in_python():
    src = "def g(x):\n    a = f(x, k=1)\n    b = x.f(*x)\n    return a.name + x['key'] + await_(b)\n"
    u = uses(src, "python", "f", first_line=10)
    assert [(c.positional, c.keywords, c.starred, c.line) for c in u.calls] == [(1, ["k"], False, 11), (0, [], True, 12)]
    assert "name" in u.attributes and "key" in u.strings
    assert [c.line for c in uses(src, "python", "f", 10, at_line=12).calls] == [12]
    assert uses("def g(:", "python", "f").parsed is False


def test_import_alias_is_found_by_line():
    u = uses("def g():\n    return renamed(1, 2)\n", "python", "original", 5, at_line=6)
    assert [c.positional for c in u.calls] == [2]


def test_uses_in_typescript():
    src = "function g(o: O) { const r = f(1, ...xs); return o.svc.f(2, 3) + r.total + o['key']; }"
    u = uses(src, "typescript", "f")
    assert sorted((c.positional, c.starred) for c in u.calls) == [(1, True), (2, False)]
    assert "total" in u.attributes and "key" in u.strings


def cls(**kw):
    return Node(id="m.py::C", kind=NodeKind.CLASS, name="C", language="python", **kw)


def test_dataclass_constructor():
    n = constructor(cls(), None, "@dataclass(frozen=True)\nclass C:\n    a: int\n    b: str = 'x'\n    n: ClassVar[int] = 0\n")
    assert render(n) == "C(a: int, b: str = 'x')"
    assert constructor(cls(), None, "@dataclass\nclass C(Base):\n    a: int\n") is None  # Base may add fields
    assert constructor(cls(), None, "class C:\n    a: int\n") is None


def test_fields_and_values():
    assert compare_fields({"a": "int"}, {"a": "int", "b": "str"}) == []
    assert len(compare_fields({"a": "int", "b": "str"}, {"a": "str"})) == 2
    assert same_value('"a"', "'a'") and same_value("3", " 3") and same_value("USD", "'USD'")
    assert not same_value("1", "True") and not same_value("1", None)
