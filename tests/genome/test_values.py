"""Where values come from: arguments, containers, decorators, branches, attributes set by subclasses."""


def calls(s, src):
    return {e.dst.split("::")[1]: e.provenance.value for e in s.edges if e.kind.value == "calls" and e.src.endswith("::" + src)}


def why(s, i):
    return {c["name"]: c["why"] for c in s.nodes[i].attrs.get("unresolved_calls", [])}


def test_arguments_type_untyped_parameters(repo):
    s = repo.commit({"m.py": """
        class A:
            def go(self): ...
        class B(A):
            def go(self): ...
        def inner(q): q.go()
        def outer(q, *, cb=None): inner(q); cb()
        def f(): ...
        class Box:
            def __init__(self, v): self.v = v
            def use(self): self.v.go()
        def main(): outer(B(), cb=f); Box(A())
    """})  # fmt: skip
    assert calls(s, "inner") == {"B.go": "heuristic", "A.go": "heuristic"} or calls(s, "inner")["B.go"] == "heuristic"
    assert calls(s, "outer") == {"inner": "resolver", "f": "heuristic"}
    assert calls(s, "Box.use")["A.go"] == "heuristic"
    assert "callers that were found" in why(s, "m.py::inner")["go"], "other callers may exist, so the call stays listed"


def test_values_in_containers_and_expressions(repo):
    s = repo.commit({"m.py": """
        class A:
            def go(self): ...
        def f(): ...
        def g(): ...
        T = {"f": f}
        T2 = {**T, "g": g}
        def by_key(k): T[k]()
        def by_get(k): T2.get(k)()
        def loop():
            for fn, x in [(f, 1), (g, 2)]: fn()
        def either(c, x=None): (x or A()).go()
        def ternary(c): h = f if c else g; h()
        def comp(): [a.go() for a in [A() for _ in range(3)]]
        def unpack(): a, b = A(), f; a.go(); b()
        def popped():
            xs = [A()]
            xs.pop().go()
        def unknown(xs): 
            ys = []
            ys.append(xs); ys.pop().only()
        class Z:
            def only(self): ...
    """})  # fmt: skip
    assert calls(s, "by_key") == {"f": "heuristic"} and calls(s, "by_get") == {"f": "heuristic", "g": "heuristic"}
    assert calls(s, "loop") == {"f": "heuristic", "g": "heuristic"} == calls(s, "ternary")
    assert calls(s, "either")["A.go"] == calls(s, "comp")["A.go"] == calls(s, "popped")["A.go"] == "heuristic"
    assert calls(s, "unpack") == {"A": "resolver", "A.go": "resolver", "f": "resolver"}
    assert calls(s, "unknown") == {"Z.only": "heuristic"}, "a list holds anything, so its elements are matched by name"


def test_one_name_defined_in_several_branches(repo):
    s = repo.commit({
        "d.py": """
            import os
            class deco:
                def __init__(self, f): self.f = f
                def __call__(self): return self.f()
            if os.environ.get("DOCS"):
                def deco(f): return f
            try:
                import fast
                def same(): return fast.x()
            except ImportError:
                def same(): return 1
            def twice(): return 1
            def twice(): return 2
        """,
        "u.py": """
            from d import deco, same, twice
            def use(): deco(len); same(); twice()
            def local(c):
                if c:
                    def h(): ...
                else:
                    h = same
                h()
        """,
    })  # fmt: skip
    n = s.nodes["d.py::deco"]
    assert n.kind.value == "class" and [a["kind"] for a in n.attrs["alternatives"]] == ["class", "function"]
    assert "alternatives" not in s.nodes["d.py::twice"].attrs
    assert calls(s, "use") == {"deco": "heuristic", "deco.__init__": "heuristic", "same": "heuristic", "twice": "resolver"}
    assert calls(s, "local") == {"local.h": "heuristic", "same": "heuristic"}


def test_decorators_descriptors_properties_and_syntax(repo):
    s = repo.commit({"m.py": """
        import collections.abc
        from functools import cached_property
        def deco(fn):
            def wrapper(*a): return fn(*a)
            return wrapper
        @deco
        def f(): ...
        class View(collections.abc.Mapping):
            def __getitem__(self, k): ...
            def __iter__(self): ...
            def __len__(self): ...
            def __call__(self): ...
        class D:
            def __set__(self, o, v): ...
            def __get__(self, o, t): ...
        class A:
            d = D()
            @cached_property
            def view(self): return View()
            def copy(self): return self.__class__()
            def __init__(self): self.d = 1
            @property
            def p(self): ...
            @p.setter
            def p(self, v): ...
            def store(self): self.p = 1
        def use(a: A): f(); a.view(); list(a.view); a.view.items(); 
        def read(a: A): return a.d
        def cond(v: View):
            if v: ...
            with v: ...
        def copies(a: A): type(a)()
    """})  # fmt: skip
    u = calls(s, "use")
    assert u["deco.wrapper"] == "heuristic" and u["f"] == u["A.view"] == u["View.__call__"] == "resolver"
    assert {"View.__iter__", "View.__len__", "View.__getitem__"} <= set(u)
    assert calls(s, "read") == {"D.__get__": "heuristic"} and "D.__set__" in calls(s, "A.__init__")
    assert calls(s, "A.store") == {"A.p": "heuristic"}
    assert calls(s, "cond") == {"View.__len__": "heuristic"}
    assert "A.__init__" in calls(s, "copies") and "A.__init__" in calls(s, "A.copy")


def test_attributes_that_subclasses_set(repo):
    s = repo.commit({"tests/test_m.py": """
        import pytest
        class G:
            def add(self): ...
        class H(G):
            def add(self): ...
        class Base:
            def test_add(self): self.make().add(); self.g.add()
        class TestG(Base):
            def setup_method(self): self.make = G; self.g = self.make()
        class TestH(Base):
            @classmethod
            def setup_class(cls): cls.make, cls.g = H, H()
        @pytest.mark.parametrize("c, n", [(G, 1), pytest.param(H, 2, id="h")])
        def test_p(c, n): c().add()
        def boom(): raise ValueError
        class E(Exception):
            def code(self): ...
        def test_raises():
            with pytest.raises(E) as e: boom()
            e.value.code()
    """})  # fmt: skip
    got = {k: v for k, v in calls(s, "Base.test_add").items() if "setup" not in k}
    assert got == {"G.add": "heuristic", "H.add": "heuristic", "G": "heuristic", "H": "heuristic"}
    assert {"G.add", "H.add"} <= set(calls(s, "test_p"))
    assert calls(s, "test_raises")["E.code"] == "resolver"


def test_generated_constructors_fill_fields(repo):
    s = repo.commit({"m.py": """
        from dataclasses import dataclass
        from typing import Callable
        @dataclass
        class Spec:
            name: str
            run: Callable[[int], int]
            def go(self): return self.run(1)
        def f(x): ...
        S = Spec("a", f)
        def by_type(cb: Callable): cb()
        def main(): by_type(cb=f)
    """})  # fmt: skip
    assert calls(s, "Spec.go") == {"f": "heuristic"} == calls(s, "by_type")
