"""M1: carrying test results from both branches over to their merge. Rules: docs/RESEARCH_AGENDA.md, M1; details: research/realmerges.md, section 7.

A test's result on a parent holds for the merge if nothing it used there differs between that parent and the merge. "Used" is taken from one
recorded run per parent (m1_probe.py) and from the import statements of the files. Two grains are compared on the same records: a changed file
counts as a whole ("file"), or its functions count one by one and the rest of it as one more unit ("function").

    python -m realmerges.m1 run dev|score [PROJECT...] [--first N]
    python -m realmerges.m1 conflicts   the 32 known conflicts of the benchmark and the two of W8
    python -m realmerges.m1 table dev|score
"""

from __future__ import annotations

import ast
import builtins
import hashlib
import json
import os
import pickle
import random
import re
import sys
import time
import tomllib
import warnings
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

from helix.core.gitio import Git
from helix.verify.sandbox import Limits, Sandbox, read_untrusted, tool_grants
from helix.verify.trees import Trees

from . import projects
from .common import CACHE, DATA, kept_options, load
from .study import Suite

PROBE = Path(__file__).with_name("m1_probe.py")
OUT, STORE = DATA / "m1", CACHE / "m1"
LIMITS = Limits(timeout=600, cpu_seconds=600, memory_mb=3072, processes=64)
NATIVE = (".c", ".cc", ".cpp", ".h", ".pyx", ".pxd", ".so", ".rs", ".dylib", ".pyd")
PLAIN_FILES = 5  # merges per project whose parents also run without recording, for the overhead
_Func = (ast.FunctionDef, ast.AsyncFunctionDef)
_MUTATORS = {"append", "add", "update", "setdefault", "insert", "extend", "pop", "popitem", "remove", "discard", "clear", "register", "appendleft"}


# ------------------------------------------------------------------------------ one source file


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()[:16]


def _root(node: ast.AST) -> str | None:
    while isinstance(node, (ast.Attribute, ast.Subscript)):
        node = node.value
    return node.id if isinstance(node, ast.Name) else None


def _writes(body: list[ast.stmt], foreign) -> set[str]:
    """The names, among those that ``foreign`` accepts, whose objects these statements change."""
    out = set()
    for top in body:
        for n in ast.walk(top):
            changed: list[ast.AST] = []
            if isinstance(n, (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Delete)):
                targets = n.targets if isinstance(n, (ast.Assign, ast.Delete)) else [n.target]
                flat = [x for t in targets for x in (t.elts if isinstance(t, (ast.Tuple, ast.List)) else [t])]
                changed = [t for t in flat if isinstance(t, (ast.Attribute, ast.Subscript))]
            elif isinstance(n, ast.Call):
                f = n.func
                if isinstance(f, ast.Attribute) and f.attr in _MUTATORS:
                    changed = [f.value]
                elif isinstance(f, ast.Name) and f.id in ("setattr", "delattr") and n.args:
                    changed = [n.args[0]]
            for t in changed:
                if (x := _root(t)) and foreign(x):
                    out |= {x, *(y.attr for y in ast.walk(t) if isinstance(y, ast.Attribute))}
    return out


def _kept_names(f: ast.AST) -> set[str]:
    """Under which names others find what this function leaves behind: its own if a decorator caches it, and those of what it changes
    that is not local to it."""
    names = set()
    for d in f.decorator_list:
        name = d.func if isinstance(d, ast.Call) else d
        name = name.attr if isinstance(name, ast.Attribute) else getattr(name, "id", "")
        if re.search(r"cache|memoi|once|singleton", name, re.I):
            names.add(f.name)
    args = f.args
    local = {a.arg for a in [*args.posonlyargs, *args.args, *args.kwonlyargs, *filter(None, (args.vararg, args.kwarg))]} - ({"cls"} if f.name != "__init_subclass__" else set())
    for n in ast.walk(f):
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
            local.add(n.id)
        elif isinstance(n, _Func) and n is not f:
            local.add(n.name)
        elif isinstance(n, ast.arg) and n.arg != "cls":
            local.add(n.arg)
        elif isinstance(n, ast.ExceptHandler) and n.name:
            local.add(n.name)
        elif isinstance(n, ast.ClassDef):
            local.add(n.name)
    shared = {x for n in ast.walk(f) if isinstance(n, ast.Global) for x in n.names}
    found = _writes(f.body, lambda r: r not in local or r in shared)
    return names | shared | (found - {"cls"} or found)  # an attribute of the class is found under its own name


DOTTED = re.compile(r"[^\W\d]\w*(\.[^\W\d]\w*)+")
SAFE_DECORATOR = re.compile(
    r"^(property|staticmethod|classmethod|.*\.(setter|getter|deleter)|(typing\.|t\.|te\.|typing_extensions\.)?(overload|final|override|deprecated|no_type_check)|"
    r"(functools\.)?(cached_property|lru_cache|cache|wraps|total_ordering|singledispatch)|(contextlib\.|c\.)?(async)?contextmanager|pytest\.mark\..*|pytest\.fixture)$")  # fmt: skip
# Names that somebody uses without writing them: the interpreter, enum, pytest, unittest.
IMPLICIT = re.compile(r"^(__\w+__|_[a-z]\w*_|pytest_\w+|pytestmark|collect_ignore\w*|set_?up\w*|tear_?down\w*|(async|add)?SetUp\w*|(async)?TearDown\w*|runTest|run|load_tests)$", re.I)
SAFE_BASE = {"object", "Generic", "ABC", "Exception", "BaseException", "Warning", "UserWarning", "DeprecationWarning"} | {
    n for n, x in vars(builtins).items() if isinstance(x, type) and issubclass(x, BaseException)}  # fmt: skip


MODULE = {"__getattr__", "__dir__", "__path__", "__class__", "__test__", "collect_ignore", "collect_ignore_glob", "pytest_plugins", "pytestmark"}


def implicit(name: str, owner: str) -> bool:
    return bool(IMPLICIT.match(name)) and (bool(owner) or name in MODULE or not name.startswith("__"))


# Methods that library code calls on any object that has them.
DUCK = {"read", "write", "readline", "readlines", "writelines", "close", "flush", "seek", "tell", "fileno", "isatty", "readable", "writable", "seekable", "keys", "items", "values",
        "get", "send", "throw", "acquire", "release", "append", "extend", "pop", "filter", "emit", "encode", "decode", "name", "mode", "encoding", "errors"}  # fmt: skip


@dataclass
class Unit:
    """Something with a name that module or class code defines: a function without its body, an assignment, an import, a class."""

    text: str
    moves: bool = False  # adding or removing it can be noticed without its name being written anywhere
    turns: bool = False  # so can a change
    owner: str = ""  # the class it is in
    target: tuple = ()  # for an import: (level, module, name)
    loads: frozenset | None = frozenset()  # names whose values its evaluation needs; None if it may do more than that


@dataclass
class Meta:
    """What matters about one version of a Python file."""

    whole: str  # everything but formatting and comments
    rest: str = ""  # module code without a name of its own
    units: dict[str, Unit] = field(default_factory=dict)
    funcs: dict[str, str] = field(default_factory=dict)  # bodies
    classes: dict[str, tuple] = field(default_factory=dict)  # name -> (last names of the bases, has keywords or decorators)
    calm: frozenset = frozenset()  # classes that build only on the standard library: nobody is told when one is made
    alls: frozenset = frozenset()
    says: dict[str, frozenset] = field(default_factory=dict)  # names that a function mentions
    strong: frozenset = frozenset()  # names whose value module code uses
    every: frozenset = frozenset()  # and those it only imports or has in annotations
    aliases: tuple = ()
    imports: list = field(default_factory=list)  # of module code: (level, module, members)
    lazy: dict[str, list] = field(default_factory=dict)  # of functions
    keeps: dict[str, frozenset] = field(default_factory=dict)  # functions whose work may outlive the call -> names under which it is found
    outward: list = field(default_factory=list)  # imports of the modules that module code changes something of
    strings: frozenset = frozenset()  # that may name a file
    words: frozenset = frozenset()  # in strings, and names of arguments
    pieces: frozenset = frozenset()  # of names that may be put together


def dotted(node: ast.AST) -> str:
    node = node.func if isinstance(node, ast.Call) else node
    if isinstance(node, ast.Attribute):
        return dotted(node.value) + "." + node.attr
    return node.id if isinstance(node, ast.Name) else "?"


def mentions(nodes, foreign: frozenset | set = frozenset()) -> set[str]:
    """Names written in this code, without attributes of ``foreign`` things: modules and names of other packages."""
    out = set()
    for top in nodes:
        for n in ast.walk(top):
            if isinstance(n, ast.Name):
                out.add(n.id)
            elif isinstance(n, ast.Attribute):
                x = n
                while isinstance(x, ast.Attribute):
                    x = x.value
                if not (isinstance(x, ast.Name) and x.id in foreign):
                    out.add(n.attr)
            elif isinstance(n, ast.arg):
                out.add(n.arg)
            elif isinstance(n, ast.Constant) and isinstance(n.value, str):
                out |= set(re.findall(r"[^\W\d]\w*", n.value))
            elif isinstance(n, (ast.Import, ast.ImportFrom)):
                out |= {x for a in n.names for x in (a.name.split(".")[-1], a.asname) if x}
            elif isinstance(n, (ast.Global, ast.Nonlocal)):
                out |= set(n.names)
            elif isinstance(n, ast.MatchClass):
                out |= set(n.kwd_attrs)
    return out


ANY = "*"  # stands in ``says`` for a function that lists what there is; "visit_*" for one that looks for names with that beginning
SOME = "?"  # and for one that looks up a name which it got from elsewhere. That name has to be written somewhere, at least in parts.


def _looks_around(f: ast.AST) -> set[str]:
    """Does it look things up by a name that is made at run time, or list what there is?"""
    out = set()
    harmless = {id(n.value) for n in ast.walk(f) if isinstance(n, ast.Attribute) and n.attr in ("update", "pop", "setdefault") and isinstance(n.value, ast.Attribute)}  # x.__dict__.update
    harmless |= {id(n) for n in ast.walk(f) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "self" and n.attr == "__dict__"}  # filled by what ran
    own_names = any(isinstance(n, ast.Attribute) and n.attr in ("__name__", "__qualname__") for n in ast.walk(f))
    for n in ast.walk(f):
        if isinstance(n, ast.Call):
            name = dotted(n.func).split(".")[-1]
            if name in ("getattr", "hasattr", "attrgetter", "methodcaller"):
                x = n.args[1] if len(n.args) > 1 and name.endswith("attr") else n.args[0] if n.args and not name.endswith("attr") else ast.Constant("")
                if isinstance(x, ast.Constant):
                    continue
                start = x.values[0] if isinstance(x, ast.JoinedStr) and x.values else x.left if isinstance(x, ast.BinOp) and isinstance(x.op, (ast.Add, ast.Mod)) else x
                start = start.value.split("%")[0] if isinstance(start, ast.Constant) and isinstance(start.value, str) else ""
                out.add(start + ANY if start or own_names else SOME)
            if any(k.arg in ("spec", "spec_set", "autospec") for k in n.keywords):
                out.add(ANY)
            if name in ("exec", "eval"):  # the text comes from somewhere
                out.add(SOME)
            on_self = isinstance(n.func, ast.Attribute) and _root(n.func) == "self" or name == "vars" and [getattr(x, "id", "") for x in n.args] == ["self"]
            if not on_self and name in ("create_autospec", "dir", "vars", "globals", "getmembers", "signature", "getfullargspec", "get_type_hints", "__subclasses__", "getsource"):
                out.add(ANY)
        elif isinstance(n, ast.Attribute) and id(n) not in harmless and n.attr in ("__dict__", "__annotations__", "__signature__", "__subclasses__"):
            out.add(ANY)
    return out


def read(data: bytes, outside: frozenset = frozenset(sys.stdlib_module_names)) -> Meta:
    """``outside``: names of installed packages that the repository does not contain."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(data)
        strings = frozenset(re.split(r"[\\/]", n.value)[-1] for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and 0 < len(n.value) < 120 and "\n" not in n.value)
        meta = Meta(digest(ast.dump(tree)), strings=strings)
        docs = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (*_Func, ast.ClassDef, ast.Module)) and ast.get_docstring(n, clean=False) is not None}
        texts = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs]
        meta.words = frozenset(w for t in texts for w in re.findall(r"[^\W\d]\w*", t)) | {n.arg for n in ast.walk(tree) if isinstance(n, (ast.keyword, ast.arg)) and n.arg}
        meta.pieces = frozenset(w for t in texts for w in re.split(r"%\(?\w*\)?s|\{\w*\}", t) if len(w.strip("_")) > 2 and w.isidentifier())
        aliases: dict[str, str] = {}

        def requests(nodes) -> list:
            out = []
            for n in nodes:
                if isinstance(n, ast.Import):
                    for a in n.names:
                        out.append((0, a.name, ()))
                        aliases[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]
                elif isinstance(n, ast.ImportFrom):
                    out.append((n.level, n.module or "", tuple(a.name for a in n.names)))
                    for a in n.names:
                        aliases[a.asname or a.name] = f"{n.module}.{a.name}" if n.module and not n.level else a.name
                elif isinstance(n, ast.Call):  # monkeypatch.setattr("package.module.name", ...)
                    out += [(0, x.value, ()) for x in n.args if isinstance(x, ast.Constant) and isinstance(x.value, str) and DOTTED.fullmatch(x.value)]
            return out

        def chains(nodes) -> list:
            """``pkg.sub.name`` after ``import pkg`` can reach a module that somebody else imported."""
            out = set()
            for n in nodes:
                parts, x = [], n
                while isinstance(x, ast.Attribute):
                    parts.append(x.attr)
                    x = x.value
                if parts and isinstance(x, ast.Name) and x.id in aliases:
                    out.add((0, aliases[x.id], (".".join(parts[::-1][:2]), parts[-1])))
            return sorted(out)

        rest: list[str] = []
        strong: set[str] = set()
        weak: set[str] = set()
        module: list[ast.AST] = []  # every node of module code
        functions: dict[str, list] = {}
        renamed: set[tuple[str, str]] = set()

        std = set()
        for n in tree.body:
            if isinstance(n, ast.Import):
                std |= {a.asname or a.name.split(".")[0] for a in n.names if a.name.split(".")[0] in sys.stdlib_module_names | {"pytest"}}
            elif isinstance(n, ast.ImportFrom) and not n.level and (n.module or "").split(".")[0] in sys.stdlib_module_names | {"pytest", "typing_extensions"}:
                std |= {a.asname or a.name for a in n.names}
        bound = Counter(x.id for x in ast.walk(tree) if isinstance(x, ast.Name) and isinstance(x.ctx, (ast.Store, ast.Del)))
        bound.update(a.arg for a in ast.walk(tree) if isinstance(a, ast.arg))
        everywhere = [n for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))]
        ours = {a.asname or a.name.split(".")[0] for n in everywhere for a in n.names if (n.level or (n.module or "").split(".")[0] not in outside if isinstance(n, ast.ImportFrom) else a.name.split(".")[0] not in outside)}
        foreign = {a.asname or a.name.split(".")[0] for n in tree.body if isinstance(n, ast.Import) for a in n.names} - ours - bound.keys()
        text_only = any(isinstance(n, ast.ImportFrom) and n.module == "__future__" and any(a.name == "annotations" for a in n.names) for n in tree.body)

        def loads(nodes) -> frozenset | None:
            """The names these expressions need, or None if they call or look into something that can change with the repository."""
            out = set()
            for top in filter(None, nodes):
                for n in ast.walk(top):
                    if isinstance(n, ast.Call) and not ((q := _root(n.func)) and q in std):
                        return None
                    if isinstance(n, ast.Attribute) and not ((q := _root(n)) and q in std):
                        return None
                    if isinstance(n, (ast.Await, ast.Yield, ast.YieldFrom, ast.Subscript)) and not (isinstance(n, ast.Subscript) and ((q := _root(n)) in std or q in vars(builtins))):
                        return None
                    if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id not in std:
                        out.add(n.id)
            return frozenset(out)

        def merged_loads(a: frozenset | None, b: frozenset | None) -> frozenset | None:
            return None if a is None or b is None else a | b

        def unit(name: str, new: Unit) -> None:
            if name in meta.units:  # defined twice: a getter and its setter, or two versions; the order counts
                old = meta.units[name]
                new = Unit(digest(old.text + new.text), old.moves or new.moves, old.turns or new.turns, new.owner, (), merged_loads(old.loads, new.loads))
            meta.units[name] = new

        def function(f, prefix: str, owner: str) -> None:
            functions.setdefault(prefix + f.name, []).append(f)
            every = [dotted(d) for d in f.decorator_list]
            known = all(SAFE_DECORATOR.match(d) or d.split(".")[0] in std - {"atexit"} for d in every) and not any("abstract" in d for d in every)
            auto = any("autouse" in ast.dump(d) or "arg='name'" in ast.dump(d) for d in f.decorator_list) or bool(owner) and f.name in DUCK
            doc = ast.get_docstring(f, clean=False)
            kind = any(isinstance(x, (ast.Yield, ast.YieldFrom)) for x in ast.walk(f))
            args = ast.dump(f.args) + "".join(map(ast.dump, f.decorator_list)) + (ast.dump(f.returns) if f.returns else "")
            unit(prefix + f.name, Unit(digest(f"{type(f).__name__}{args}{doc!r}{kind}"), auto or not known or implicit(f.name, owner), auto or not known, owner, (),
                                      loads([*(x for d in f.decorator_list if isinstance(d, ast.Call) for x in (*d.args, *d.keywords)), *f.args.defaults, *f.args.kw_defaults,
                                             *([] if text_only else [*(a.annotation for a in ast.walk(f.args) if isinstance(a, ast.arg)), f.returns])])))
            values = [*f.decorator_list, *f.args.defaults, *(d for d in f.args.kw_defaults if d)]
            strong.update(mentions(values, foreign))
            strong.update(x for d in f.decorator_list for x in mentions([d], foreign))
            weak.update(mentions([f.args, *filter(None, [f.returns])], foreign))
            module.extend(x for part in (*f.decorator_list, f.args, *filter(None, [f.returns])) for x in ast.walk(part))

        def visit(body: list[ast.stmt], prefix: str, owner: str) -> None:
            for k, n in enumerate(body):
                if isinstance(n, _Func):
                    function(n, prefix, owner)
                    continue
                if not isinstance(n, ast.ClassDef):
                    module.extend(ast.walk(n))
                if isinstance(n, ast.Pass):
                    continue
                if isinstance(n, ast.ClassDef):
                    head = [*n.bases, *n.keywords, *n.decorator_list]
                    module.extend(x for h in head for x in ast.walk(h))
                    strong.update(mentions(head, foreign))
                    meta.classes[prefix + n.name] = tuple(dotted(b.value if isinstance(b, ast.Subscript) else b).split(".")[-1] for b in n.bases), bool(n.keywords or n.decorator_list or any(isinstance(x, _Func) and x.name == "__init_subclass__" for x in n.body))
                    if not n.keywords and all(_root(b) in std or _root(b) in SAFE_BASE for b in n.bases):
                        meta.calm |= {prefix + n.name}
                    unit(prefix + n.name, Unit(digest("".join(map(ast.dump, head))), bool(n.keywords) or any(dotted(d).split(".")[0] not in std for d in n.decorator_list), True, owner, (), loads(n.bases)))
                    unit(prefix + n.name + ".__doc__", Unit(digest(repr(ast.get_docstring(n, clean=False)))))
                    visit(n.body, prefix + n.name + ".", prefix + n.name)
                elif isinstance(n, (ast.Import, ast.ImportFrom)):
                    for a in n.names:
                        bound = a.asname or a.name.split(".")[0]
                        if a.name == "*" or isinstance(n, ast.ImportFrom) and n.module == "__future__":
                            rest.append(ast.dump(n))
                            continue
                        unit(prefix + bound, Unit(digest(ast.dump(a) + (f"{n.level}{n.module}" if isinstance(n, ast.ImportFrom) else "")), implicit(bound, owner), True, owner, (n.level, n.module or "", a.name) if isinstance(n, ast.ImportFrom) else (), frozenset() if bound in std else None))
                        weak.update({a.name.split(".")[-1]})
                        if a.asname and a.asname != a.name:
                            renamed.add((a.name, a.asname))
                elif isinstance(n, (ast.Assign, ast.AnnAssign)) and all(isinstance(t, ast.Name) for t in (n.targets if isinstance(n, ast.Assign) else [n.target])):
                    for t in n.targets if isinstance(n, ast.Assign) else [n.target]:
                        if t.id == "__all__" and not prefix and isinstance(n.value, (ast.List, ast.Tuple)) and all(isinstance(e, ast.Constant) for e in n.value.elts):
                            meta.alls |= {e.value for e in n.value.elts}
                            continue
                        unit(prefix + t.id, Unit(digest(ast.dump(n)), implicit(t.id, owner), implicit(t.id, owner), owner, (),
                                                    loads([n.value, None if text_only or isinstance(n, ast.Assign) else n.annotation])))
                    if n.value is not None and "__all__" not in [getattr(t, "id", "") for t in getattr(n, "targets", [])]:
                        strong.update(mentions([n.value], foreign))
                    if isinstance(n, ast.AnnAssign):
                        weak.update(mentions([n.annotation], foreign))
                elif isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant):
                    if not prefix and k == 0:
                        unit("__doc__", Unit(digest(ast.dump(n))))
                elif isinstance(n, ast.If) and "TYPE_CHECKING" in ast.dump(n.test) and not isinstance(n.test, ast.UnaryOp):
                    names = {a.asname or a.name for x in ast.walk(n) if isinstance(x, (ast.Import, ast.ImportFrom)) for a in x.names}
                    weak.update(names)
                    visit(n.orelse, prefix, owner)
                else:
                    text = ast.dump(n)
                    inner = [x for x in ast.walk(n) if isinstance(x, _Func)]
                    for f in inner:  # kept with its body, and known as a function for the sake of the recording
                        functions.setdefault(prefix + f.name, []).append(f)
                    rest.append(prefix + text)
                    unit(f"#{len(rest)}", Unit(""))  # its place among the names
                    strong.update(mentions([n], foreign))

        visit(tree.body, "", "")
        skip = {id(x) for n in ast.walk(tree) if isinstance(n, ast.If) and "TYPE_CHECKING" in ast.dump(n.test) and not isinstance(n.test, ast.UnaryOp) for b in n.body for x in ast.walk(b)}
        module = [x for x in module if id(x) not in skip]
        imported = requests(module)
        outer = dict(aliases)
        meta.imports = [*imported, *chains(module)]
        meta.outward = _writes([s for s in tree.body if not isinstance(s, (*_Func, ast.ClassDef))], lambda r: r in outer)
        meta.outward = [(0, outer[x], ()) if x in outer else (0, "", ()) for x in sorted(meta.outward & outer.keys())]
        for n in ast.walk(tree):  # ``from . import x`` has no absolute name
            if meta.outward and isinstance(n, ast.ImportFrom) and n.level:
                meta.outward.append((n.level, n.module or "", tuple(a.name for a in n.names)))
        meta.rest, meta.strong, meta.every, meta.aliases = digest("\n".join(rest)), frozenset(strong), frozenset(strong | weak), tuple(sorted(renamed))
        for name, versions in functions.items():
            inside = [x for f in versions for x in ast.walk(f)]
            lazy = requests(inside)
            lazy += [(0, x.value, ()) for x in inside if isinstance(x, ast.Constant) and isinstance(x.value, str) and DOTTED.fullmatch(x.value)]
            if any(isinstance(x, ast.Attribute) and x.attr in ("import_module", "modules") or isinstance(x, ast.Name) and x.id in ("import_module", "__import__") for x in inside):
                lazy += [(0, x.value, ()) for x in inside if isinstance(x, ast.Constant) and isinstance(x.value, str) and x.value.isidentifier()]
            if lazy := [*lazy, *chains(inside)]:
                meta.lazy[name] = lazy
            aliases.clear()
            aliases.update(outer)
            if kept := frozenset().union(*map(_kept_names, versions)):
                meta.keeps[name] = kept
            meta.funcs[name] = digest("\n".join(ast.dump(s) for f in versions for s in f.body))
            meta.says[name] = frozenset(mentions([x for f in versions for x in (f.args, *(f.body[1:] if ast.get_docstring(f) else f.body))], foreign) | set().union(*map(_looks_around, versions)))
        return meta
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        h = hashlib.sha256(data).hexdigest()
        return Meta(h, h)


@dataclass
class Change:
    """The difference between two versions of a file."""

    whole: bool = False  # who depends on the module's code is affected
    funcs: set = field(default_factory=set)
    moved: set = field(default_factory=set)  # names that are new or gone
    turned: set = field(default_factory=set)  # names that mean something else


def plain(cls: str, classes: dict[str, list[tuple]], seen: frozenset = frozenset()) -> bool:
    """Is every class above it made in this repository in the ordinary way? Then nobody calls a method without writing its name."""
    if cls in seen:
        return True
    found = classes.get(cls)
    if not found:
        return cls in SAFE_BASE
    return all(not special and all(plain(b, classes, seen | {cls}) for b in bases) for bases, special in found)


def compare(old: Meta, new: Meta, classes: dict[str, list[tuple]], tests: bool, there=lambda target: False) -> Change:
    c = Change(whole=old.rest != new.rest or not old.units and not new.units)
    c.funcs = {q for q in old.funcs.keys() | new.funcs.keys() if old.funcs.get(q) != new.funcs.get(q)}
    if diff := old.alls ^ new.alls:
        c.moved |= diff | {"__all__"}
    if [q for q in old.units if q in new.units] != [q for q in new.units if q in old.units]:
        c.whole = True
    place = {q: k for k, q in enumerate(new.units)}

    def sure(q: str, u: Unit) -> bool:
        """Can evaluating it neither fail nor touch anything else?"""
        if u.loads is None:
            return bool(u.target) and there(u.target)
        for n in u.loads - vars(builtins).keys() - {q.split(".")[-1]}:
            at = next((x for x in (u.owner + "." + n, n) if x in new.units), None)
            if at is None or at not in old.units or old.units[at].text != new.units[at].text or place[at] > place.get(q, 1 << 30):
                return False
        return True

    for q in old.units.keys() | new.units.keys():
        a, b = old.units.get(q), new.units.get(q)
        if a and b and a.text == b.text:
            continue
        last, owner = q.split(".")[-1], (a or b).owner
        fresh = bool(owner) and (owner not in old.units or owner not in new.units)  # the class itself is new or gone
        c.whole |= not sure(q, b) if b else a.loads is None and q not in old.funcs and not sure(q, a)
        if a and b:
            c.whole |= a.turns or b.turns or bool(owner) and q not in old.funcs and not plain(owner.split(".")[-1], classes)
            c.turned.add(last)
            c.funcs.add(q)
        else:
            alone = tests and last.startswith("test") and q in (old.funcs if a else new.funcs)
            c.whole |= (a or b).turns and q not in (old if a else new).classes if fresh else (a or b).moves or bool(owner) and not alone and not plain(owner.split(".")[-1], classes)
            c.whole |= q in (old if a else new).classes and not (plain(last, classes) or q in (old if a else new).calm or tests and plain(last, classes, frozenset({"TestCase", "IsolatedAsyncioTestCase"})))
            c.moved.add(last)
            c.funcs.add(q)
    return c


# ------------------------------------------------------------------------------------ one tree


@cache
def _top(site: str) -> frozenset[str]:
    return frozenset(sys.stdlib_module_names | {p.name.split(".")[0] for p in Path(site).iterdir()})


def stem(path: str) -> str:
    return path[: -len("/__init__.py")] if path.endswith("/__init__.py") else path[:-3]


def ancestors(path: str) -> list[str]:
    parts = path.split("/")[:-1]
    return ["/".join(parts[:n]) + "/" if n else "" for n in range(len(parts), -1, -1)]


def wanted(path: str, requests: list) -> set[str]:
    """Stems of the files that these import statements would find, wherever a file could be put to be found."""
    out, up = set(), ancestors(path)
    for level, module, members in requests:
        if level:
            if level > len(up):
                continue
            bases = [up[level - 1]]
        else:
            bases = ["", "src/", "lib/", *up]
        for base in set(bases):
            parts = module.split(".") if module else []
            out |= {base + "/".join(parts[:n]) for n in range(1, len(parts) + 1)}
            out |= {base + "/".join([*parts, *m.split(".")]) for m in members if m != "*"}
            if level and not module:
                out.add(base.rstrip("/"))
    return out


class Metas:
    """Meta by content, kept on disk like any build cache."""

    def __init__(self, name: str, trees: Trees, outside: frozenset = frozenset(sys.stdlib_module_names)):
        self.path, self.trees, self.changed = STORE / f"meta-{name}-{digest(Path(__file__).read_text())}.pickle", trees, False
        self.known: dict[str, Meta] = {}
        self.outside = outside
        if self.path.exists():
            self.outside, self.known = pickle.loads(self.path.read_bytes())

    def look(self, *trees: dict[str, str]) -> None:
        """Take note of what the repository itself contains. What is known is forgotten if that makes a difference."""
        own = {re.sub(r"^(src|lib)/", "", p).split("/")[0].removesuffix(".py") for t in trees for p in t if p.endswith(".py")}
        if self.outside & own:
            self.outside -= own
            self.known, self.changed = {}, True

    def of(self, shas) -> dict[str, Meta]:
        todo = [s for s in dict.fromkeys(shas) if s not in self.known]
        if todo:
            self.known |= {s: read(d, self.outside) for s, d in self.trees.blobs(todo).items()}
            self.changed = True
        return self.known

    def save(self) -> None:
        if self.changed:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_bytes(pickle.dumps((self.outside, self.known)))
            tmp.rename(self.path)
            self.changed = False


# ---------------------------------------------------------------------------- one recorded run


LOOKS = ("?", "?")  # stands among the functions of a test whose own text we do not have, such as a doctest


@dataclass
class Record:
    """A parent's run in the form in which it is asked. Sets of files are integers with one bit per file."""

    files: dict[str, str]
    bit: dict[str, int]
    outcome: dict[str, str]
    order: list[str]
    mask: dict[str, int]  # test -> files whose module code it depends on
    funcs: dict[str, frozenset]  # test -> functions that ran for it
    things: dict[str, frozenset]  # test -> (kind, value): files opened, directories listed, names imported, other processes
    parts: dict[str, tuple]  # module -> (functions, things) of its import
    kept: list[tuple]  # (bit of its file, names under which it is found, functions, things, mask, was it done before the tests?) of work that is cached
    position: dict[str, int]
    want: dict[str, set]  # module -> stems its import statements look for
    lazy: dict[tuple, set]
    collected: dict[str, list[str]]  # test file -> its tests
    reach: dict[str, int]  # module -> itself and what it imports
    session: tuple = (frozenset(), frozenset(), 0)
    during: frozenset = frozenset()  # modules that a test loaded
    why: tuple = ()  # what the last decision found changed: modules, names of cached work


def speller(metas):
    """Can this name come out of the strings of the repository?"""
    metas = list(metas)
    words, pieces = frozenset().union(*(m.words for m in metas)), frozenset().union(*(m.pieces for m in metas))
    starts, ends = tuple(pieces), tuple(pieces)

    @cache
    def spelled(name: str) -> bool:
        return name in words or name.startswith(starts) or name.endswith(ends)

    return spelled


def build(raw: list, files: dict[str, str], metas: Metas) -> Record:
    py = {p: s for p, s in files.items() if p.endswith(".py")}
    known = metas.of(py.values())
    bit = {p: 1 << i for i, p in enumerate(py)}
    stems = {}
    for p in py:
        stems.setdefault(stem(p), p)
    want = {p: wanted(p, known[s].imports) | {u.rstrip("/") for u in ancestors(p) if u} for p, s in py.items()}
    lazy: dict[tuple, set] = {}

    def lazily(f: tuple) -> set:
        if f not in lazy:
            lazy[f] = wanted(f[0], known[py[f[0]]].lazy.get(f[1], [])) if f[0] in py else set()
        return lazy[f]

    ran, more, loads, tests, table = {}, {}, [], [], []
    outcome, order = {}, []
    hot = []
    for row in raw:
        if row[0] == "symbols":
            table = [tuple(x) for x in row[1]]
        elif row[0] == "load":
            loads.append(row[1:])
        elif row[0] == "test":
            tests.append(row[1:])
        elif row[0] == "result":
            outcome[row[1]] = row[2]
        elif row[0] == "collected":
            order = row[1]
        elif row[0] == "hot":
            hot = [tuple(x) for x in row[1]]
    for row in raw:
        if row[0] == "ran":
            ran[row[1]] = frozenset(table[i] for i in row[2])
            more[row[1]] = frozenset((k, v) for k, v in row[3])

    none: frozenset = frozenset()
    edges = {p: {stems[w] for w in want[p] if w in stems} for p in py}
    for path, by, *_ in loads:
        if by in edges and path in py:
            edges[by].add(path)
    parts = {}
    for p in py:
        key = "mod|" + p
        parts[p] = ran.get(key, none), more.get(key, none)
        for f in parts[p][0]:
            edges[p] |= {f[0], *(stems[w] for w in lazily(f) if w in stems)} & py.keys()
        for f in parts[p][0]:  # what a cached function loaded for whoever came first
            edges[p] |= {v for k, v in more.get("cache|" + "|".join(f), ()) if k == "loaded"} & py.keys()
    # closures, by repeated union
    reach = {p: bit[p] | sum(bit[q] for q in edges[p] if q != p) for p in py}
    again = True
    while again:
        again = False
        for p in py:
            new = reach[p]
            for q in edges[p]:
                new |= reach[q]
            if new != reach[p]:
                reach[p], again = new, True

    @cache
    def of_functions(fs: frozenset) -> int:
        m = 0
        for f in fs:
            m |= reach.get(f[0], 0)
            for w in lazily(f):
                if w in stems:
                    m |= reach[stems[w]]
        return m

    def loaded(things: frozenset) -> int:
        m = 0
        for kind, value in things:
            if kind == "loaded":
                m |= reach.get(value, 0)
        return m

    def key_mask(key: str) -> int:
        return of_functions(ran.get(key, none)) | loaded(more.get(key, none))

    # Work that may be cached: whoever can reach the function's file may see it. What ran more often than we can tell apart
    # brings along everything that ran for whoever called it. Modules that call such a function on import leave something with it.
    kept = []
    callers = defaultdict(set)
    for key, fs in ran.items():
        for f in fs:
            if f[1] in known[py[f[0]]].keeps if f[0] in py else False:
                callers[f].add(key)
    for f, by in callers.items():
        group = ["cache|" + "|".join(f), *(by if f in hot else ())]
        fs = frozenset().union(*(ran.get(k, none) for k in group))
        th = frozenset().union(*(more.get(k, none) for k in group))
        m = of_functions(fs) | loaded(th)
        for k in by:
            if k.startswith("mod|"):
                m |= reach.get(k[4:], 0)
        kept.append((bit[f[0]], known[py[f[0]]].keeps[f[1]], fs, th, m, any(not k.startswith(("test|", "fix|")) for k in by)))

    spelled = speller(known[h] for h in py.values())
    # Whoever mentions a name under which cached work is found depends on all that this work depended on.
    speakers = [frozenset((p, q) for p, h in py.items() for q, said in known[h].says.items() if ANY in said or said & names or SOME in said and any(map(spelled, names)) or any(x[-1:] == ANY and any(n.startswith(x[:-1]) for n in names) for x in said if len(x) > 1)) | {LOOKS} for _, names, *_ in kept]

    def with_cached(m: int, fs: frozenset) -> int:
        again = True
        while again:
            again = False
            for (b, _names, _fs, _th, more_m, _), who in zip(kept, speakers, strict=True):
                if m & b and more_m | m != m and not who.isdisjoint(fs):
                    m, again = m | more_m, True
        return m

    kept[:] = [(b, names, fs, th, with_cached(m, fs), early) for b, names, fs, th, m, early in kept]

    # Modules loaded in a way that import statements do not show, or that change other modules, stay loaded for later tests.
    late: list[tuple] = []  # (position, files whose dependents see it, mask)
    position = {t: i for t, i, *_ in tests}
    for path, by, _key, at, stack in loads:
        if path not in py:
            continue
        for request in known[py[path]].outward:
            found = {stems[w] for w in wanted(path, [request]) if w in stems}
            late.append((at, sum(bit[q] for q in found) or -1, reach[path]))
        shown = by is not None and stem(path) in want.get(by, ()) or any(stem(path) in lazily((x, q)) for x in stack if x in py for q in known[py[x]].lazy)
        if stack and not shown and not path.endswith("conftest.py"):
            late.append((at, sum(bit[x] for x in set(stack) if x in bit) or -1, reach[path]))
    late.sort()

    session, session_things = ran.get("", none), more.get("", none)
    session_things -= {x for x in session_things if x[0] == "loaded" and x[1].endswith("conftest.py")}  # these count for what is below them
    base = of_functions(session) | loaded(session_things)
    collected: dict[str, list[str]] = {}
    for t in order:
        collected.setdefault(t.split("::")[0], []).append(t)
    for t, what in outcome.items():
        if what == "error" and t not in position:
            collected.setdefault(t.split("::")[0], []).append(t)
    needs = {t: s for t, _, s, _ in tests}
    free = {t for t, _, _, text in tests if text}
    mask, funcs, things = {}, {}, {}
    confs = {p for p in py if p.split("/")[-1] == "conftest.py"}

    @cache
    def per_file(file: str) -> int:
        m = reach.get(file, 0)
        for u in ancestors(file if file in files else file + "/"):
            if u + "conftest.py" in confs:
                m |= reach[u + "conftest.py"]
        return m | base | key_mask("collect|" + file)

    @cache
    def group_of(ks: tuple) -> tuple:
        m = 0
        for k in ks:
            m |= key_mask(k)
        return m, frozenset().union(*(ran.get(k, none) for k in ks)), frozenset().union(*(more.get(k, none) for k in ks))

    for file, ts in collected.items():
        for t in ts:
            m, f, h = group_of(tuple(sorted(needs.get(t, ()))))
            own = "test|" + t
            funcs[t] = ran.get(own, none) | f | ran.get("collect|" + file, none) | ({LOOKS} if t in free or any(k == "open" and not v.endswith(".py") for k, v in more.get(own, none) | h) and any(SOME in known[py[x[0]]].says.get(x[1], ()) for x in ran.get(own, none) | f if x[0] in py) else none)
            mask[t] = with_cached(per_file(file) | m | key_mask(own), funcs[t])
            things[t] = more.get(own, none) | h | more.get("collect|" + file, none) | ({("open", file)} if not file.endswith(".py") else none)
            if t in position and own not in ran and own not in more and outcome.get(t) != "skipped":
                things[t] |= {("child", "nothing was seen to run")}
    seen: dict[int, int] = {}  # files on the stack -> all that was loaded there so far
    k = 0
    for t in sorted(mask, key=lambda t: position.get(t, 1 << 30)):
        while k < len(late) and late[k][0] <= position.get(t, 1 << 30):
            seen[late[k][1]] = seen.get(late[k][1], 0) | late[k][2]
            k += 1
        again = True
        while again:
            old = mask[t]
            for where_, m in seen.items():
                if where_ & mask[t]:
                    mask[t] |= m
            again = mask[t] != old
    return Record(files, bit, outcome, order, mask, funcs, things, parts, kept, position, want, lazy, collected, reach, (session, session_things, base), frozenset(path for path, _, _, at, _ in loads if at >= 0))


# ----------------------------------------------------------------------------- the decision


def settings(files: dict[str, str], trees: Trees) -> str:
    """The parts of the configuration that pytest reads."""
    names = [f for f in ("pytest.ini", ".pytest.ini", "pytest.toml", ".pytest.toml", "pyproject.toml", "tox.ini", "setup.cfg") if f in files]
    texts, out = trees.blobs([files[f] for f in names]), []
    for f in names:
        text = texts[files[f]].decode(errors="replace")
        if f == "pyproject.toml":
            try:
                text = json.dumps(tomllib.loads(text).get("tool", {}).get("pytest"), sort_keys=True, default=str)
            except ValueError:
                pass
        elif f in ("tox.ini", "setup.cfg"):
            text = "".join(re.findall(r"(?ms)^\[(?:tool:)?pytest\].*?(?=^\[|\Z)", text))
        out.append(f + "\0" + text if text not in ("null", "") else "")
    return "\n".join(out)


def loads_of(rec: Record, path: str) -> set[str]:
    """What loading this module can load. Its own packages were begun before it, so importing them again loads nothing."""
    stems = {stem(p): p for p in reversed(rec.bit)}
    out, todo = set(), [path]
    while todo:
        q = todo.pop()
        own = {u.rstrip("/") for u in ancestors(q)}
        more = {stems[w] for w in rec.want[q] - own if w in stems} | {f[0] for f in rec.parts[q][0] if f[0] in rec.bit} | {v for k, v in rec.parts[q][1] if k == "loaded" and v in rec.bit}
        todo += more - out - {q}
        out |= more - {q}
    return out


def affected(rec: Record, merged: dict[str, str], metas: Metas, grain: str, site: str, config: tuple[str, str]) -> tuple[set[str], str]:
    """The tests of ``rec`` whose result does not hold for the tree ``merged``, and why it is all of them if so."""
    everything = set(rec.mask)
    differ = [p for p in rec.files.keys() | merged.keys() if rec.files.get(p) != merged.get(p)]
    if config[0] != config[1]:
        return everything, "pytest's configuration"
    if any(p.endswith(NATIVE) for p in differ):
        return everything, "native code"
    code, data = [p for p in differ if p.endswith(".py")], [p for p in differ if not p.endswith(".py")]
    known = metas.of([s for p in code for s in (rec.files.get(p), merged.get(p)) if s])
    bad, functions = 0, set()
    names_at: dict[str, int] = defaultdict(int)  # name -> files in which it means something else, is new or is gone
    moved_at: dict[str, int] = defaultdict(int)
    here = metas.of([s for p, s in rec.files.items() if p.endswith(".py")])
    classes = defaultdict(list)
    if grain == "function":
        for side in (rec.files, merged):
            table = metas.of([s for p, s in side.items() if p.endswith(".py")])
            for p, s in side.items():
                if p.endswith(".py"):
                    for c, what in table[s].classes.items():
                        classes[c.split(".")[-1]].append(what)
    moved = [p for p in differ if (p in rec.files) != (p in merged)]
    names = {stem(p) for p in moved if p.endswith(".py")}
    for p in moved:
        if p.endswith(".py") and stem(p).split("/")[-1] in _top(site) and (stem(p).count("/") == 0 or stem(p).rsplit("/", 1)[0] in ("src", "lib")):
            return everything, "a file that hides an installed module"
    for p in code:
        old, new = known.get(rec.files.get(p)), known.get(merged.get(p))
        if old and new:
            if old.whole == new.whole:
                continue
            if grain == "file":
                bad |= rec.bit[p]
                continue

            def there(target: tuple, p: str = p) -> bool:
                """Does this import find a name of a module that ``p`` had loaded before, one that does not import ``p``?"""
                level, module, name = target
                found = [q for q in (x + end for x in wanted(p, [(level, module, ())]) for end in (".py", "/__init__.py")) if q in rec.bit and q in merged]
                found = [q for q in found if stem(q).endswith(module.replace(".", "/"))]
                return len(found) == 1 and bool(rec.reach[p] & rec.bit[found[0]]) and p not in loads_of(rec, found[0]) and name in metas.of([merged[found[0]]])[merged[found[0]]].units

            c = compare(old, new, classes, p in rec.collected, there)
            if c.whole:
                bad |= rec.bit[p]
            functions |= {(p, q) for q in c.funcs}
            for n in c.moved | c.turned:
                names_at[n] |= rec.bit[p]
            for n in c.moved:
                moved_at[n] |= rec.bit[p]
        elif old:
            bad |= rec.bit[p]
    if names:
        for p, stems in rec.want.items():
            if stems & names:
                bad |= rec.bit[p]
        functions |= {f for f, stems in rec.lazy.items() if stems & names}
        listed = {n.replace("/", ".") for n in names} | {n.split("/", 1)[1].replace("/", ".") for n in names if n.startswith(("src/", "lib/"))}
        new_names = {("name", n) for n in listed}
    else:
        new_names = set()
    changed = {("open", p) for p in differ} | {("list", p.rpartition("/")[0]) for p in moved} | new_names
    for p in moved:  # a directory that is new or gone is seen by who lists the one above
        up = p.rpartition("/")[0]
        while up:
            up = up.rpartition("/")[0]
            changed.add(("list", up))
    opened = {v for p in (rec.session[1], *(th for _, th in rec.parts.values()), *rec.things.values()) for k, v in p if k == "open"} if data else set()
    gone = {p.rsplit("/", 1)[-1] for p in data if p not in opened}
    if gone:  # a question whether a file exists, or native code that reads it, leaves no trace, but its name has to be written somewhere
        for p, b in rec.bit.items():
            if here[rec.files[p]].strings & gone:
                bad |= b
    always = {("child", v) for v in ("subprocess.Popen", "os.fork", "os.forkpty", "os.posix_spawn", "os.exec", "os.system", "nothing was seen to run")}

    spoiled: set[int] = set()
    metas_of = {p: here[rec.files[p]] for p in rec.bit}
    told: dict[tuple, int] = {}  # function -> files with a changed name that it mentions
    told_early: dict[tuple, int] = {}  # the same, without what tests changed: import work was done before
    named_early: dict[str, int] = {}
    of_name = defaultdict(set)
    around = {LOOKS}
    for p, meta in metas_of.items():
        for q, said in meta.says.items():
            for n in said:
                of_name[n].add((p, q))
            if ANY in said:
                around.add((p, q))
    getters = of_name.get(SOME, set())
    spellers = {p: speller([meta, *filter(None, [known.get(merged.get(p))])]) for p, meta in metas_of.items()}

    @cache
    def spelled_in(name: str) -> int:
        return sum(rec.bit[p] for p, spelled in spellers.items() if spelled(name))

    prefixes = [n for n in of_name if len(n) > 1 and n[-1] == ANY]
    named: set[str] = set()

    def tell(name: str, bits: int, early: bool = True) -> None:
        """``name`` means something else in these files; other names given to it on import do too."""
        todo = [name]
        while todo:
            n = todo.pop()
            for f in of_name.get(n, set()).union(*(of_name[x] for x in prefixes if n.startswith(x[:-1]))):
                told[f] = told.get(f, 0) | bits
                if early:
                    told_early[f] = told_early.get(f, 0) | bits
            if early:
                named_early[n] = named_early.get(n, 0) | bits
            if n not in named or early:
                named.add(n)
                for meta in metas_of.values():
                    todo += [new for old, new in meta.aliases if old == n and not (new in names_at and names_at[new] & bits == bits)]
            names_at[n] |= bits
        for f in around:
            told[f] = told.get(f, 0) | bits
            if early:
                told_early[f] = told_early.get(f, 0) | bits

    for n, bits in list(names_at.items()):
        tell(n, bits)

    def hit(fs, th, m, early: bool = False) -> bool:
        told_, names_ = (told_early, named_early) if early else (told, names_at)
        if not functions.isdisjoint(fs) or not changed.isdisjoint(th) or not always.isdisjoint(th):
            return True
        if not getters.isdisjoint(fs) and any(bits & m and spelled_in(n) & m for n, bits in names_.items()):
            return True
        small, large = (fs, told_) if len(fs) < len(told_) else (told_, fs)
        return any(f in large and told_[f] & m for f in small)

    again = True
    while again:  # module code and cached work that come out differently change what others find
        again = False
        for p, meta in metas_of.items():
            if bad & rec.bit[p]:
                continue
            m = rec.reach[p]
            early = p not in rec.during
            names_ = named_early if early else names_at
            if any(names_[n] & m for n in meta.strong & names_.keys()) or any(moved_at[n] & m for n in meta.every & moved_at.keys()) or hit(*rec.parts[p], m, early):
                bad, again = bad | rec.bit[p], True
        for k, (b, found_as, fs, th, m, early) in enumerate(rec.kept):
            if k not in spoiled and (m & bad or hit(fs, th, m)):
                spoiled.add(k)
                again = True
                if grain == "file":
                    bad |= b
                for n in found_as:
                    tell(n, b, early)
    rec.why = [p for p in rec.bit if bad & rec.bit[p]], [rec.kept[k][1] for k in spoiled]
    session, session_things, session_mask = rec.session
    if differ and (hit(session, session_things, session_mask) or session_mask & bad):
        return everything, "code that runs for the whole session"
    conf = [p.rpartition("/")[0] for p in moved if p.endswith("conftest.py")]
    out = set()
    for t, m in rec.mask.items():
        if m & bad or hit(rec.funcs[t], rec.things[t], m):
            out.add(t)
        elif conf and any(not d or t.startswith(d + "/") for d in conf):
            out.add(t)
    return out, ""


@dataclass
class Plan:
    files: list[str]  # to be collected; every test in them runs that is not carried
    carried: dict[str, tuple[str, str]]  # test -> (outcome, parent)
    why: str = ""


def decide(records: dict[str, Record], merged: dict[str, str], metas: Metas, grain: str, site: str, configs: dict[str, str]) -> Plan:
    carried: dict[str, tuple[str, str]] = {}
    clash, whys, settled = set(), [], set()
    folders = {u.rstrip("/") for p in merged for u in ancestors(p)}

    def there(node: str) -> bool:
        return node in merged or node in folders

    for side, rec in records.items():
        sick, why = affected(rec, merged, metas, grain, site, (configs[side], configs["merge"]))
        whys.append(why)
        for t in rec.mask:
            if t not in sick and there(t.split("::")[0]):
                if t in carried and carried[t][0] != rec.outcome.get(t):
                    clash.add(t)  # the parents disagree although nothing it uses differs: it is not deterministic
                carried.setdefault(t, (rec.outcome.get(t, "none"), side))
        for f, tests in rec.collected.items():
            if rec.files.get(f) == merged.get(f) and there(f) and not any(t in sick for t in tests):
                settled.add(f)
    for t in clash:
        del carried[t]
        settled.discard(t.split("::")[0])
    known = dict.fromkeys(f for rec in records.values() for f in rec.collected)
    looks = [p for p in merged if re.search(r"(^|/)(test_[^/]*|[^/]*_test)\.py$", p) and p not in known and not any(rec.files.get(p) == merged[p] for rec in records.values())]
    return Plan([f for f in [*known, *looks] if there(f) and f not in settled], carried, "; ".join(filter(None, whys)))


# ------------------------------------------------------------------------------------- runs


class Bench:
    def __init__(self, name: str, repo: Path, env: dict, clear: bool):
        self.name, self.env, self.clear, self.git = name, env, clear, Git(repo)
        self.extra: list[str] = []  # files that pytest does not find by itself
        STORE.mkdir(parents=True, exist_ok=True)
        self.trees = Trees(repo)
        self.suite = Suite(name, self.trees, env)
        self.sandbox = Sandbox.select(LIMITS, require_isolation=True)
        self.site = str(next((Path(env["python"]).parent.parent / "lib").glob("python3*")) / "site-packages")
        self.metas = Metas(name, self.trees, _top(self.site))

    def close(self) -> None:
        self.metas.save()
        self.trees.close()

    def run(self, tree: str, mode: str = "plain", plan: Plan | None = None) -> tuple[list, float]:
        """(rows of the probe, seconds of the test process)"""
        with self.trees.box(tree) as box:
            work, tmp = box / "tree", box / "tmp"
            (tmp / "plugin").mkdir()
            (tmp / "plugin" / "m1_probe.py").write_bytes(PROBE.read_bytes())
            blobs = self.trees.files(tree)
            configs = {f: s for f, s in blobs.items() if "/" not in f and f.endswith((".toml", ".ini", ".cfg"))}
            texts = self.trees.blobs(list(configs.values()))
            options = kept_options({f: texts[s].decode(errors="replace") for f, s in configs.items()})
            self.suite._generated(work)
            what = {"mode": mode}
            if plan:
                what |= {"skip": list(plan.carried), "files": plan.files}
            if mode == "record":
                py = {p: s for p, s in blobs.items() if p.endswith(".py")}
                known = self.metas.of(py.values())
                what["caching"] = [(p, q) for p, s in py.items() for q in known[s].keeps]
            (tmp / "m1-plan.json").write_text(json.dumps(what))
            roots = [str(work / d) for d in ("src", "lib") if (work / d).is_dir()] + [str(work), str(tmp / "plugin")]
            python = self.env["python"]
            argv = [python, "-m", "pytest", "-p", "m1_probe", "-p", "no:cacheprovider", "-p", "no:randomly", "-p", "no:xdist", f"--rootdir={work}", "-o", "addopts=",
                    *(["-o", "filterwarnings="] if self.clear else []), "--tb=no", "-q", "--continue-on-collection-errors", *options, *([".", *self.extra] if self.extra else [])]  # fmt: skip
            r = self.sandbox.run(argv, box, reads=tool_grants(python), env={"PYTHONPATH": os.pathsep.join(roots), "CI": "1"})
            rows = []
            for line in (read_untrusted(tmp / "m1-out.jsonl", 1 << 29) or b"").splitlines():
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
        if not any(x[0] == "finished" for x in rows):
            rows.append(["broken", "timeout" if r.timed_out else r.output[-600:]])
        return rows, r.seconds

    def merge(self, a: str, b: str, repeat: int = 3, plain: bool = False, tree: str | None = None) -> dict:
        """All arms on one merge."""
        merged = tree or self.trees.merge(a, b)[0]
        out: dict = {"seconds": {}, "analysis": {}, "arms": {}}
        raw, side = {}, {"a": self.trees.tree(a), "b": self.trees.tree(b)}
        files = {s: self.trees.files(side[s]) for s in "ab"} | {"merge": self.trees.files(merged)}
        self.metas.look(*files.values())
        for s in "ab":
            raw[s], out["seconds"]["record " + s] = self.run(side[s], "record")
            if plain:
                out["seconds"]["plain " + s] = self.run(side[s])[1]
            if raw[s][-1][0] == "broken":
                return {**out, "why": f"parent {s}: {raw[s][-1][1][-300:]}"}
        truth, out["seconds"]["full"] = self.run(merged)
        if truth[-1][0] == "broken":
            return {**out, "why": f"merge: {truth[-1][1][-300:]}"}
        right = {r[1]: r[2] for r in truth if r[0] == "result"}
        start = time.perf_counter()
        records = {s: build(raw[s], files[s], self.metas) for s in "ab"}
        out["analysis"]["preparing the records"] = round(time.perf_counter() - start, 3)
        out["tests"] = dict(Counter(right.values()))
        results = {}
        for grain in ("file", "function") if random.Random(merged).random() < 0.5 else ("function", "file"):
            start = time.perf_counter()
            configs = {k: settings(f, self.trees) for k, f in files.items()}
            plan = decide(records, files["merge"], self.metas, grain, self.site, configs)
            out["analysis"][grain] = round(time.perf_counter() - start, 3)
            rows, seconds = self.run(merged, "select", plan) if plan.files else ([["finished"]], 0.0)
            now = {r[1]: r[2] for r in rows if r[0] == "result"}
            out["seconds"][grain] = seconds
            results[grain] = plan, now
            out["arms"][grain] = {"carried": len(plan.carried), "run": len(now), "all because": plan.why, "broken": rows[-1][1][-300:] if rows[-1][0] == "broken" else ""}
        # Every result that differs from the full suite, judged by two more full runs.
        odd = {t for plan, now in results.values() for t in right.keys() | plan.carried.keys() | now.keys()
               if (plan.carried.get(t) or (now.get(t),))[0] != right.get(t)}  # fmt: skip
        others = [{r[1]: r[2] for r in self.run(merged)[0] if r[0] == "result"} for _ in range(repeat - 1)] if odd else []
        for grain, (plan, now) in results.items():
            wrong, unlike = [], []
            for t in sorted(odd):
                mine = (plan.carried.get(t) or (now.get(t),))[0]
                if mine == right.get(t):
                    continue
                seen = [right.get(t), *(o.get(t) for o in others)]
                item = {"test": t, "ours": mine, "full": seen, "flaky": len(set(seen)) > 1}
                (wrong if t in plan.carried else unlike).append(item | ({"from": plan.carried[t][1]} if t in plan.carried else {}))
            out["arms"][grain] |= {"wrong": wrong, "unlike": unlike}
        failing = [t for t, o in right.items() if o in ("failed", "error")]
        out["conflicts"] = sorted(t for t in failing if all(records[s].outcome.get(t, "passed") == "passed" for s in "ab") and any(records[s].outcome.get(t) == "passed" for s in "ab"))
        for grain, (plan, now) in results.items():
            out["arms"][grain]["conflicts missed"] = [t for t in out["conflicts"] if (plan.carried.get(t) or (now.get(t),))[0] not in ("failed", "error")]
        self.metas.save()
        return out


# -------------------------------------------------------------------------------- the study


def split() -> tuple[list[str], list[str]]:
    names = sorted({p["project"] for p in load("projects") if "head" in p and "drop" not in p})
    dev = random.Random(0).sample(names, 5)
    return dev, [n for n in names if n not in dev]


def bench(name: str) -> Bench:
    row = next(p for p in reversed(load("projects")) if p["project"] == name and "head" in p)
    repo = projects.clone(name, row["url"], row["head"])
    return Bench(name, repo, projects.build_env(name, row["version"], Git(repo)), row.get("filterwarnings_cleared", False))


def study(phase: str, names: list[str], first: int) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"{phase}.jsonl"
    done = {json.loads(x)["sha"] for x in path.read_text().splitlines()} if path.exists() else set()
    for name in names:
        rows = [m for m in load("merges") if m["project"] == name and m["class"] != "unusable"][: first or None]
        lab = bench(name)
        try:
            for k, m in enumerate(rows):
                if m["sha"] in done:
                    continue
                start = time.monotonic()
                try:
                    row = lab.merge(m["a"], m["b"], plain=k < PLAIN_FILES)
                except Exception as e:  # recorded and counted
                    row = {"why": f"error: {type(e).__name__}: {str(e)[:300]}"}
                row = {"project": name, "sha": m["sha"], "class": m["class"], "wall": round(time.monotonic() - start, 1), "load": round(os.getloadavg()[0], 1), **row}
                with path.open("a") as f:
                    f.write(json.dumps(row) + "\n")
                print(name, m["sha"][:8], row.get("why") or (row["seconds"], row["analysis"], {g: (x["carried"], x["run"], x["all because"], len(x["wrong"]), len(x["unlike"])) for g, x in row["arms"].items()}), flush=True)
        finally:
            lab.close()


# ------------------------------------------------------------------------------- the tables


GRAINS = ("file", "function")


def summary(rows: list[dict]) -> dict:
    """Sums over the merges that ran. The analysis (records, comparison, decision) counts as time on the merge."""
    good = [r for r in rows if "why" not in r]
    out: dict = {"merges": len(good), "left out": len(rows) - len(good), "full": sum(r["seconds"]["full"] for r in good), "tests": sum(sum(r["tests"].values()) for r in good)}
    pairs = [(r["seconds"]["plain " + s], r["seconds"]["record " + s]) for r in good for s in "ab" if "plain " + s in r["seconds"]]
    out["recording"] = sum(b for _, b in pairs) / sum(a for a, _ in pairs) if pairs else None
    recorded = sum(r["seconds"]["record " + s] for r in good for s in "ab")
    plain_ = recorded / out["recording"] if pairs else recorded
    for g in GRAINS:
        cost = [r["seconds"][g] + r["analysis"][g] + r["analysis"]["preparing the records"] for r in good]
        arms = [r["arms"][g] for r in good]
        wrong = [w for x in arms for w in x["wrong"]]
        out[g] = {"seconds": sum(cost), "analysis": sum(r["analysis"][g] + r["analysis"]["preparing the records"] for r in good), "carried": sum(x["carried"] for x in arms),
                  "wrong": sum(not w["flaky"] for w in wrong), "wrong, flaky": sum(w["flaky"] for w in wrong), "unlike": sum(not w["flaky"] for x in arms for w in x["unlike"]),
                  "conflicts": sum(len(r["conflicts"]) for r in good), "conflicts missed": sum(len(x["conflicts missed"]) for x in arms),
                  "shares": [c / r["seconds"]["full"] for c, r in zip(cost, good, strict=True)], "nothing carried": sum(not x["carried"] for x in arms),
                  "with the branches": (recorded + sum(cost)) / (plain_ + out["full"]) if good else None}  # fmt: skip
    return out


def interval(by_project: dict[str, list[dict]], value, n: int = 10000) -> tuple[float, float]:
    """95% bootstrap interval, drawing whole projects."""
    rng, names, got = random.Random(0), list(by_project), []
    parts = {p: summary(rows) for p, rows in by_project.items()}
    for _ in range(n):
        got.append(value([parts[p] for p in rng.choices(names, k=len(names))]))
    got.sort()
    return got[int(0.025 * n)], got[int(0.975 * n)]


def table(phase: str) -> dict:
    by_project: dict[str, list[dict]] = defaultdict(list)
    for x in (OUT / f"{phase}.jsonl").read_text().splitlines():
        by_project[(r := json.loads(x))["project"]].append(r)
    median = lambda xs: sorted(xs)[len(xs) // 2] if xs else float("nan")  # noqa: E731
    print("| Project | merges | full, s | file, % | function, % | median file / function, % | recording | carried file / function, % | wrong | conflicts missed |\n|" + "---|" * 10)
    everything = {**dict(sorted(by_project.items())), "all": [r for rows in by_project.values() for r in rows]}
    for name, rows in everything.items():
        t = summary(rows)
        if not t["merges"]:
            print(f"| {name} | 0 (of {len(rows)}) |" + " |" * 8)
            continue
        a, b = t["file"], t["function"]
        print(f"| {name} | {t['merges']}{' of ' + str(len(rows)) if t['left out'] else ''} | {t['full']:.0f} | {100 * a['seconds'] / t['full']:.0f} | {100 * b['seconds'] / t['full']:.0f} "
              f"| {100 * median(a['shares']):.0f} / {100 * median(b['shares']):.0f} | {'' if t['recording'] is None else format(100 * t['recording'] - 100, '+.0f') + '%'} "
              f"| {100 * a['carried'] / t['tests']:.0f} / {100 * b['carried'] / t['tests']:.0f} | {a['wrong']} / {b['wrong']} | {a['conflicts missed']} / {b['conflicts missed']} of {b['conflicts']} |")  # fmt: skip
    share = lambda g: lambda ts: sum(t[g]["seconds"] for t in ts) / sum(t["full"] for t in ts)  # noqa: E731
    less = lambda ts: 1 - sum(t["function"]["seconds"] for t in ts) / sum(t["file"]["seconds"] for t in ts)  # noqa: E731
    total = summary(everything["all"])
    out = {"file": (total["file"]["seconds"] / total["full"], interval(by_project, share("file"))), "function": (total["function"]["seconds"] / total["full"], interval(by_project, share("function"))),
           "function less than file": (1 - total["function"]["seconds"] / total["file"]["seconds"], interval(by_project, less))}  # fmt: skip
    print(json.dumps({**out, "all": {k: ({a: b for a, b in v.items() if a != "shares"} if isinstance(v, dict) else v) for k, v in total.items()}}, indent=1))
    for r in everything["all"]:
        if "why" in r:
            print("left out:", r["project"], r["sha"][:8], r["why"][:200].replace("\n", " "))
        for g, x in r.get("arms", {}).items():
            for w in x["wrong"]:
                print("wrong:", g, r["project"], r["sha"][:8], json.dumps(w))
    return out


def known_conflicts(splits: list[str]) -> None:
    """The detecting test is put on both parents and on the merge, so that its result could be carried."""
    import tempfile

    from helix.bench import cases

    from . import w8_run

    here = Path(__file__).resolve().parents[1]
    cases.ROOT, cases.BLIND, cases.DEV2 = here, here / "cases-blind", here / "cases-dev2"
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / ("conflicts.jsonl" if "blind" in splits else "conflicts-trial.jsonl")
    done = {json.loads(x)["case"] for x in path.read_text().splitlines()} if path.exists() else set()

    def put(name: str, row: dict) -> None:
        with path.open("a") as f:
            f.write(json.dumps({"case": name, **row}) + "\n")
        print(name, row.get("why") or (row["conflicts"], {g: (x["carried"], x["run"], x["conflicts missed"], len(x["wrong"]), len(x["unlike"])) for g, x in row["arms"].items()}), flush=True)

    for split_ in splits:
        for case in cases.load_cases(split_):
            if case.label != "conflict" or case.id in done:
                continue
            with tempfile.TemporaryDirectory(prefix="m1-") as t:
                repo = Path(t).resolve() / "repo"
                shas = cases.build_branches(case, repo)
                if "hidden" in case.graders:
                    for side in "ab":
                        cases.git(repo, "checkout", "-q", side)
                        (repo / case.test_path("hidden")).write_text(case.test_source("hidden"))
                        shas[side] = cases.commit_all(repo, "hidden")
                lab = Bench("case", repo, {"python": sys.executable, "generated": {}}, False)
                lab.metas.path = Path(t) / "metas"
                try:
                    put(case.id, lab.merge(shas["a"], shas["b"]))
                finally:
                    lab.close()
    for name, sha in (("jsonpatch", "30311c16"), ("parsedatetime", "968646f1")) if "blind" in splits else ():
        m = next(x for x in w8_run.load("w8/differences") if x["project"] == name and x["sha"].startswith(sha))
        project = next(x for x in w8_run.load("w8/projects") if x["project"] == name)
        if f"{name} {sha}" in done:
            continue
        repo = projects.clone(name, project["url"], project["head"])
        w8_run.with_tree(repo, m)
        env = w8_run.today_env(name, project["version"], Git(repo))
        mixer, lab = w8_run.Lab(name, repo, env, m["sha"]), Bench(name, repo, env, True)
        mixer.trees.close()
        mixer.trees = lab.trees
        if name == "jsonpatch":
            mixer.extra = frozenset({"tests.py"})
            lab.extra = ["tests.py"]
        try:
            a, b, auto = (mixer.mixed(x, m["sha"]) for x in (m["a"], m["b"], m["automatic"]))
            put(f"{name} {sha}", lab.merge(a, b, tree=auto))
        finally:
            lab.close()


def main() -> None:
    if sys.argv[1] == "conflicts":
        return known_conflicts(sys.argv[2:] or ["heldout", "blind"])
    phase, rest = sys.argv[2], sys.argv[3:]
    first = int(rest[rest.index("--first") + 1]) if "--first" in rest else 0
    names = [x for x in rest if not x.startswith("--") and not x.isdigit()] or split()[phase == "score"]
    if sys.argv[1] == "run":
        study(phase, names, first)
    elif sys.argv[1] == "table":
        table(phase)


if __name__ == "__main__":
    from realmerges import m1  # so that what is kept on disk belongs to one module, however this was started

    m1.main()
