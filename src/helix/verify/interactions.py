"""Did a passing test run the reader into the changed symbol?

``locate`` turns a suspected pair into something the tracer can watch, or says why that is impossible.

function   The changed symbol is a function. The pair is exercised when its body starts while the reader is on
           the call stack, however many calls lie between. A task that the reader started counts as well.
value      The changed symbol is a module or class level binding. Values leave no trace when read, so the
           tracer watches the bytecode instructions in the reader that load exactly this name. Only names
           that must denote the symbol are watched (``LIMIT``, ``config.LIMIT``, ``Cls.LIMIT``; not ``obj.x``).
class      The changed symbol is a class. Watched are the reader's calls ``Cls(...)``. A reader can also
           depend on a class through instances it is given, so without such a call the answer stays open.

None of this clears a suspicion: in development data, passing tests that ran the reader into the changed symbol
existed for conflicts that were real. An executed interaction is not a checked one: the test may assert nothing
about it, or run it with inputs that do not show the difference.
"""

from __future__ import annotations

import ast
import difflib
from dataclasses import dataclass, field

from .static import StaticChecker, _Module, _tail

_Func = (ast.FunctionDef, ast.AsyncFunctionDef)


@dataclass
class Watch:
    kind: str  # function | value | class
    changed: str
    reader: str
    sites: list[tuple] = field(default_factory=list)  # line, end line, column, end column
    refutable: bool = True  # whether seeing nothing proves that nothing happened
    lines: list[int] = field(default_factory=list)  # lines of a changed function that are new against the base


def changed_lines(checker: StaticChecker, base: str, commit: str, symbol: str) -> list[int]:
    """Lines inside a function of ``commit`` that differ from ``base``. A pure deletion has none."""
    path, _, name = symbol.partition("::")
    sha, old = checker.trees.files(commit).get(path), checker.trees.files(base).get(path)
    if not sha or sha == old:
        return []
    blobs = checker.trees.blobs([s for s in (sha, old) if s])
    now, before = blobs[sha].splitlines(), blobs[old].splitlines() if old else []
    try:
        node = _find(ast.parse(blobs[sha]), name)
    except (SyntaxError, ValueError, RecursionError):
        return []
    if not isinstance(node, _Func):
        return []
    inside = range(node.lineno, (node.end_lineno or node.lineno) + 1)
    blocks = difflib.SequenceMatcher(None, before, now, autojunk=False).get_opcodes()
    return [n for tag, _, _, i, j in blocks if tag != "equal" for n in range(i + 1, j + 1) if n in inside]


def _find(tree: ast.AST, qualname: str) -> ast.AST | None:
    """The definition with this name; None if there is none or more than one."""
    node = tree
    for part in qualname.split("."):
        found: list[ast.AST] = []
        todo = list(ast.iter_child_nodes(node))
        while todo:
            n = todo.pop()
            if isinstance(n, (*_Func, ast.ClassDef)):
                if n.name == part:
                    found.append(n)
                continue  # names inside belong to an inner scope
            if isinstance(n, ast.Assign | ast.AnnAssign | ast.AugAssign):
                targets = n.targets if isinstance(n, ast.Assign) else [n.target]
                if any(isinstance(x, ast.Name) and x.id == part for t in targets for x in ast.walk(t)):
                    found.append(n)
            todo += ast.iter_child_nodes(n)
        functions = [f for f in found if isinstance(f, _Func)]
        if not found or (len(found) > 1 and len(functions) != len(found)):
            return None
        node = found[-1]
    return node


class Locator:
    def __init__(self, checker: StaticChecker, commit: str):
        self.checker = checker
        self.tree, self.index = checker.open(commit)

    def _load(self, path: str) -> _Module | None:
        mod = self.checker._load(path, self.tree) if path in self.tree else None
        return mod if isinstance(mod, _Module) else None

    def _origin(self, mod: _Module, name: str, depth: int = 6) -> tuple[str, str | None] | None:
        """(path, name) that a global name denotes, (path, None) for a module, through re-exports."""
        if not depth:
            return None
        if name in mod.defs:
            return (mod.path, name) if name not in mod.imports else None
        if name not in mod.imports:
            return None
        level, source, original = mod.imports[name]
        if original:
            joined = f"{source}.{original}" if source else original
            as_module = self.checker._module(mod.path, level, joined, self.index)
            home = self.checker._module(mod.path, level, source, self.index)
            target = self._load(self.index[home]) if home else None
            if target and target is not mod and original in target.names:  # "from . import x" names a submodule
                return self._origin(target, original, depth - 1)
            return (self.index[as_module], None) if as_module else None
        found = self.checker._module(mod.path, level, source, self.index)
        return (self.index[found], None) if found else None

    def _denoted(self, mod: _Module, node: ast.AST, local: frozenset[str]) -> tuple[str, str | None] | None:
        if isinstance(node, ast.Name):
            return None if node.id in local else self._origin(mod, node.id)
        if isinstance(node, ast.Attribute):
            owner = self._denoted(mod, node.value, local)
            if owner is None:
                return None
            path, name = owner
            if name is not None:
                return path, f"{name}.{node.attr}"
            target = self._load(path)
            return self._origin(target, node.attr) if target else None
        return None

    def locate(self, changed: str, reader: str) -> Watch | None:
        (cpath, _, cname), (rpath, _, rname) = changed.partition("::"), reader.partition("::")
        cmod, rmod = self._load(cpath), self._load(rpath)
        if not cmod or not rmod or not cname or not rname:
            return None
        target, body = _find(cmod.tree, cname), _find(rmod.tree, rname)
        if target is None or not isinstance(body, (*_Func, ast.ClassDef)):
            return None
        if isinstance(target, _Func):
            # A cache can answer for the function without running it.
            cached = any("cache" in _tail(d).lower() or "memo" in _tail(d).lower() for d in target.decorator_list)
            return Watch("function", changed, reader, refutable=not cached)
        is_class = isinstance(target, ast.ClassDef)
        sites, vague = [], is_class
        last = cname.rsplit(".", 1)[-1]

        def visit(node, local: frozenset[str]) -> None:
            nonlocal vague
            if isinstance(node, (*_Func, ast.Lambda)):
                a = node.args
                bound = {x.arg for x in [*a.posonlyargs, *a.args, *a.kwonlyargs, a.vararg, a.kwarg] if x}
                shared = {n for x in ast.walk(node) if isinstance(x, ast.Global) for n in x.names}
                for x in ast.walk(node):
                    if isinstance(x, ast.Name) and not isinstance(x.ctx, ast.Load):
                        bound.add(x.id)
                    elif isinstance(x, (*_Func, ast.ClassDef)) and x is not node:
                        bound.add(x.name)
                    elif isinstance(x, ast.Import | ast.ImportFrom):
                        bound |= {(n.asname or n.name).split(".")[0] for n in x.names}
                    elif isinstance(x, ast.ExceptHandler) and x.name:
                        bound.add(x.name)
                local = local | (bound - shared)
            use = node.func if is_class and isinstance(node, ast.Call) else None if is_class else node
            if isinstance(use, ast.Name | ast.Attribute) and isinstance(use.ctx, ast.Load):
                if self._denoted(rmod, use, local) == (cpath, cname):
                    sites.append((node.lineno, node.end_lineno, node.col_offset, node.end_col_offset))
                elif (use.id if isinstance(use, ast.Name) else use.attr) == last:
                    vague = True  # may or may not be the symbol
            for child in ast.iter_child_nodes(node):
                visit(child, local)

        visit(body, frozenset())
        if not sites:
            return None
        return Watch("class" if is_class else "value", changed, reader, sites, refutable=not vague)
