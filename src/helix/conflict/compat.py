"""Does a call written against one version of a signature still work against another?

Everything here is syntactic. A call is only reported as broken when it binds to the old signature
and cannot bind to the new one; calls using ``*args`` or ``**kwargs`` are never called broken.
"""

from __future__ import annotations

import ast
import re
import textwrap
from dataclasses import dataclass, field

from ..core.models import Node, NodeKind, Param, Signature

# Decorators known to keep the call signature of what they wrap.
TRANSPARENT = {"staticmethod", "classmethod", "abstractmethod", "cache", "lru_cache", "wraps", "override",
               "final", "contextmanager", "asynccontextmanager", "dataclass"}
CLASS_KINDS = (NodeKind.CLASS, NodeKind.DB_MODEL, NodeKind.TYPE)


@dataclass
class CallSite:
    positional: int = 0
    keywords: list[str] = field(default_factory=list)
    starred: bool = False  # *args / spread
    double_starred: bool = False
    awaited: bool = False
    unbound: bool = False  # Class.method(obj, ...)
    line: int = 0
    text: str = ""
    result: set[str] = field(default_factory=lambda: {"unknown"})  # what becomes of the value; empty: dropped
    handled: set[str] = field(default_factory=set)  # exceptions caught around the call
    expected: set[str] = field(default_factory=set)  # exceptions a surrounding ``with raises(...)`` waits for

    @property
    def dynamic(self) -> bool:
        return self.starred or self.double_starred


@dataclass
class Uses:
    """What one symbol's source does with a given name."""

    calls: list[CallSite] = field(default_factory=list)
    attributes: set[str] = field(default_factory=set)  # every ``x.attr`` in the source
    strings: set[str] = field(default_factory=set)  # string subscripts, ``row["name"]``
    parsed: bool = False


@dataclass
class Access:
    """``obj.name`` in a Python source, ``obj`` of a type nobody resolved."""

    name: str
    line: int
    result: set[str]
    stored: bool
    own: bool  # on ``self``


# --------------------------------------------------------------------- signatures


def call_params(node: Node, unbound: bool = False) -> list[Param]:
    """Parameters a caller supplies: the receiver of a bound method is not one of them."""
    sig = node.signature
    if sig is None:
        return []
    params = list(sig.params)
    names = {_decorator(d) for d in sig.decorators}
    is_method = node.kind == NodeKind.METHOD or (node.kind == NodeKind.TEST and "." in node.qualname)
    if is_method and params and params[0].kind == "positional" and "staticmethod" not in names:
        if params[0].name in ("self", "cls") and (not unbound or "classmethod" in names):
            params = params[1:]
    return params


def _decorator(text: str) -> str:
    return re.split(r"[(\s]", text.strip().lstrip("@"), maxsplit=1)[0].rsplit(".", 1)[-1]


def opaque(sig: Signature | None) -> bool:
    """A decorator we do not know may change the call signature, so nothing is certain."""
    return sig is None or any(_decorator(d) not in TRANSPARENT for d in sig.decorators)


def bind(params: list[Param], call: CallSite) -> tuple[list[str], dict[str, str]]:
    """Python's binding rules. Returns (problems, supplied argument -> parameter name).

    With ``*args``/``**kwargs`` at the call, only problems no expansion could cure are reported.
    """
    slots = [p for p in params if p.kind == "positional"]
    vararg = any(p.kind == "vararg" for p in params)
    kwarg = any(p.kind == "kwarg" for p in params)
    named = {p.name for p in params if p.kind in ("positional", "keyword")}
    problems, bound = [], {}
    for i in range(call.positional):
        if i < len(slots):
            bound[str(i)] = slots[i].name
        elif not vararg:
            problems.append(f"passes {call.positional} positional argument(s), {len(slots)} accepted")
            break
    for k in call.keywords:
        if k in named:
            if k in bound.values():
                problems.append(f"argument '{k}' is given twice")
            bound["=" + k] = k
        elif not kwarg:
            problems.append(f"passes unknown keyword '{k}'")
    if not call.dynamic:
        missing = [p.name for p in params
                   if p.required and p.kind in ("positional", "keyword") and p.name not in bound.values()]
        if missing:
            problems.append("does not pass required " + ", ".join(f"'{m}'" for m in missing))
    return problems, bound


def compare_signatures(old: Signature | None, new: Signature | None) -> list[str]:
    """Breaking differences: some call that was legal before is not legal, or means something else, now.

    Adding an optional parameter, a ``**kwargs`` or an annotation is not breaking.
    """
    if old is None or new is None:
        return [] if old is new else ["the signature disappeared" if new is None else "became callable"]
    out = []
    op = [p for p in old.params if p.kind == "positional"]
    np = [p for p in new.params if p.kind == "positional"]
    named_new = {p.name: p for p in new.params if p.kind in ("positional", "keyword")}
    kwarg = any(p.kind == "kwarg" for p in new.params)
    vararg = any(p.kind == "vararg" for p in new.params)
    for p in old.params:
        if p.kind in ("vararg", "kwarg"):
            if not any(q.kind == p.kind for q in new.params):
                out.append(f"no longer accepts {'*' if p.kind == 'vararg' else '**'}{p.name}")
        elif p.name not in named_new:
            if not (kwarg and p.kind == "keyword"):
                out.append(f"parameter '{p.name}' was removed or renamed")
        else:
            q = named_new[p.name]
            if q.required and not p.required:
                out.append(f"parameter '{p.name}' became required")
            if p.kind == "positional" and q.kind == "keyword":
                out.append(f"parameter '{p.name}' became keyword-only")
            if p.annotation and q.annotation and p.annotation != q.annotation:
                out.append(f"parameter '{p.name}' changed type from {p.annotation} to {q.annotation}")
    old_names = {p.name for p in old.params if p.kind in ("positional", "keyword")}
    out += [f"new required parameter '{p.name}'" for p in named_new.values()
            if p.required and p.name not in old_names]
    common_old = [p.name for p in op if p.name in {q.name for q in np}]
    common_new = [p.name for p in np if p.name in set(common_old)]
    shifted = [p.name for p, q in zip(op, np, strict=False) if p.name != q.name and p.name in common_new]
    if common_old != common_new or (shifted and not vararg):
        out.append("positional order changed: " + ", ".join(p.name for p in np))
    if old.returns and new.returns and old.returns != new.returns:
        out.append(f"return type changed from {old.returns} to {new.returns}")
    if old.is_async != new.is_async:
        out.append("became async" if new.is_async else "is no longer async")
    return out


def compare_fields(old: dict[str, str], new: dict[str, str]) -> list[str]:
    """Breaking member differences. Added members are not breaking for code that reads the type."""
    out = [f"field '{f}' was removed" for f in old if f not in new]
    out += [f"field '{f}' changed type from {old[f]} to {new[f]}"
            for f in old if f in new and old[f] and new[f] and old[f] != new[f]]
    return out


def render(node: Node | None) -> str:
    """Short human-readable form of an interface."""
    if node is None:
        return "(absent)"
    if node.signature is not None:
        parts, star = [], False
        for p in node.signature.params:
            if p.kind == "keyword" and not star:
                parts.append("*")
                star = True
            prefix = {"vararg": "*", "kwarg": "**"}.get(p.kind, "")
            star = star or p.kind == "vararg"
            text = prefix + p.name + (f": {p.annotation}" if p.annotation else "")
            parts.append(text + (f" = {p.default}" if p.default is not None else ""))
        ret = f" -> {node.signature.returns}" if node.signature.returns else ""
        return f"{'async ' if node.signature.is_async else ''}{node.name}({', '.join(parts)}){ret}"
    if node.value is not None:
        return f"{node.name} = {node.value}"
    if node.fields:
        return f"{node.name} {{{', '.join(node.fields)}}}"
    return node.name


def same_value(a: str | None, b: str | None) -> bool:
    if a is None or b is None:
        return a is b
    if a.strip() == b.strip():
        return True

    def lit(s: str):
        try:
            v = ast.literal_eval(s.strip())
        except (ValueError, SyntaxError, MemoryError, RecursionError):
            v = s.strip()  # a bare word declared by an agent stands for the string
        return type(v), v

    return lit(a) == lit(b)


# --------------------------------------------------------------------- results

# What a use needs of the value it gets.
STRONG = {"attribute", "item", "iterate", "unpack", "arithmetic"}  # fails on None
_BUILTIN_USE = {"len": "iterate", "sum": "iterate", "sorted": "iterate", "list": "iterate", "set": "iterate",
                "dict": "iterate", "tuple": "iterate", "max": "iterate", "min": "iterate", "any": "iterate",
                "all": "iterate", "enumerate": "iterate", "zip": "iterate", "map": "iterate", "int": "arithmetic",
                "float": "arithmetic", "round": "arithmetic", "abs": "arithmetic", "bool": "truth",
                "str": "format", "repr": "format", "print": "format", "isinstance": "compare"}


def _outer(annotation: str) -> tuple[str, str, bool]:
    """(outer type, whole type, may be None) of an annotation, spelling differences removed."""
    text = re.sub(r"\b(?:typing|t)\.", "", annotation.strip()).replace("'", "").replace('"', "")
    text = re.sub(r"\b(List|Dict|Set|Tuple|Type|FrozenSet)\b", lambda m: m[1].lower(), text)
    optional = False
    while m := re.fullmatch(r"Optional\[(.*)\]", text):
        text, optional = m[1], True
    parts = [p.strip() for p in _alternatives(text)]
    if len(parts) > 1 and "None" in parts:
        parts, optional = [p for p in parts if p != "None"], True
    text = " | ".join(sorted(parts)).replace(" ", "")
    return text.partition("[")[0], text, optional


def _alternatives(text: str) -> list[str]:
    out, depth, start, sep = [], 0, 0, "|"
    if text.startswith("Union[") and text.endswith("]"):
        text, sep = text[6:-1], ","
    for i, ch in enumerate(text):
        depth += (ch in "[(") - (ch in "])")
        if ch == sep and not depth:
            out.append(text[start:i])
            start = i + 1
    return [*out, text[start:]]


def return_effect(old: str, new: str, used: set[str]) -> float:
    """How much a changed return type matters to code that does ``used`` with the result, in [0, 1]."""
    if not used:
        return 0.0
    (oa, ow, on), (na, nw, nn) = _outer(old), _outer(new)
    if (ow, on) == (nw, nn):
        return 0.0
    if "unknown" in used:
        return 1.0
    effect = 0.0
    if on != nn and "None" not in (ow, nw):
        guarded = used & {"truth", "none"}
        if nn:  # may now be None
            effect = 0.2 if guarded else 1.0 if used & STRONG else 0.6
        elif guarded:  # a branch that waited for None no longer runs
            effect = 0.6
    if ow != nw:
        if used <= {"truth", "none"}:
            effect = max(effect, 0.2 if {oa, na} <= {"int", "float", "bool"} else 0.4)
        elif oa == na and not used & {"iterate", "item", "attribute", "unpack", "compare", "contains", "passed",
                                      "returned", "stored"}:
            effect = max(effect, 0.2)  # only the element type changed and no element is looked at
        else:
            effect = 1.0
    return effect


class _Results:
    """What a Python function does with the value of an expression, following plain assignments."""

    def __init__(self, tree: ast.AST):
        self.parent = {id(c): n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
        self.loads: dict[str, list[ast.Name]] = {}
        for n in ast.walk(tree):
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
                self.loads.setdefault(n.id, []).append(n)

    def of(self, n: ast.AST, seen: frozenset[str] = frozenset()) -> set[str]:
        p = self.parent.get(id(n))
        if p is None:
            return {"unknown"}
        if isinstance(p, ast.Expr):
            return set()
        if isinstance(p, ast.Await):
            return self.of(p, seen)
        if isinstance(p, (ast.Assign, ast.AnnAssign, ast.NamedExpr)):
            out = self.of(p, seen) if isinstance(p, ast.NamedExpr) else set()
            for t in p.targets if isinstance(p, ast.Assign) else [p.target]:
                if isinstance(t, ast.Name):
                    if t.id not in seen:
                        for load in self.loads.get(t.id, ()):
                            out |= self.of(load, seen | {t.id})
                else:
                    out.add("unpack" if isinstance(t, (ast.Tuple, ast.List)) else "stored")
            return out
        if isinstance(p, (ast.Return, ast.Yield, ast.YieldFrom, ast.Lambda)):
            return {"returned"}
        if isinstance(p, (ast.If, ast.While, ast.Assert)) or (isinstance(p, ast.UnaryOp) and isinstance(p.op, ast.Not)):
            return {"truth"}
        if isinstance(p, ast.IfExp):
            return {"truth"} if p.test is n else self.of(p, seen)
        if isinstance(p, ast.BoolOp):
            return {"truth"} | self.of(p, seen)
        if isinstance(p, ast.Compare):
            sides = [p.left, *p.comparators]
            i = next(i for i, x in enumerate(sides) if x is n)
            if i and isinstance(p.ops[i - 1], (ast.In, ast.NotIn)):
                return {"contains"}
            other = sides[i - 1] if i else sides[1]
            return {"none"} if isinstance(other, ast.Constant) and other.value is None else {"compare"}
        if isinstance(p, (ast.BinOp, ast.UnaryOp, ast.AugAssign)):
            return {"arithmetic"}
        if isinstance(p, (ast.For, ast.AsyncFor, ast.comprehension)):
            return {"truth"} if isinstance(p, ast.comprehension) and p.iter is not n else {"iterate"}
        if isinstance(p, ast.Starred):
            return {"iterate"}
        if isinstance(p, ast.Attribute):
            return {"attribute"}
        if isinstance(p, ast.Subscript):
            return {"item"} if p.value is n else {"passed"}
        if isinstance(p, ast.FormattedValue):
            return {"format"}
        if isinstance(p, ast.keyword):
            return {"iterate"} if p.arg is None else {"passed"}
        if isinstance(p, ast.Call):
            if p.func is n:
                return {"attribute"}  # the result is itself called
            return {_BUILTIN_USE.get(p.func.id, "passed") if isinstance(p.func, ast.Name) else "passed"}
        if isinstance(p, ast.withitem):
            return {"attribute"}
        return {"stored"}

    def handled(self, n: ast.AST) -> set[str]:
        out: set[str] = set()
        while (p := self.parent.get(id(n))) is not None:
            if isinstance(p, ast.Try) and any(s is n for s in p.body):
                for h in p.handlers:
                    if h.type is None:
                        out.add("*")
                    for x in h.type.elts if isinstance(h.type, ast.Tuple) else [h.type] if h.type else []:
                        name = ast.unparse(x).rpartition(".")[2]
                        out.add("*" if name in ("Exception", "BaseException") else name)
            n = p
        return out

    def expected(self, n: ast.AST) -> set[str]:
        """``with pytest.raises(E):``, ``self.assertRaises(E)``, ``suppress(E)`` around ``n``."""
        out: set[str] = set()
        while (p := self.parent.get(id(n))) is not None:
            for item in p.items if isinstance(p, (ast.With, ast.AsyncWith)) else ():
                c = item.context_expr
                if isinstance(c, ast.Call) and ast.unparse(c.func).rpartition(".")[2] in (
                        "raises", "assertRaises", "assertRaisesRegex", "suppress"):
                    names = {ast.unparse(x).rpartition(".")[2] for a in c.args
                             for x in (a.elts if isinstance(a, ast.Tuple) else [a])}
                    out |= {"*" if x in ("Exception", "BaseException") else x for x in names}
            n = p
        return out


# --------------------------------------------------------------------- call sites


def uses(source: str, language: str, name: str, first_line: int = 1, at_line: int | None = None,
         owner: str | None = None, top_level_only: bool = False) -> Uses:
    """Calls to ``name`` in ``source`` plus the attributes and string keys it touches.

    ``at_line`` (absolute) is where the genome saw the reference; when calls exist on that line only
    those count, which also resolves import aliases.
    """
    if language == "python":
        found, everything = _python(source, name, first_line, owner, top_level_only)
    elif language in ("typescript", "javascript", "tsx", "jsx"):
        found, everything = _script(source, language, name, first_line)
    else:
        return Uses()
    if at_line is not None and found.parsed:
        here = [c for c in found.calls if c.line == at_line]
        if here:
            found.calls = here
        elif not found.calls:
            alias = [c for c in everything if c.line == at_line]
            found.calls = alias if len(alias) == 1 else []
    return found


def _python(source, name, first_line, owner, top_level_only):
    text = textwrap.dedent(source)
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return Uses(), []
    out, everything, awaited = Uses(parsed=True), [], set()
    results = _Results(tree)

    def walk(node):
        for child in ast.iter_child_nodes(node):
            if top_level_only and isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            yield child
            yield from walk(child)

    for n in walk(tree):
        if isinstance(n, ast.Await):
            awaited.add(id(n.value))
        elif isinstance(n, ast.Attribute):
            out.attributes.add(n.attr)
        elif isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Constant) and isinstance(n.slice.value, str):
            out.strings.add(n.slice.value)
        elif isinstance(n, ast.Call):
            f = n.func
            called = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
            receiver = f.value if isinstance(f, ast.Attribute) else None
            site = CallSite(
                positional=sum(not isinstance(a, ast.Starred) for a in n.args),
                keywords=[k.arg for k in n.keywords if k.arg],
                starred=any(isinstance(a, ast.Starred) for a in n.args),
                double_starred=any(k.arg is None for k in n.keywords),
                awaited=id(n) in awaited,
                unbound=bool(owner) and isinstance(receiver, ast.Name) and receiver.id == owner,
                line=n.lineno + first_line - 1,
                text=(ast.get_source_segment(text, n) or "")[:120],
                result=results.of(n),
                handled=results.handled(n),
                expected=results.expected(n),
            )
            everything.append(site)
            if called == name:
                out.calls.append(site)
    return out, everything


def accesses(source: str, first_line: int = 1) -> list[Access]:
    try:
        tree = ast.parse(textwrap.dedent(source))
    except (SyntaxError, ValueError, RecursionError):
        return []
    results = _Results(tree)
    called = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
    return [Access(n.attr, n.lineno + first_line - 1, results.of(n) if isinstance(n.ctx, ast.Load) else set(),
                   not isinstance(n.ctx, ast.Load), isinstance(n.value, ast.Name) and n.value.id in ("self", "cls"))
            for n in ast.walk(tree) if isinstance(n, ast.Attribute) and id(n) not in called]


def _script(source, language, name, first_line):
    try:
        import tree_sitter
        import tree_sitter_javascript as js
        import tree_sitter_typescript as ts

        # The TSX grammar misreads `<T>x` casts, so it is used only for files that need it.
        lang = {"typescript": ts.language_typescript, "tsx": ts.language_tsx}.get(language, js.language)()
        root = tree_sitter.Parser(tree_sitter.Language(lang)).parse(source.encode()).root_node
    except (ImportError, TypeError, ValueError):
        return Uses(), []
    out, everything = Uses(parsed=True), []

    def text(n) -> str:
        return n.text.decode(errors="replace") if n is not None and n.text else ""

    stack = [root]
    while stack:
        n = stack.pop()
        stack.extend(n.children)
        if n.type == "member_expression":
            out.attributes.add(text(n.child_by_field_name("property")))
        elif n.type == "subscript_expression":
            idx = n.child_by_field_name("index")
            if idx is not None and idx.type == "string":
                out.strings.add(text(idx).strip("'\""))
        elif n.type in ("call_expression", "new_expression"):
            f = n.child_by_field_name("function") or n.child_by_field_name("constructor")
            args = n.child_by_field_name("arguments")
            if f is None or args is None or args.type != "arguments":
                continue
            items = [a for a in args.named_children if a.type != "comment"]
            called = text(f.child_by_field_name("property")) if f.type == "member_expression" else text(f)
            spread = any(a.type == "spread_element" for a in items)
            site = CallSite(positional=sum(a.type != "spread_element" for a in items), starred=spread,
                            awaited=n.parent is not None and n.parent.type == "await_expression",
                            line=n.start_point[0] + first_line, text=text(n)[:120])
            outer = n.parent.parent if site.awaited else n.parent
            if outer is not None and outer.type == "expression_statement":
                site.result = set()
            everything.append(site)
            if called == name:
                out.calls.append(site)
    return out, everything


def constructor(cls: Node, init: Node | None, source: str) -> Node | None:
    """The callable a caller of ``Class(...)`` binds to, or None when it cannot be known.

    Handles an explicit ``__init__`` and plain dataclasses or NamedTuples without other bases.
    """
    if init is not None and init.signature is not None:
        return init.model_copy(update={"name": cls.name, "kind": NodeKind.METHOD})
    if cls.language != "python" or not source:
        return None
    try:
        tree = ast.parse(textwrap.dedent(source))
    except (SyntaxError, ValueError, RecursionError):
        return None
    node = next((n for n in tree.body if isinstance(n, ast.ClassDef)), None)
    if node is None:
        return None
    decorators = [ast.unparse(d) for d in node.decorator_list]
    bases = [ast.unparse(b).rsplit(".", 1)[-1] for b in node.bases]
    is_dataclass = [_decorator(d) for d in decorators] == ["dataclass"] and not bases
    if not (is_dataclass and "init=False" not in decorators[0]) and bases != ["NamedTuple"]:
        return None
    all_keyword = is_dataclass and "kw_only=True" in decorators[0]
    params = []
    for s in node.body:
        if not isinstance(s, ast.AnnAssign) or not isinstance(s.target, ast.Name):
            continue
        ann, default = ast.unparse(s.annotation), ast.unparse(s.value) if s.value else None
        if "ClassVar" in ann or (default or "").startswith(("field(", "dataclasses.field(")) and "init=False" in default:
            continue
        if "KW_ONLY" in ann:
            all_keyword = True
            continue
        required = default is None or (default.startswith(("field(", "dataclasses.field(")) and "default" not in default)
        params.append(Param(name=s.target.id, annotation=ann, default=default, required=required,
                            kind="keyword" if all_keyword else "positional"))
    return cls.model_copy(update={"signature": Signature(params=params), "kind": NodeKind.FUNCTION})
