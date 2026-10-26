"""Study W4: a generated test is run without the conditions with which it skips itself where the other change is absent.

A guard asks whether something *exists*: ``hasattr``, ``getattr`` with an empty default, ``find_spec``, the existence of a
file named by a constant, a constant name in a listing that takes no arguments (``dir(x)``, ``codes()``,
``signature(f).parameters``, ``module.TABLE``), an import that may fail, or a name, flag or local helper without arguments
that holds such an answer (a helper counts if its ``except`` returns False or None). The test then keeps only the branch for
"it exists". That includes ``if there: ... else: ...``, because such a test also asks which program it is on.

Not touched, because the condition may be what is tested: every comparison of results, calls with arguments, anything
inside an ``assert`` except ``assert not there or ...``, a test that stops when the thing *does* exist, and a branch, or what
follows a skip, that begins with a certain failure (``assert False``, ``raise``, ``pytest.fail``). Conditions of the last kind
and all other early exits stay in the test and are listed in ``left``, so that a person can read them.

The rule reads the source only. It assumes that a feature that is asked for is present with both changes. If one change
removed it, the shortened test breaks and is lost: an error to the disadvantage of the check.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field

_MISSING = {"ImportError", "ModuleNotFoundError", "AttributeError", "NameError", "Exception", "BaseException"}
_FILE = {"exists", "isfile", "isdir", "lexists", "is_file", "is_dir"}


@dataclass
class Unguarded:
    code: str
    removed: list[str] = field(default_factory=list)  # conditions taken out
    left: list[str] = field(default_factory=list)  # conditional early exits that are still there


def _name(node: ast.AST) -> str:
    return node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else ""


def _empty(node: ast.AST | None) -> bool:
    return isinstance(node, ast.Constant) and (node.value is None or node.value is False)


def _exit(s: ast.stmt) -> bool:
    if isinstance(s, ast.Return):
        return s.value is None or isinstance(s.value, ast.Constant)
    if isinstance(s, ast.Raise):
        e = s.exc.func if isinstance(s.exc, ast.Call) else s.exc
        return e is not None and _name(e) == "SkipTest"
    return isinstance(s, ast.Pass) or isinstance(s, ast.Expr) and isinstance(s.value, ast.Call) and _name(s.value.func) in ("skip", "skipTest")


def _exits(body: list[ast.stmt]) -> bool:
    return bool(body) and all(map(_exit, body))


def _fails(body: list[ast.stmt]) -> bool:
    """Begins with a certain failure."""
    if not body:
        return False
    s = body[0]
    return (isinstance(s, ast.Raise) and not _exit(s) or isinstance(s, ast.Assert) and isinstance(s.test, ast.Constant) and not s.test.value
            or isinstance(s, ast.Expr) and isinstance(s.value, ast.Call) and _name(s.value.func) == "fail")  # fmt: skip


def _constant_path(node: ast.AST) -> bool:
    if isinstance(node, ast.Constant):
        return isinstance(node.value, str)
    if isinstance(node, ast.Call) and _name(node.func) in ("Path", "join"):
        return bool(node.args) and all(map(_constant_path, node.args))
    return isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div) and _constant_path(node.left) and _constant_path(node.right)


class _Presence:
    """Whether an expression says that something exists (True), that it does not (False), or neither (None)."""

    def __init__(self, tree: ast.Module):
        self.imported = {(a.asname or a.name).split(".")[0] for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
        self.helpers = {f.name for f in tree.body if isinstance(f, ast.FunctionDef) and not f.name.startswith("test_") and self._helper(f)}
        self.names: dict[str, bool] = {}
        self._scan(tree)

    def _helper(self, f: ast.FunctionDef) -> bool:
        if any((f.args.args, f.args.posonlyargs, f.args.kwonlyargs, f.args.vararg, f.args.kwarg)):
            return False
        self.helpers, self.names = set(), {}
        last = f.body[-1]
        if len(f.body) == 1 and isinstance(last, ast.Return) and last.value is not None:
            return self(last.value) is True
        tries = [s for s in f.body if isinstance(s, ast.Try)]
        return bool(tries) and all(len(h.body) == 1 and isinstance(h.body[0], ast.Return) and (h.body[0].value is None or _empty(h.body[0].value))
                                   for s in tries for h in s.handlers)  # fmt: skip

    def _scan(self, tree: ast.Module) -> None:
        said: dict[str, set[bool | None]] = {}
        settled: set[int] = set()  # assignments that belong to an import that may fail
        for t in ast.walk(tree):
            if isinstance(t, ast.Try) and _optional(t):
                inside = {id(s): s for s in (*t.body, *t.orelse) if isinstance(s, ast.Assign)}
                truths = {_name(x): bool(s.value.value) for s in inside.values() if isinstance(s.value, ast.Constant) for x in s.targets}
                for h in t.handlers:
                    for s in h.body:
                        if isinstance(s, ast.Assign) and isinstance(s.value, ast.Constant):
                            for x in s.targets:
                                n = _name(x)
                                said.setdefault(n, set()).add(True if not s.value.value else False if truths.get(n) is False else None)
                                settled |= {id(s)}
                settled |= set(inside)
        assigns = [s for s in ast.walk(tree) if isinstance(s, ast.Assign)]
        for s in assigns:  # in the order of the text, so that a flag may be made from another flag
            if id(s) in settled:
                continue
            self.names = {n: next(iter(v)) for n, v in said.items() if len(v) == 1 and None not in v}  # type: ignore[misc]
            for x in s.targets:
                for n in ast.walk(x):
                    if isinstance(n, ast.Name):
                        # ``flag = False`` before ``flag = True`` in a try is not followed; the name is then unknown
                        said.setdefault(n.id, set()).add(self(s.value) if n is x else None)
        for n in ast.walk(tree):  # any other way to bind the name makes it unknown
            if isinstance(n, (ast.AugAssign, ast.For, ast.NamedExpr, ast.AnnAssign)) and isinstance(n.target, ast.Name):
                said.setdefault(n.target.id, set()).add(None)
        self.names = {n: next(iter(v)) for n, v in said.items() if len(v) == 1 and None not in v}  # type: ignore[misc]

    def _listing(self, node: ast.AST) -> bool:
        """A table of names that is asked without arguments."""
        if isinstance(node, ast.Call):
            called = _name(node.func)
            if called in ("dir", "vars"):
                return True
            if called in ("list", "set", "sorted", "tuple") and len(node.args) == 1:
                return self._listing(node.args[0])
            return not node.args and not node.keywords
        if isinstance(node, ast.Attribute):
            if node.attr in ("parameters", "args", "__all__", "__dict__", "__dataclass_fields__", "__annotations__"):
                return True
            root = node.value
            while isinstance(root, ast.Attribute):
                root = root.value
            return isinstance(root, ast.Name) and root.id in self.imported
        return False

    def __call__(self, e: ast.AST) -> bool | None:
        if isinstance(e, ast.Name):
            return self.names.get(e.id)
        if isinstance(e, ast.UnaryOp) and isinstance(e.op, ast.Not):
            got = self(e.operand)
            return None if got is None else not got
        if isinstance(e, ast.BoolOp):
            every = {self(v) for v in e.values}
            return every.pop() if len(every) == 1 else None
        if isinstance(e, ast.Compare) and len(e.ops) == 1:
            op, right = e.ops[0], e.comparators[0]
            if isinstance(op, (ast.Is, ast.Eq, ast.IsNot, ast.NotEq)) and _empty(right):
                got = self(e.left)
                return None if got is None else got == isinstance(op, (ast.IsNot, ast.NotEq))
            if isinstance(op, (ast.In, ast.NotIn)) and isinstance(e.left, ast.Constant) and isinstance(e.left.value, str) and self._listing(right):
                return isinstance(op, ast.In)
        if isinstance(e, ast.Call):
            called = _name(e.func)
            if called == "hasattr" or called == "find_spec" or called == "getattr" and len(e.args) == 3 and _empty(e.args[2]):
                return True
            if called in ("callable", "bool") and len(e.args) == 1:
                return self(e.args[0])
            if called in _FILE:
                path = e.args[0] if e.args else e.func.value if isinstance(e.func, ast.Attribute) else None
                return True if path is not None and _constant_path(path) else None
            if isinstance(e.func, ast.Name) and called in self.helpers and not e.args and not e.keywords:
                return True
        return None


def _optional(t: ast.Try) -> bool:
    """``try: import x`` with an ``except`` that skips, notes the absence or imports something else."""
    def plain(s: ast.stmt) -> bool:
        return isinstance(s, (ast.Import, ast.ImportFrom, ast.Pass)) or isinstance(s, ast.Assign) and isinstance(s.value, (ast.Constant, ast.Name, ast.Attribute))

    kinds = [n for h in t.handlers for n in ([None] if h.type is None else h.type.elts if isinstance(h.type, ast.Tuple) else [h.type])]
    looks = any(isinstance(s, (ast.Import, ast.ImportFrom)) or isinstance(s, ast.Assign) and isinstance(s.value, ast.Attribute) for s in t.body)
    return (looks and bool(kinds) and all(k is None or _name(k) in _MISSING for k in kinds) and all(map(plain, t.body))
            and all(_exit(s) or plain(s) for h in t.handlers for s in h.body))  # fmt: skip


class _Cut:
    def __init__(self, presence: _Presence):
        self.presence, self.removed = presence, []

    def block(self, body: list[ast.stmt]) -> list[ast.stmt]:
        out: list[ast.stmt] = []
        for k, s in enumerate(body):
            rest = body[k + 1 :]
            if isinstance(s, ast.If) and (there := self.presence(s.test)) is not None:
                present, absent = (s.body, s.orelse) if there else (s.orelse, s.body)
                expected = _fails(present) or _fails(absent) or _exits(absent) and not present and _fails(rest)
                if not (_exits(present) or expected):
                    self.removed.append(ast.unparse(s.test))
                    out += self.block(present)
                    continue
            if isinstance(s, ast.Try) and _optional(s) and not _fails(s.orelse or rest):
                self.removed.append("try: " + "; ".join(ast.unparse(x) for x in s.body))
                out += self.block([*s.body, *s.orelse, *s.finalbody])
                continue
            for name in ("body", "orelse", "finalbody"):
                inner = getattr(s, name, None)
                if inner and not isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    setattr(s, name, self.block(inner) or [ast.Pass()])
            out.append(self.inline(s))
        return out

    def inline(self, s: ast.stmt) -> ast.stmt:
        cut = self

        class Inline(ast.NodeTransformer):
            def visit_IfExp(self, e: ast.IfExp):
                self.generic_visit(e)
                there = cut.presence(e.test)
                if there is None:
                    return e
                cut.removed.append(ast.unparse(e.test))
                return e.body if there else e.orelse

            def visit_Assert(self, a: ast.Assert):
                self.generic_visit(a)
                if isinstance(a.test, ast.BoolOp) and isinstance(a.test.op, ast.Or):
                    skip = [v for v in a.test.values if cut.presence(v) is False]
                    keep = [v for v in a.test.values if v not in skip]
                    if skip and keep:
                        cut.removed += [ast.unparse(v) for v in skip]
                        a.test = keep[0] if len(keep) == 1 else ast.BoolOp(ast.Or(), keep)
                return a

        return Inline().visit(s)


def _left(f: ast.FunctionDef) -> list[str]:
    out = []
    for n in ast.walk(f):
        if isinstance(n, ast.If) and (_exits(n.body) or _exits(n.orelse)):
            out.append("if " + ast.unparse(n.test))
        if isinstance(n, ast.Try) and any(_exits(h.body) for h in n.handlers):
            out.append("try: " + ast.unparse(n.body[0]).split("\n")[0])
    return out


def unguard(code: str) -> Unguarded:
    """The test without its guards. Unchanged, to the letter, if there are none or it cannot be read."""
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError):
        return Unguarded(code)
    cut = _Cut(_Presence(tree))
    tests = [f for f in tree.body if isinstance(f, ast.FunctionDef) and f.name.startswith("test_")]
    for f in tests:
        f.body = cut.block(f.body) or [ast.Pass()]
    tree.body = cut.block(tree.body)
    left = [x for f in tests for x in _left(f)]
    if not cut.removed:
        return Unguarded(code, [], left)
    return Unguarded(ast.unparse(ast.fix_missing_locations(tree)) + "\n", cut.removed, left)


__all__ = ["Unguarded", "unguard"]
