"""What an edit of a Python function does: to its callers, and to another edit of the same function.

Both questions are answered from the statements that changed, never from the fact that something changed.

``behaviour(old, new)`` asks what a caller can notice: another return value, other exceptions, other effects.
Parameters the caller cannot know about take their defaults first, so ``f(a, b="")`` is compared with ``f(a)``
as ``f(a, "")``. What only adds (a further constructor argument for a new field, a further selected column,
a log line) leaves the caller's part intact.

``interaction(base, a, b)`` asks whether two edits of one function meet: the same statement, a variable one
sets and the other uses, an early exit in front of the other's code, effects on one object.

The analysis is syntactic and flow-insensitive inside a function. "No interaction found" lowers a suspicion;
it is not a proof. Both functions return None when the source cannot be read as one Python function.
"""

from __future__ import annotations

import ast
import copy
import re
import textwrap
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from . import sqltext

FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)
SCOPE = (*FUNCTION, ast.ClassDef, ast.Lambda)
MUTATORS = {"append", "add", "update", "pop", "remove", "extend", "insert", "clear", "discard", "setdefault", "sort",
            "popitem", "reverse", "appendleft", "popleft"}
QUIET = {"logger", "logging", "log", "_logger", "LOG", "LOGGER", "warnings"}
Path = tuple[tuple[int, str], ...]


@dataclass
class Change:
    """Statements ``old`` became ``new``; ``path`` and ``at`` say where in the old body."""

    old: list[ast.stmt]
    new: list[ast.stmt]
    path: Path
    at: tuple[int, int]


@dataclass
class Facts:
    reads: set[str] = field(default_factory=set)
    writes: set[str] = field(default_factory=set)
    calls: set[str] = field(default_factory=set)  # objects that effectful calls act on
    returns: bool = False
    raises: bool = False
    jumps: bool = False


@dataclass
class Behaviour:
    returns: bool = False  # the value handed back may differ
    raised: list[str] = field(default_factory=list)  # exceptions that were not raised before
    unraised: list[str] = field(default_factory=list)
    none_gone: bool = False  # it could return None and no longer does
    none_new: bool = False
    effects: bool = False  # it acts differently on objects outside the function
    grew: bool = False  # a returned mapping has more keys
    kinds: tuple[str, str] | None = None  # the kinds of value returned before and after, when both are clear

    @property
    def same_kind(self) -> bool | None:
        """Only the content of the result can differ, not what kind of thing it is. None: cannot be told."""
        return None if self.kinds is None else self.kinds[0] == self.kinds[1]

    @property
    def intact(self) -> bool:
        return not (self.returns or self.raised or self.unraised or self.effects or self.grew)


# ------------------------------------------------------------------ reading a function


def function(source: str) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    try:
        tree = ast.parse(textwrap.dedent(source))
    except (SyntaxError, ValueError, RecursionError):
        return None
    return tree.body[0] if len(tree.body) == 1 and isinstance(tree.body[0], FUNCTION) else None


def _params(fn) -> dict[str, ast.expr | None]:
    a = fn.args
    pos = [*a.posonlyargs, *a.args]
    out = dict(zip([p.arg for p in pos], [None] * (len(pos) - len(a.defaults)) + list(a.defaults), strict=True))
    out |= dict(zip([p.arg for p in a.kwonlyargs], a.kw_defaults, strict=True))
    return out | {p.arg: None for p in (a.vararg, a.kwarg) if p}


def _walk(node: ast.AST):
    """Everything executed as part of ``node``; bodies of nested functions run later or not at all."""
    yield node
    for c in ast.iter_child_nodes(node):
        if not isinstance(c, (*FUNCTION, ast.ClassDef)):
            yield from _walk(c)


def _noise(s: ast.stmt) -> bool:
    if isinstance(s, ast.Pass) or (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant)):
        return True
    if isinstance(s, ast.Expr) and isinstance(s.value, ast.Call):
        f = s.value.func
        while isinstance(f, ast.Attribute):
            f = f.value
        return isinstance(f, ast.Name) and f.id in QUIET | {"print"}
    return False


class _Plain(ast.NodeTransformer):
    """Annotations, docstrings and log lines do not change what a function does."""

    def visit_AnnAssign(self, n):
        self.generic_visit(n)
        if n.value is None:
            return ast.Pass()
        return ast.Assign(targets=[n.target], value=n.value, lineno=n.lineno, col_offset=0)

    def generic_visit(self, n):
        super().generic_visit(n)
        for name in ("body", "orelse", "finalbody"):
            body = getattr(n, name, None)
            if isinstance(body, list):
                kept = [s for s in body if not _noise(s)]
                setattr(n, name, kept or ([ast.Pass()] if name == "body" else []))
        return n


class _Given(ast.NodeTransformer):
    """Put known constants in place of names and drop the branches that can then not run."""

    def __init__(self, values: dict[str, ast.expr]):
        self.values = values

    def visit_Name(self, n):
        return copy.deepcopy(self.values[n.id]) if isinstance(n.ctx, ast.Load) and n.id in self.values else n

    def visit_UnaryOp(self, n):
        self.generic_visit(n)
        if isinstance(n.op, ast.Not) and isinstance(n.operand, ast.Constant):
            return ast.Constant(not n.operand.value)
        return n

    def visit_Compare(self, n):
        self.generic_visit(n)
        if len(n.ops) == 1 and isinstance(n.left, ast.Constant) and isinstance(n.comparators[0], ast.Constant):
            x, y, op = n.left.value, n.comparators[0].value, n.ops[0]
            if isinstance(op, (ast.Is, ast.Eq)) and (y is None or type(x) is type(y)):
                return ast.Constant(x is None if y is None else x == y)
            if isinstance(op, (ast.IsNot, ast.NotEq)) and (y is None or type(x) is type(y)):
                return ast.Constant(x is not None if y is None else x != y)
        return n

    def visit_BoolOp(self, n):
        self.generic_visit(n)
        stop = isinstance(n.op, ast.Or)
        values = []
        for i, v in enumerate(n.values):
            if isinstance(v, ast.Constant):
                if bool(v.value) == stop:
                    values.append(v)
                    break
                if i < len(n.values) - 1:
                    continue
            values.append(v)
        if len(values) == 1:
            return values[0]
        n.values = values
        return n

    def visit_IfExp(self, n):
        self.generic_visit(n)
        return (n.body if n.test.value else n.orelse) if isinstance(n.test, ast.Constant) else n

    def visit_If(self, n):
        self.generic_visit(n)
        if isinstance(n.test, ast.Constant):
            return (n.body if n.test.value else n.orelse) or ast.Pass()
        return n


def _bound(fn) -> set[str]:
    return {n.id for n in _walk_body(fn) if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load)}


def _walk_body(fn):
    for s in fn.body:
        yield from _walk(s)


def _dump(n: ast.AST) -> str:
    return ast.dump(n)


# ------------------------------------------------------------------ comparing


def _extends(old: ast.AST, new: ast.AST, grew: frozenset[str], sql: bool = False) -> bool:
    """``new`` is ``old`` plus something nobody who knew ``old`` can miss."""
    if type(old) is not type(new):
        return False
    if _dump(old) == _dump(new):
        return True
    if isinstance(old, ast.Constant):
        return isinstance(old.value, str) and isinstance(new.value, str) and sqltext.extends(old.value, new.value)
    if isinstance(old, ast.Call):
        if not _extends(old.func, new.func, grew):
            return False
        name = old.func.id if isinstance(old.func, ast.Name) else getattr(old.func, "attr", "")
        kw_old, kw_new = ({k.arg: k.value for k in c.keywords} for c in (old, new))
        more = len(new.args) - len(old.args) + len(kw_new.keys() - kw_old.keys())
        if more and name not in grew or len(new.args) < len(old.args) or kw_old.keys() - kw_new.keys():
            return False
        sql = bool(old.args) and isinstance(old.args[0], ast.Constant) and _dump(old.args[0]) != _dump(new.args[0])
        return all(_extends(x, y, grew, sql) for x, y in zip(old.args, new.args, strict=False)) and all(
            _extends(v, kw_new[k], grew) for k, v in kw_old.items())
    if isinstance(old, ast.Dict):
        x, y = ({_dump(k): v for k, v in zip(d.keys, d.values, strict=True) if k} for d in (old, new))
        return len(x) == len(old.keys) and len(y) == len(new.keys) and all(
            k in y and _extends(v, y[k], grew) for k, v in x.items())
    if sql and isinstance(old, (ast.Tuple, ast.List)):  # the values bound to a statement that names more columns
        rest = iter([_dump(e) for e in new.elts])
        return all(_dump(e) in rest for e in old.elts)
    for name in old._fields:
        x, y = getattr(old, name, None), getattr(new, name, None)
        xs, ys = (v if isinstance(v, list) else [v] for v in (x, y))
        if len(xs) != len(ys):
            return False
        for p, q in zip(xs, ys, strict=True):
            if isinstance(p, ast.AST) and isinstance(q, ast.AST):
                if not _extends(p, q, grew):
                    return False
            elif p != q:
                return False
    return True


def _header(s: ast.stmt) -> str | None:
    """A compound statement without its blocks, or None for a simple one."""
    if isinstance(s, (ast.If, ast.While)):
        return type(s).__name__ + _dump(s.test)
    if isinstance(s, (ast.For, ast.AsyncFor)):
        return type(s).__name__ + _dump(s.target) + _dump(s.iter)
    if isinstance(s, (ast.With, ast.AsyncWith)):
        return type(s).__name__ + "".join(map(_dump, s.items))
    if isinstance(s, ast.Try):
        return "Try" + "".join(map(_dump, s.handlers))
    return None


def _diff(old: list[ast.stmt], new: list[ast.stmt], grew: frozenset[str], path: Path = ()) -> list[Change]:
    out: list[Change] = []

    def pair(i: int, x: ast.stmt, y: ast.stmt) -> bool:
        if _extends(x, y, grew):
            return True
        if (h := _header(x)) is None or h != _header(y):
            return False
        for name in ("body", "orelse", "finalbody"):
            out.extend(_diff(getattr(x, name, []), getattr(y, name, []), grew, (*path, (i, name))))
        return True

    match = SequenceMatcher(None, [_dump(s) for s in old], [_dump(s) for s in new], autojunk=False)
    for tag, i, i2, j, j2 in match.get_opcodes():
        if tag == "equal":
            continue
        # Peel off statements that correspond at either end of the block.
        while i < i2 and j < j2 and pair(i, old[i], new[j]):
            i, j = i + 1, j + 1
        while i < i2 and j < j2 and pair(i2 - 1, old[i2 - 1], new[j2 - 1]):
            i2, j2 = i2 - 1, j2 - 1
        while i < i2 and j < j2 and i2 - i == j2 - j:
            out.append(Change([old[i]], [new[j]], path, (i, i + 1)))
            i, j = i + 1, j + 1
        if i < i2 or j < j2:
            out.append(Change(old[i:i2], new[j:j2], path, (i, i2)))
    return out


# ------------------------------------------------------------------ locations


def _location(n: ast.expr) -> str:
    """``x``, ``x.a``, ``x['k']``; a computed key stands for the whole container."""
    if isinstance(n, ast.Name):
        return n.id
    if isinstance(n, ast.Attribute):
        base = _location(n.value)
        return f"{base}.{n.attr}" if base else ""
    if isinstance(n, ast.Subscript):
        base = _location(n.value)
        return f"{base}[{n.slice.value!r}]" if base and isinstance(n.slice, ast.Constant) else base
    return ""


def _meet(a: str, b: str) -> bool:
    return a == b or a.startswith((b + ".", b + "[")) or b.startswith((a + ".", a + "["))


def _root(loc: str) -> str:
    return loc.replace("[", ".").split(".")[0]


def facts(stmts: list[ast.stmt]) -> Facts:
    f = Facts()

    def visit(n: ast.AST) -> None:
        if isinstance(n, SCOPE):
            f.reads.update(x.id for x in ast.walk(n) if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Load))
            if hasattr(n, "name"):
                f.writes.add(n.name)
            return
        if isinstance(n, (ast.Return, ast.Yield, ast.YieldFrom)):
            f.returns = True
        elif isinstance(n, ast.Raise):
            f.raises = True
        elif isinstance(n, (ast.Break, ast.Continue)):
            f.jumps = True
        elif isinstance(n, ast.AugAssign) and (loc := _location(n.target)):
            f.reads.add(loc)
        if isinstance(n, ast.Expr) and isinstance(n.value, ast.Call):
            c = n.value
            owner = _location(c.func.value) if isinstance(c.func, ast.Attribute) else ""
            if not (owner and c.func.attr in MUTATORS):
                f.calls |= {x for x in (owner, *map(_location, c.args)) if x} or {_location(c.func) or "?"}
        if isinstance(n, ast.Compare) and len(n.ops) == 1 and isinstance(n.ops[0], (ast.In, ast.NotIn)) and isinstance(
                n.left, ast.Constant) and (loc := _location(n.comparators[0])):
            f.reads.add(f"{loc}[{n.left.value!r}]")
            return
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute):
            owner = _location(n.func.value)
            if owner and n.func.attr in ("get", "setdefault", "pop") and n.args and isinstance(n.args[0], ast.Constant):
                owner = f"{owner}[{n.args[0].value!r}]"  # one key, not the whole container
            if owner == "self":
                f.reads.add(f"self.{n.func.attr}")  # what the method does in turn is not followed
            elif owner:
                (f.writes if n.func.attr in MUTATORS else f.reads).add(owner)
            else:
                visit(n.func.value)
            for a in (*n.args, *n.keywords):
                visit(a)
            return
        if isinstance(n, (ast.Name, ast.Attribute, ast.Subscript)) and (loc := _location(n)):
            (f.reads if isinstance(n.ctx, ast.Load) else f.writes).add(loc)
            if isinstance(n, ast.Subscript):
                visit(n.slice)
            return
        for c in ast.iter_child_nodes(n):
            visit(c)

    for s in stmts:
        visit(s)
    return f


def _simple(stmts: list[ast.stmt]):
    """Every statement with the condition it runs under counted among its reads."""
    for s in stmts:
        blocks = [getattr(s, b, []) for b in ("body", "orelse", "finalbody")] if not isinstance(s, SCOPE) else []
        if any(blocks):
            head = copy.copy(s)
            for b in ("body", "orelse", "finalbody"):
                if hasattr(s, b):
                    setattr(head, b, [])
            h = facts([head])
            yield h
            inner = [*(x for b in blocks for x in _simple(b)),
                     *(x for hd in getattr(s, "handlers", []) for x in _simple(hd.body)),
                     *(x for c in getattr(s, "cases", []) for x in _simple(c.body))]
            for x in inner:
                x.reads |= h.reads
                yield x
        else:
            yield facts([s])


def _tainted(fn, start: set[str]) -> tuple[set[str], bool]:
    """Locations that depend on ``start``, and whether the returned value does."""
    marked, returned, steps = set(start), False, list(_simple(fn.body))
    changed = bool(marked)
    while changed:
        changed = False
        for f in steps:
            if any(_meet(r, m) for r in f.reads for m in marked):
                returned = returned or f.returns
                if new := f.writes - marked:
                    marked |= new
                    changed = True
    return marked, returned


# ------------------------------------------------------------------ what a caller notices


def _exits(fn) -> tuple[set[str], bool]:
    """Exceptions raised, and whether None can come back although other values do."""
    raised, some, none = set(), False, False
    for n in _walk_body(fn):
        if isinstance(n, ast.Raise) and n.exc is not None:
            e = n.exc.func if isinstance(n.exc, ast.Call) else n.exc
            raised.add(_location(e).rpartition(".")[2])
        elif isinstance(n, ast.Return):
            empty = n.value is None or (isinstance(n.value, ast.Constant) and n.value.value is None)
            none, some = none or empty, some or not empty
    return raised - {""}, some and none


def behaviour(old: str, new: str, grew: frozenset[str] = frozenset(),
              classes: dict[str, str] | None = None) -> Behaviour | None:
    """What callers written for ``old`` can notice about ``new``. ``grew``: classes that gained fields.

    ``classes`` gives the builtin kind behind a class of the project (``{"Point": "tuple"}`` for a named tuple).
    """
    a, b = function(old), function(new)
    if a is None or b is None:
        return None
    was, now = _params(a), _params(b)
    bound = _bound(b)
    given = {p: d for p, d in now.items() if p not in was and isinstance(d, ast.Constant) and p not in bound}
    # A default that changed for a parameter both have is reported from the call sites.
    a, b = _Plain().visit(a), _Plain().visit(b)
    if given:
        b = _Plain().visit(_Given(given).visit(b))
    changes = _diff(a.body, b.body, grew)
    out = Behaviour(grew=any(_dump(d) not in {_dump(x) for x in _returned(a)} for d in _returned(b)
                             if isinstance(d, ast.Dict)) if not changes else False)
    if not changes:
        return out
    (ra, na), (rb, nb) = _exits(a), _exits(b)
    out.raised, out.unraised = sorted(rb - ra), sorted(ra - rb)
    out.none_gone, out.none_new = na and not nb, nb and not na
    out.kinds = _clear(result_kinds(a, classes), result_kinds(b, classes))
    params = _params(a).keys() | {"self", "cls"}
    outside = {n for x in _walk_body(b) if isinstance(x, (ast.Global, ast.Nonlocal)) for n in x.names}
    for fn, side in ((a, "old"), (b, "new")):
        f = facts([s for c in changes for s in getattr(c, side)])
        out.returns = out.returns or f.returns or f.jumps or _tainted(fn, f.writes)[1]
        out.effects = out.effects or bool(f.calls) or any(
            _root(x) in outside or (_root(x) in params and x != _root(x)) for x in f.writes)
    return out


def _clear(x: set[str], y: set[str]) -> tuple[str, str] | None:
    x, y = x - {"None"}, y - {"None"}
    if not x or not y or "" in x | y:
        return None
    return ("|".join(sorted(x)), "|".join(sorted(x if y <= x else y)))


_CALLED = {"int": "number", "float": "number", "len": "number", "sum": "number", "round": "number", "abs": "number",
           "str": "str", "repr": "str", "format": "str", "sorted": "list", "list": "list", "dict": "dict", "set": "set",
           "frozenset": "set", "tuple": "tuple", "bool": "bool", "any": "bool", "all": "bool", "isinstance": "bool"}
_METHOD = {**dict.fromkeys(("join", "strip", "lstrip", "rstrip", "lower", "upper", "title", "decode", "zfill"), "str"),
           **dict.fromkeys(("split", "splitlines", "readlines", "fetchall"), "list"),
           **dict.fromkeys(("startswith", "endswith"), "bool")}
_LIBRARY = {"timedelta", "datetime", "date", "Decimal", "Path", "Fraction", "UUID", "OrderedDict", "deque", "Counter"}


def _kinds(e: ast.expr | None, env: dict[str, list[ast.expr]], classes: dict[str, str], depth: int = 6) -> set[str]:
    """What kinds of value an expression can have; ``""`` among them when that is not clear."""
    if e is None:
        return {"None"}
    if depth == 0:
        return {""}

    def sub(x):
        return _kinds(x, env, classes, depth - 1)

    if isinstance(e, ast.Constant):
        v = e.value
        return {"None" if v is None else "bool" if isinstance(v, bool) else "number"
                if isinstance(v, (int, float)) else type(v).__name__}
    for types, kind in (((ast.List, ast.ListComp), "list"), (ast.Tuple, "tuple"), ((ast.Dict, ast.DictComp), "dict"),
                        ((ast.Set, ast.SetComp), "set"), (ast.GeneratorExp, "generator"), (ast.JoinedStr, "str"),
                        (ast.Compare, "bool")):
        if isinstance(e, types):
            return {kind}
    if isinstance(e, ast.UnaryOp):
        return {"bool"} if isinstance(e.op, ast.Not) else sub(e.operand)
    if isinstance(e, ast.IfExp):
        return sub(e.body) | sub(e.orelse)
    if isinstance(e, ast.BinOp):
        sides = sub(e.left) | sub(e.right)
        return next(({k} for k in ("str", "list", "tuple", "number") if k in sides), {""})
    if isinstance(e, ast.Name):
        return set().union(*(sub(v) for v in env[e.id])) if env.get(e.id) else {""}
    if isinstance(e, ast.Call):
        name = e.func.id if isinstance(e.func, ast.Name) else getattr(e.func, "attr", "")
        if name in classes:
            return {classes[name] or name}
        if name in _LIBRARY:
            return {name}
        if isinstance(e.func, ast.Name):
            return {_CALLED.get(name, "")}
        if not isinstance(e.func, ast.Attribute):
            return {""}  # the result of a call, a subscript, a lambda, ...: whatever that is, it is called
        if isinstance(e.func.value, ast.Name) and e.func.value.id == "math":
            return {"number"}
        return {_METHOD.get(name, "")}
    return {""}


def _environment(fn) -> dict[str, list[ast.expr]]:
    """Every value a local name is given; a name bound in a way not followed here maps to nothing."""
    env: dict[str, list[ast.expr]] = {}
    plain: set[int] = set()
    for n in _walk_body(fn):
        if isinstance(n, ast.Assign):
            for t in n.targets:
                if isinstance(t, ast.Name):
                    env.setdefault(t.id, []).append(n.value)
                    plain.add(id(t))
        elif isinstance(n, ast.AugAssign) and isinstance(n.target, ast.Name):
            plain.add(id(n.target))
    for n in _walk_body(fn):
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) and id(n) not in plain:
            env[n.id] = []
    defaults = {p: d for p, d in _params(fn).items() if d is not None}
    for p in _params(fn):
        env[p] = [*env.get(p, []), defaults[p]] if p in defaults and not (
            isinstance(defaults[p], ast.Constant) and defaults[p].value is None) else []
    return env


def result_kinds(fn, classes: dict[str, str] | None = None) -> set[str]:
    if any(isinstance(n, (ast.Yield, ast.YieldFrom)) for n in _walk_body(fn)):
        return {"generator"}
    env = _environment(fn)
    return set().union(*(_kinds(e, env, classes or {}) for e in _returned(fn)))


def member_kinds(source: str, classes: dict[str, str] | None = None) -> dict[str, set[str]]:
    """What a method puts into ``self.x``."""
    fn, out = function(source), {}
    if fn is None:
        return out
    env = _environment(fn)
    for n in _walk_body(fn):
        if isinstance(n, ast.Assign):
            for t in n.targets:
                if isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id == "self":
                    out.setdefault(t.attr, set()).update(_kinds(n.value, env, classes or {}))
    return out


def class_kind(source: str) -> tuple[str, bool]:
    """(builtin kind a class behaves as, whether its members can not be assigned)."""
    node = None
    head = re.match(r"(?:.*\n)*?[ \t]*class\b(?:.*\n)*?.*:[ \t]*\n", source)
    # The decorators and the class line are enough and far quicker to parse. If they do not stand alone, all is read.
    for text in ([textwrap.dedent(head[0]) + "    pass\n"] if head else []) + [source]:
        try:
            node = next((n for n in ast.parse(textwrap.dedent(text)).body if isinstance(n, ast.ClassDef)), None)
        except (SyntaxError, ValueError, RecursionError):
            continue
        if node is not None:
            break
    if node is None:
        return "", False
    bases = {ast.unparse(b).rpartition(".")[2] for b in node.bases}
    if "NamedTuple" in bases:
        return "tuple", True
    frozen = any(isinstance(d, ast.Call) and any(k.arg == "frozen" and isinstance(k.value, ast.Constant)
                                                 and k.value.value is True for k in d.keywords)
                 for d in node.decorator_list)
    kind = next((k for b, k in (("str", "str"), ("StrEnum", "str"), ("int", "number"), ("IntEnum", "number"),
                                ("float", "number"), ("tuple", "tuple"), ("list", "list"), ("dict", "dict"))
                 if b in bases), "")
    return kind, frozen


def adapted(old: str, new: str, name: str) -> bool:
    """The code around an unchanged call of ``name`` was rewritten: its author had to follow a change of ``name``."""
    a, b = function(old), function(new)
    if a is None or b is None:
        return False

    def calls(stmts):
        return {_dump(n) for s in stmts for n in ast.walk(s) if isinstance(n, ast.Call)
                and name == (n.func.id if isinstance(n.func, ast.Name) else getattr(n.func, "attr", ""))}

    a, b = _Plain().visit(a), _Plain().visit(b)
    return any(calls(c.old) & calls(c.new) for c in _diff(a.body, b.body, frozenset()))


def claims(source: str) -> dict[tuple[str, str], tuple[str, int]]:
    """Names a module registers when it is loaded: (registrar, name) -> (function or "", line).

    ``@register("short")``, ``app.command("sync")`` at module level and ``HANDLERS["short"] = ...``. The registrar is
    given as written; whether it is an object of the project is for the caller to check.
    """
    try:
        body = ast.parse(source).body
    except (SyntaxError, ValueError, RecursionError):
        return {}
    out: dict[tuple[str, str], tuple[str, int]] = {}

    def call(c: ast.expr, owner: str) -> None:
        if isinstance(c, ast.Call) and c.args and isinstance(c.args[0], ast.Constant) and isinstance(
                c.args[0].value, str) and (loc := _location(c.func)):
            rest = "".join(_dump(k) for k in c.keywords if k.arg in ("methods", "method"))
            out[loc + rest, c.args[0].value] = (owner, c.lineno)

    for s in body:
        if isinstance(s, (*FUNCTION, ast.ClassDef)):
            for d in s.decorator_list:
                call(d, s.name)
        elif isinstance(s, ast.Expr):
            call(s.value, "")
        elif isinstance(s, ast.Assign):
            for t in s.targets:
                if isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant) and isinstance(t.slice.value, str):
                    if loc := _location(t.value):
                        out[loc, t.slice.value] = (_location(s.value), s.lineno)
    return out


def _returned(fn) -> list[ast.expr]:
    return [n.value for n in _walk_body(fn) if isinstance(n, ast.Return) and n.value is not None]


def class_extends(old: str, new: str) -> bool | None:
    """The class only gained members that have a value of their own. Methods are symbols and judged as such."""
    trees = []
    for text in (old, new):
        try:
            body = ast.parse(textwrap.dedent(text)).body
        except (SyntaxError, ValueError, RecursionError):
            return None
        if len(body) != 1 or not isinstance(body[0], ast.ClassDef):
            return None
        trees.append(body[0])
    a, b = trees
    if [list(map(_dump, x)) for x in (a.bases, a.keywords, a.decorator_list)] != [
            list(map(_dump, x)) for x in (b.bases, b.keywords, b.decorator_list)]:
        return False
    xs, ys = ([s for s in c.body if not isinstance(s, FUNCTION) and not _noise(s)] for c in trees)
    left = iter([_dump(s) for s in ys])
    if not all(_dump(s) in left for s in xs):
        return False
    old_text = {_dump(s) for s in xs}
    return all(isinstance(s, (ast.AnnAssign, ast.Assign)) and s.value is not None
               for s in ys if _dump(s) not in old_text)


# ------------------------------------------------------------------ two edits of one function


def _exclusive(p: Path, q: Path) -> bool:
    """In the two arms of one ``if``: never both executed."""
    for (i, x), (j, y) in zip(p, q, strict=False):
        if i != j:
            return False
        if x != y:
            return {x, y} == {"body", "orelse"}
    return False


def _order(c: Change) -> tuple:
    return (*(x for i, name in c.path for x in (i, name != "body")), c.at[0])


def interaction(base: str, a: str, b: str) -> tuple[float, str] | None:
    """How strongly two edits of one function meet, in [0, 1], and why. The strongest reason wins."""
    fns = [function(s) for s in (base, a, b)]
    if any(f is None for f in fns):
        return None
    fb, fa_, fb_ = (_Plain().visit(f) for f in fns)
    ca, cb = (_diff(fb.body, f.body, frozenset()) for f in (fa_, fb_))
    best = (0.1, "in parts that share no variable, exit or effect")

    def consider(value: float, why: str) -> None:
        nonlocal best
        if value > best[0]:
            best = (value, why)

    # A name one side did away with, in code the other side wrote.
    known = [set(_params(f)) | _bound(f) for f in (fb, fa_, fb_)]
    for gone, changes in ((known[0] - known[1], cb), (known[0] - known[2], ca)):
        used = {_root(r) for r in facts([s for c in changes for s in c.new]).reads}
        if lost := sorted(gone & used):
            consider(1.0, f"one removed or renamed `{lost[0]}`, which the code of the other uses")

    for x in ca:
        for y in cb:
            if _exclusive(x.path, y.path):
                continue
            if x.path == y.path and max(x.at[0], y.at[0]) < min(x.at[1], y.at[1]):
                consider(1.0, "both rewrite the same statement")
                continue
            fx, fy = facts(x.old + x.new), facts(y.old + y.new)
            for p in sorted(fx.writes):
                if any(_meet(p, q) for q in fy.writes):
                    consider(0.9, f"both set `{p}`")
            for f, g, fn in ((fx, fy, fa_), (fy, fx, fb_)):
                if hit := sorted(p for p in f.writes if any(_meet(p, q) for q in g.reads)):
                    consider(0.9, f"one sets `{hit[0]}` and the other uses it")
                elif f.writes:
                    far = _tainted(fn, f.writes)[0] - f.writes
                    if hit := sorted(p for p in far if any(_meet(p, q) for q in g.reads | g.writes)):
                        consider(0.6, f"the other's code depends on it through `{hit[0]}`")
            first, second = (fx, fy) if _order(x) <= _order(y) else (fy, fx)
            acts = bool(second.writes or second.calls or second.returns)
            if first.returns or first.jumps:
                consider(0.4 if acts else 0.2, "one can leave the function before the code of the other runs")
            elif first.raises:
                consider(0.4 if acts and not second.raises else 0.2, "one can raise before the code of the other runs")
            elif second.raises and first.calls:
                consider(0.3, "one can raise after the other has acted")
            if shared := sorted(p for p in fx.calls if any(_meet(p, q) for q in fy.calls)):
                consider(0.3, f"both act on `{shared[0]}`, so their order matters")
            rx, ry = ({_root(w) for w in f.writes} for f in (fx, fy))
            if rx and ry and not rx & ry and _tainted(fa_, fx.writes)[1] and _tainted(fb_, fy.writes)[1]:
                consider(0.3, "both change what the returned value is made of")
    return best
