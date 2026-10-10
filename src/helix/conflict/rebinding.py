"""Which definition a name reaches: through base classes, and through imports and star imports of Python modules.

An edit can redirect code it never touches. A new override, a removed override and a module-level definition below an
import of the same name each send existing uses to other code. Module names are read from syntax trees. What cannot be
followed gives None, never a guess.
"""

from __future__ import annotations

import ast
import re
import textwrap
from collections.abc import Callable, Container, Iterable, Mapping

from ..core.models import Edge, EdgeKind
from .effects import _bound, _noise, function

FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)


def ancestors(out: Mapping[str, Iterable[Edge]], cls: str) -> list[str]:
    """Base classes, nearest first. Breadth first: Python's order differs only in rare hierarchies."""
    seen, todo = [], [cls]
    while todo:
        for e in out.get(todo.pop(0), ()):
            if e.kind == EdgeKind.INHERITS and e.dst != cls and e.dst not in seen:
                seen.append(e.dst)
                todo.append(e.dst)
    return seen


def inherited(out: Mapping[str, Iterable[Edge]], nodes: Container[str], cls: str, name: str) -> str | None:
    """The method that ``cls`` has by inheritance if it does not define ``name`` itself."""
    return next((m for c in ancestors(out, cls) if (m := f"{c}.{name}") in nodes), None)


def _parse(source: str) -> ast.Module | None:
    try:
        return ast.parse(textwrap.dedent(source))
    except (SyntaxError, ValueError, RecursionError):
        return None


def decorators(source: str) -> list[str]:
    fn = function(source)
    return [ast.dump(d) for d in fn.decorator_list] if fn else []


def forwards(source: str, language: str, to: Callable[[str], bool]) -> bool:
    """The function only hands its own arguments on, unchanged, to a callee that ``to`` accepts (``super().x``)."""
    if language != "python":
        m = re.search(r"\(([^()]*)\)[^{}]*\{\s*return\s+(super\.\w+)\(([^()]*)\)\s*;?\s*\}\s*$", source)
        return bool(m) and to(m[2]) and [re.split(r"[?:=]", p)[0].strip() for p in m[1].split(",")] == [
            p.strip() for p in m[3].split(",")]
    fn = function(source)
    body = [s for s in fn.body if not _noise(s)] if fn else []
    if len(body) != 1 or not isinstance(body[0], ast.Return):
        return False
    call = body[0].value
    if isinstance(fn, ast.AsyncFunctionDef):
        if not isinstance(call, ast.Await):
            return False
        call = call.value
    if not isinstance(call, ast.Call) or not to(ast.unparse(call.func)):
        return False
    a = fn.args
    own = [p.arg for p in (*a.posonlyargs, *a.args)]
    if isinstance(call.func, ast.Attribute) and ast.unparse(call.func.value) == "super()":
        own = own[1:]
    want = [*own, *([f"*{a.vararg.arg}"] if a.vararg else []), *(f"{p.arg}={p.arg}" for p in a.kwonlyargs),
            *([f"**{a.kwarg.arg}"] if a.kwarg else [])]
    given = [ast.unparse(x) for x in call.args]
    given += [f"{k.arg}={ast.unparse(k.value)}" if k.arg else f"**{ast.unparse(k.value)}" for k in call.keywords]
    return given == want


def module_path(file: str) -> str:
    """``pkg/a`` for ``pkg/a.py`` as for ``pkg/a/__init__.py``; likewise for ``a.ts`` and ``a/index.ts``."""
    return re.sub(r"(/__init__|/index)?\.\w+$", "", file)


def guarded(source: str, names: Container[str]) -> bool:
    """The code is prepared for one of the names to be missing: it is imported or used below ``try``."""
    tree = _parse(source)
    for t in ast.walk(tree) if tree else ():
        if isinstance(t, ast.Try) and any(h.type is None or re.search(
                r"\b(ImportError|ModuleNotFoundError|AttributeError|NameError|Exception|BaseException)\b",
                ast.unparse(h.type)) for h in t.handlers):
            for s in t.body:
                for n in ast.walk(s):
                    if isinstance(n, ast.alias) and (n.asname or n.name) in names or isinstance(
                            n, ast.Name) and n.id in names:
                        return True
    return False


def dynamic(source: str, language: str, name: str, linked: int) -> str:
    """Why objects of a class can have ``name`` although no method of the class is called so. "" if they cannot.

    ``linked``: how many of its base classes are code of the project.
    """
    if language != "python":
        m = re.search(r"\bclass\b[^{]*\bextends\b", source)
        return "it has a base class outside the project" if m and not linked else ""
    node = next((n for n in getattr(_parse(source), "body", ()) if isinstance(n, ast.ClassDef)), None)
    if node is None:
        return "its class could not be read"
    bases = [b for b in node.bases if ast.unparse(b) not in ("object", "ABC", "abc.ABC") and not (
        isinstance(b, ast.Subscript) and ast.unparse(b.value).rpartition(".")[2] in ("Generic", "Protocol"))]
    if len(bases) > linked:
        return "it has a base class outside the project"
    if any(k.arg != "metaclass" or ast.unparse(k.value).rpartition(".")[2] != "ABCMeta" for k in node.keywords):
        return "its class is built by a metaclass"
    if any(ast.unparse(d.func if isinstance(d, ast.Call) else d).rpartition(".")[2] != "dataclass"
           for d in node.decorator_list):
        return "a decorator of its class can add it"
    for n in ast.walk(node):
        if isinstance(n, FUNCTION) and n.name in ("__getattr__", "__getattribute__"):
            return "its class makes up attributes at run time"
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) and n.id == name or isinstance(
                n, ast.Attribute) and isinstance(n.ctx, ast.Store) and n.attr == name or isinstance(
                n, ast.Call) and ast.unparse(n.func) == "setattr":
            return "its class sets attributes itself"
    return ""


def made_otherwise(source: str) -> str:
    """Why calling a class may not take the arguments of its ``__init__``. "" if it does."""
    node = next((n for n in getattr(_parse(source), "body", ()) if isinstance(n, ast.ClassDef)), None)
    if node is None:
        return ""
    if any(k.arg == "metaclass" and ast.unparse(k.value).rpartition(".")[2] != "ABCMeta" for k in node.keywords) or any(
            isinstance(s, FUNCTION) and s.name == "__new__" for s in node.body):
        return "the class controls how it is called"
    if any(ast.unparse(d.func if isinstance(d, ast.Call) else d).rpartition(".")[2] != "dataclass"
           for d in node.decorator_list):
        return "a decorator of the class can change how it is called"
    return ""


class Names:
    """Module-level names of Python files in one state of the tree."""

    def __init__(self, source: Callable[[str], str], imported: Callable[[str], Iterable[str]],
                 vanished: Callable[[str], Iterable[str]] = lambda f: ()):
        # text of a file; project files that a file imports; those of them that no longer exist
        self.source, self.imported, self.vanished = source, imported, vanished
        self.trail: set[str] = set()  # files that were looked at to resolve names
        self.known: dict[str, tuple[list[tuple], list[str] | None]] = {}

    def file(self, path: str) -> tuple[list[tuple], list[str] | None]:
        if path not in self.known:
            tree = _parse(self.source(path))
            found: list[tuple] = []
            public = None
            for s in tree.body if tree else ():
                self._collect(s, found)
                if isinstance(s, ast.Assign) and ast.unparse(s.targets[0]) == "__all__":
                    try:
                        public = [str(x) for x in ast.literal_eval(s.value)]
                    except (ValueError, TypeError):
                        public = None
            self.known[path] = found, public
        return self.known[path]

    def _collect(self, s: ast.stmt, out: list[tuple]) -> None:
        """What a statement binds, in order: (what, local name, module, level, original name)."""
        if isinstance(s, (*FUNCTION, ast.ClassDef)):
            out.append(("def", s.name))
        elif isinstance(s, ast.ImportFrom):
            for a in s.names:
                out.append(("star" if a.name == "*" else "from", a.asname or a.name, s.module or "", s.level, a.name))
        elif isinstance(s, ast.Import):
            for a in s.names:
                out.append(("import", a.asname or a.name, a.name, 0, ""))
        elif isinstance(s, (ast.Assign, ast.AnnAssign)):
            if s.value is not None:
                for t in s.targets if isinstance(s, ast.Assign) else [s.target]:
                    out += [("def", n.id) for n in ast.walk(t) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)]
        else:
            for name in ("body", "handlers", "orelse", "finalbody"):
                for x in getattr(s, name, None) or ():
                    if isinstance(x, ast.ExceptHandler):
                        for y in x.body:
                            self._collect(y, out)
                    elif isinstance(x, ast.stmt):
                        self._collect(x, out)

    def _module(self, path: str, module: str, level: int) -> str | None:
        """The project file behind a module name, among those the engine linked for this file. "" if it is gone."""
        rest = module.replace(".", "/")
        if level:
            base = path.split("/")[:-level]
            stem = "/".join([*base, *([rest] if rest else [])])
        else:
            stem = rest

        def match(files: Iterable[str]) -> list[str]:
            return [f for f in files if f.endswith(".py") and (
                (s := module_path(f)) == stem or not level and s.endswith("/" + stem))]

        hits = match(self.imported(path))
        return hits[0] if len(hits) == 1 else None if hits or not match(self.vanished(path)) else ""

    def _follow(self, path: str, b: tuple, name: str, depth: int) -> str | None:
        _, _, module, level, original = b
        target = self._module(path, module, level)
        if b[0] == "import" or target == "":
            return target or None
        if target is not None:
            if b[0] == "star" and not self._offers(target, name):
                return None
            if found := self.resolve(target, name if b[0] == "star" else original, depth + 1):
                return found
        if b[0] == "from":
            inner = self._module(path, f"{module}.{original}" if module else original, level)
            return inner or (f"{'.' * level}{module}:{original}" if target is None else None)
        return None

    def _offers(self, path: str, name: str) -> bool:
        public = self.file(path)[1]
        return name in public if public is not None else not name.startswith("_")

    def resolve(self, path: str, name: str, depth: int = 0) -> str | None:
        """``file::name`` of the definition, a file for a module, ``module:name`` for code outside the project."""
        if depth > 8:
            return None
        self.trail.add(path)
        for b in reversed(self.file(path)[0]):
            if b[0] == "star":
                if found := self._follow(path, b, name, depth):
                    return found
            elif b[1] == name:
                return f"{path}::{name}" if b[0] == "def" else self._follow(path, b, name, depth)
        return None

    def open(self, path: str) -> bool:
        """The module can have names that are not visible: ``__getattr__``, or a star import of unknown code."""
        return any(b[1] == "__getattr__" if b[0] == "def" else b[0] == "star" and self._module(path, b[2], b[3]) is None
                   for b in self.file(path)[0])

    def used(self, path: str, source: str, only: Container[str] | None = None) -> dict[str, str]:
        """What the names in a piece of code of ``path`` refer to, as written -> definition. ``only``: just these."""
        tree = _parse(source)
        if tree is None:
            return {}
        fn = tree.body[0] if len(tree.body) == 1 and isinstance(tree.body[0], FUNCTION) else None
        inner: list[tuple] = []
        for n in ast.walk(tree) if fn else ():
            if isinstance(n, (ast.Import, ast.ImportFrom)):
                self._collect(n, inner)
        local = {b[1]: b for b in inner}
        a = fn.args if fn else None
        hidden = (_bound(fn) | {p.arg for p in (*a.posonlyargs, *a.args, *a.kwonlyargs, *filter(None, (a.vararg, a.kwarg)))}
                  if fn else set()) - local.keys()

        def look(name: str) -> str | None:
            if name in hidden:
                return None
            return self._follow(path, local[name], name, 0) if name in local else self.resolve(path, name)

        out: dict[str, str] = {}
        for n in ast.walk(tree):
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
                if (only is None or n.id in only) and (to := look(n.id)):
                    out[n.id] = to
            elif isinstance(n, ast.Attribute) and re.fullmatch(r"[\w.]+", text := ast.unparse(n.value)):
                to = look(text) if only is None or f"{text}.{n.attr}" in only else None
                if to and "::" not in to and to.endswith(".py") and (to := self.resolve(to, n.attr)):
                    out[f"{text}.{n.attr}"] = to
        return out


class Merged(Names):
    """Module-level names of the combined code: each file as the side that changed it left it.

    Where both did, what they bind is combined: an entry one side removed is gone, one it added is there.
    """

    def __init__(self, base: Names, ours: Names, theirs: Names, changed: Callable[[str], tuple[bool, bool]],
                 imported: Callable[[str], Iterable[str]], vanished: Callable[[str], Iterable[str]]):
        super().__init__(lambda f: "", imported, vanished)
        self.sides, self.changed = (base, ours, theirs), changed

    def file(self, path: str) -> tuple[list[tuple], list[str] | None]:
        if path not in self.known:
            base, ours, theirs = self.sides
            a, b = self.changed(path)
            if a and b:
                old, (x, public), (y, _) = base.file(path)[0], ours.file(path), theirs.file(path)
                self.known[path] = [e for e in x if e not in old or e in y] + [
                    e for e in y if e not in old and e not in x], public
            else:
                self.known[path] = (ours if a else theirs).file(path)
        return self.known[path]
