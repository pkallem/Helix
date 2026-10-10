"""What running the detector on real merges brought up: code it could not read, false certainty, slow reading."""

import pytest

from helix.conflict import compat, effects
from helix.conflict.detector import ConflictDetector, DetectorConfig
from helix.core.gitio import Git
from helix.core.models import Assumption, AssumptionKind, ConflictStatus, Source

DET, SUS = ConflictStatus.DETECTED, ConflictStatus.SUSPECTED


def names(c):
    return {s.name for s in c.signals}


# ------------------------------------------------------------------ code that is hard to read


@pytest.mark.parametrize("callee", [
    "make(x)", "table[x]", "(lambda: x)", "(a if x else b)", "make(x)()", "(y := make)", "(a or b)", "(await_ + b)", "''.join", "[a][0]"])
def test_any_expression_can_be_called(callee):
    old, new = (f"def f(x):\n    self.v = {callee}({n})\n    return {callee}({n})\n" for n in (1, 2))
    out = effects.behaviour(old, new, frozenset(), {})
    assert out.returns and not out.intact and out.same_kind is (True if "join" in callee else None)
    assert effects.member_kinds(old)["v"] == ({"str"} if "join" in callee else {""})


def test_awaited_callee():
    old, new = (f"async def f(x):\n    return (await make(x))({n})\n" for n in (1, 2))
    assert effects.behaviour(old, new, frozenset(), {}).same_kind is None


@pytest.mark.parametrize("module, name", [
    (effects, "behaviour"), (effects, "class_kind"), (effects, "adapted"), (compat, "uses")])
def test_one_failure_is_noted_and_never_read_as_no_effect(lab, monkeypatch, module, name):
    w = lab({"lib.py": "class K:\n    pass\n\n\ndef size(x):\n    return x\n\n\ndef two(x):\n    return size(x) * 2\n", "app.py": "A = 1\n"})
    a = w.tx("a", {"lib.py": "class K:\n    pass\n\n\ndef size(x):\n    return x + 1\n\n\ndef two(x):\n    return size(x) * 2 - 2\n"})
    b = w.tx("b", {"app.py": "from lib import size\n\n\ndef f():\n    return size(1) + 2\n"})

    def boom(*_, **__):
        raise RecursionError("too deep")

    monkeypatch.setattr(module, name, boom)
    d = w.detector()
    snaps = {t.id: w.engine.snapshot(t.head_commit) for t in (a, b)}
    [c] = d.detect(a, b, snaps)
    assert c.status == SUS and names(c) == {"read_version_mismatch"}
    assert any("RecursionError" in n and "too deep" in n for n in d.notes)


# ------------------------------------------------------------------ certainty

BELL = "class Bell:\n    def ring(self, n):\n        return ['ding'] * n\n\n    @classmethod\n    def small(cls):\n        return cls()\n"
OTHER = "Z = 1\n"
PORCH = "from {} import Bell\n\n\ndef visit(bell: Bell, n):\n    return bell.ring(n)\n"


def moved(lab, files, reader="bell", base=None, porch=None):
    """The class moves as ``files`` say, while the other side edits a function that rings it."""
    text = PORCH.format(reader)
    w = lab({"bell.py": BELL, "house.py": OTHER, "porch.py": text} | (base or {}))
    a = w.tx("a", files | ({"porch.py": porch} if porch else {}))
    return w, a, w.tx("b", {"porch.py": text.replace("bell.ring(n)", "bell.ring(n + 1)")})


@pytest.mark.parametrize("files", [
    {"house.py": OTHER + "\n\n" + BELL, "bell.py": "from house import Bell\n"},
    {"house.py": OTHER + "\n\n" + BELL, "bell.py": "from house import *\n"},
    {"house.py": OTHER + "\n\n" + BELL, "bell.py": "try:\n    from house import Bell\nexcept ImportError:\n    raise\n"},
    {"house.py": OTHER + "\n\n" + BELL.replace("Bell", "Gong"), "bell.py": "from house import Gong as Bell\n"},
    {"bell.py": None, "bell/__init__.py": BELL},
    {"bell.py": None, "bell/__init__.py": "from .core import Bell\n", "bell/core.py": BELL},
])
def test_class_that_moved_and_is_still_offered(lab, files):
    w, a, b = moved(lab, files)
    assert w.detect(a, b) == []


def test_class_offered_by_a_package_moves_inside_it(lab):
    base = {"pkg/__init__.py": "from .a import Bell\n", "pkg/a.py": BELL, "pkg/b.py": OTHER}
    w, a, b = moved(lab, {"pkg/__init__.py": "from .b import Bell\n", "pkg/a.py": OTHER, "pkg/b.py": OTHER + "\n\n" + BELL},
                    "pkg", base)
    assert w.detect(a, b) == []


def test_writer_adapted_the_import_of_the_reader(lab):
    gone = {"house.py": OTHER + "\n\n" + BELL, "bell.py": OTHER}
    w, a, b = moved(lab, gone, porch=PORCH.format("house"))
    assert w.detect(a, b) == []


def test_class_that_moved_for_good_is_still_certain(lab):
    w, a, b = moved(lab, {"house.py": OTHER + "\n\n" + BELL, "bell.py": OTHER})
    found = w.detect(a, b)
    assert found and all(c.status == DET and names(c) == {"removed_symbol_used"} for c in found)


def test_member_that_did_not_move_along(lab):
    less = BELL.replace("def ring(self, n):\n        return ['ding'] * n\n\n    ", "")
    w, a, b = moved(lab, {"house.py": OTHER + "\n\n" + less, "bell.py": "from house import Bell\n"})
    [c] = w.detect(a, b)
    assert c.status == DET and "Bell.ring" in c.explanation


def test_member_that_moved_and_changed_is_compared(lab):
    longer = BELL.replace("return ['ding'] * n", "if n > 3:\n            raise ValueError(n)\n        return 'ding' * n")
    w, a, b = moved(lab, {"house.py": OTHER + "\n\n" + longer, "bell.py": "from house import Bell\n"})
    [c] = w.detect(a, b)
    assert c.status == SUS and "removed_symbol_used" not in names(c) and "Bell.ring" in c.explanation


def test_typescript_class_that_is_passed_on(lab):
    text = "export class Bell {\n  ring(n: number) { return [n]; }\n}\n"
    use = "import { Bell } from './bell';\nexport function visit(bell: Bell, n: number) {\n  return bell.ring(n);\n}\n"
    w = lab({"bell.ts": text, "house.ts": "export const Z = 1;\n", "porch.ts": use})
    b = w.tx("b", {"porch.ts": use.replace("ring(n)", "ring(n + 1)")})
    to = {"house.ts": "export const Z = 1;\n" + text}
    assert w.detect(w.tx("a", to | {"bell.ts": "export { Bell } from './house';\n"}), b) == []
    assert all(c.status == DET for c in w.detect(w.tx("g", to | {"bell.ts": "export const Q = 1;\n"}), b) or [None])


FOR = "def pack(x):\n    return str(x)\n"
USE = "from box import pack\n\n\ndef ship(x):\n    return pack(x) + '!'\n"


@pytest.mark.parametrize("box, status", [
    (OTHER, DET),
    ("from json import dumps as pack\n", SUS),  # another function under the same name
    ("from json import *\n", SUS),
    ("def __getattr__(name):\n    return str\n", SUS),
])
def test_function_that_was_removed_or_replaced(lab, box, status):
    w = lab({"box.py": FOR, "app.py": OTHER})
    [c] = w.detect(w.tx("a", {"box.py": box}), w.tx("b", {"app.py": USE}))
    assert c.status == status


@pytest.mark.parametrize("before, after, status", [
    ("class C:\n    def copy(self):\n        return self\n\n    def n(self):\n        return 1\n", "class C:\n    def n(self):\n        return 1\n", DET),
    ("from collections import UserDict\n\n\nclass C(UserDict):\n    def copy(self):\n        return self\n\n    def n(self):\n        return 1\n",
     "from collections import UserDict\n\n\nclass C(UserDict):\n    def n(self):\n        return 1\n", SUS),
    ("class C:\n    def copy(self):\n        return self\n", "class C:\n    def __getattr__(self, name):\n        return lambda: self\n", SUS),
    ("class C:\n    def copy(self):\n        return self\n", "class C:\n    def __init__(self):\n        self.copy = lambda: self\n", SUS),
])
def test_removed_method(lab, before, after, status):
    w = lab({"c.py": before, "app.py": OTHER})
    b = w.tx("b", {"app.py": "from c import C\n\n\ndef f():\n    return C().copy()\n"})
    found = [c for c in w.detect(w.tx("a", {"c.py": after}), b) if "copy" in c.explanation]
    assert [c.status for c in found] == [status]


def test_written_constructor_that_becomes_a_dataclass(lab):
    w = lab({"c.py": "class C:\n    def __init__(self, a, b=1):\n        self.a = a\n        self.b = b\n", "app.py": OTHER})
    a = w.tx("a", {"c.py": "from dataclasses import dataclass\n\n\n@dataclass\nclass C:\n    a: int\n    b: int = 1\n"})
    assert all(c.status == SUS for c in w.detect(a, w.tx("b", {"app.py": "from c import C\n\n\ndef f(x):\n    return C(x, 2)\n"})))


@pytest.mark.parametrize("call, status", [
    ("    return pack(x) + '!'\n", DET),
    ("    try:\n        return pack(x)\n    except TypeError:\n        return pack(x, 1)\n", SUS),
    ("    with pytest.raises(TypeError):\n        pack(x)\n", SUS),
])
def test_call_that_expects_the_error(lab, call, status):
    w = lab({"box.py": FOR, "app.py": OTHER})
    b = w.tx("b", {"app.py": "import pytest\nfrom box import pack\n\n\ndef ship(x):\n" + call})
    [c] = w.detect(w.tx("a", {"box.py": "def pack(x, n):\n    return str(x) * n\n"}), b)
    assert c.status == status and names(c) == {"call_incompatible"}


def test_assumption_about_a_symbol_that_is_still_offered(lab):
    w = lab({"box.py": FOR, "house.py": OTHER, "app.py": OTHER})
    b = w.tx("b", {"app.py": "B = 2\n"})
    b.assumptions = [Assumption(symbol_id="box.py::pack", kind=AssumptionKind.SIGNATURE, statement="pack(x) takes one value",
                                source=Source.DECLARED, confidence=1.0)]
    to = {"house.py": OTHER + "\n\n" + FOR}
    assert w.detect(w.tx("a", to | {"box.py": "from house import pack\n"}), b) == []
    [c] = w.detect(w.tx("g", to | {"box.py": OTHER}), b)
    assert c.status == DET


def test_edit_of_something_the_other_side_moved_by_rewriting(lab):
    w = lab({"box.py": FOR + "\n\n" + OTHER, "house.py": OTHER})
    b = w.tx("b", {"box.py": FOR.replace("str(x)", "str(x) + '?'") + "\n\n" + OTHER})
    rewritten = "def pack(x):\n    if x is None:\n        raise ValueError(x)\n    return repr(x)\n"
    kept = w.tx("a", {"box.py": "from house import pack\n\n" + OTHER, "house.py": rewritten})
    assert [c.status for c in w.detect(kept, b) if "write_write" in names(c)] == [SUS]
    gone = w.tx("g", {"box.py": OTHER})
    assert [c.status for c in w.detect(gone, b) if "write_write" in names(c)] == [DET]


# ------------------------------------------------------------------ reading


def test_sources_are_read_in_batches(lab, monkeypatch):
    many = {f"m{i}.py": f"class C{i}(str):\n    pass\n" for i in range(60)}
    w = lab(many | {"lib.py": "def size(x):\n    return x\n", "app.py": OTHER})
    a, b = w.tx("a", {"lib.py": "def size(x):\n    return x + 1\n"}), w.tx(
        "b", {"app.py": "from lib import size\n\n\ndef f():\n    return size(1) + 2\n"})
    snaps = {t.id: w.engine.snapshot(t.head_commit) for t in (a, b)} | {w.base: w.engine.snapshot(w.base)}
    calls, real = [], Git.run_bytes
    monkeypatch.setattr(Git, "run_bytes", lambda self, *x, **k: (calls.append(x), real(self, *x, **k))[1])
    d = ConflictDetector(w.engine, config=DetectorConfig())
    [c] = d.detect(a, b, snaps)
    assert c.status == SUS and len(calls) < 15
    kinds = d._classes(d._side(a, snaps), snaps[a.id])
    assert len(kinds) == 60 and set(kinds.values()) == {("str", False)}


@pytest.mark.parametrize("source, kind", [
    ("class A(\n    int,\n):\n    x: int = 1\n", ("number", False)),
    ("@dataclass(\n    frozen=True,\n)\nclass A:\n    x: int\n", ("", True)),
    ("class A(dict): pass\n", ("dict", False)),
    ("    class A(list):  # inner\n        x = 1\n", ("list", False)),
    ("@tag('class x:')\nclass A(NamedTuple):\n    x: int\n", ("tuple", True)),
    ("@tag('''\nclass B(int):\n''')\nclass A(str):\n    x = 1\n", ("str", False)),
])
def test_class_kind_from_the_first_lines(source, kind):
    assert effects.class_kind(source) == kind
