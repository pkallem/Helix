"""Python facts from tree-sitter: symbols, imports, references, value types, endpoints, config reads."""

from __future__ import annotations

import ast
import re

import tree_sitter_python
from tree_sitter import Language, Parser

from .base import _BYTES, IMPORTS, Chain, Doc, Facts, T, digest, redact, sketch, tidy
from .sql import SqlStrings
from .usage import Usage

LANG = Language(tree_sitter_python.language())
HTTP = {"get", "post", "put", "patch", "delete", "head", "options"}
INTERFACE_DECORATORS = {
    "staticmethod", "classmethod", "property", "cached_property", "abstractmethod", "contextmanager",
    "asynccontextmanager", "fixture", "setter", "getter", "deleter", "singledispatch", "dataclass",
}  # fmt: skip
COLUMN = re.compile(r"\b(?:Column|mapped_column|relationship|models\.\w+|ForeignKey|fields\.\w+)\s*\(")
LITERAL = {"integer", "float", "string", "true", "false", "none", "concatenated_string"}
CONTAINER = {"list", "tuple", "set", "dictionary", "pair", "unary_operator", "parenthesized_expression"}


BINARY = {"+": "add", "-": "sub", "*": "mul", "/": "truediv", "//": "floordiv", "%": "mod", "**": "pow", "@": "matmul",
          "&": "and", "|": "or", "^": "xor", "<<": "lshift", ">>": "rshift"}  # fmt: skip
COMPARE = {"==": ("__eq__", "__eq__"), "!=": ("__ne__", "__eq__"), "<": ("__lt__", "__gt__"), ">": ("__gt__", "__lt__"),
           "<=": ("__le__", "__ge__"), ">=": ("__ge__", "__le__")}  # fmt: skip
PROTOCOL = {
    "len": ("__len__",), "str": ("__str__",), "repr": ("__repr__",), "print": ("__str__",), "bool": ("<bool>",),
    "iter": ("__iter__",), "next": ("__next__",), "hash": ("__hash__",), "int": ("__int__", "__index__"), "float": ("__float__",),
    "bytes": ("__bytes__",), "abs": ("__abs__",), "reversed": ("__reversed__",), "round": ("__round__",), "format": ("__format__",),
    "list": ("__iter__", "__len__"), "tuple": ("__iter__", "__len__"), "set": ("__iter__",), "dict": ("keys", "__iter__", "__getitem__"),
    "sorted": ("__iter__", "__len__"), "frozenset": ("__iter__",), "filter": ("__iter__",), "map": ("__iter__",), "zip": ("__iter__",),
    "sum": ("__iter__",), "any": ("__iter__",), "all": ("__iter__",), "min": ("__iter__",), "max": ("__iter__",), "enumerate": ("__iter__",),
}  # fmt: skip


COPIES = frozenset((x,) for x in ("dict", "list", "tuple", "set", "frozenset", "sorted", "iter", "reversed"))
RAISES = frozenset((".raises", ".assertRaises", ".assertRaisesRegex", ".warns", ".assertWarns"))  # "as e" gives an object that holds the exception
ALEMBIC = frozenset(("create_table", "drop_table", "rename_table", "add_column", "drop_column", "alter_column"))


_ESCAPE = re.compile(r"\\(?:\n|x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|U[0-9a-fA-F]{8}|N\{[^}]*\}|[0-7]{1,3}|.)", re.S)


def _unescape(m: re.Match) -> str:
    try:
        return ast.literal_eval(f'"{m.group()}"')
    except (SyntaxError, ValueError):
        return m.group()


class PyDoc(Doc):
    """Spellings that Python itself does not tell apart get one form: 1e6 and 1000000.0, 'a' f'{b}' and f'a{b}',
    an "if" alone in an "else" and "elif"."""

    def __init__(self, src: bytes, tree):
        super().__init__(src, tree)
        self.flatten_else()

    def flatten_else(self) -> None:
        nodes = [self.root]
        for n in nodes:
            nodes += n.kids
        gone: list[tuple[int, int]] = []
        for n in reversed(nodes):  # the inner ones first
            last = n.kids[-1] if n.type == "if_statement" and n.kids else None
            block = last.get("body") if last is not None and last.type == "else_clause" else None
            if block is None or len(block.kids) != 1 or block.kids[0].type != "if_statement" or not block.kids[0].kids:
                continue
            inner = block.kids[0]
            word, *rest = inner.kids
            tail = [k for k in rest if k.field == "alternative"]
            clause = T("elif_clause", last.start, tail[0].start if tail else inner.end, "alternative")
            clause.kids = [T("elif", last.start, word.end, None), *(k for k in rest if k.field != "alternative")]
            n.kids[-1:] = [clause, *tail]
            gone.append((last.start, word.end))
        if gone:
            gone.sort()
            net, i = [], 0
            for at, text in self.net:
                while i < len(gone) and gone[i][1] <= at:
                    i += 1
                if i == len(gone) or at < gone[i][0]:
                    net.append((at, text))
                elif at == gone[i][0]:
                    net.append((at, "elif"))
            self.net = net

    def leaf(self, t: T) -> str:
        if t.type == "elif":
            return "elif"
        if t.type in ("integer", "float"):
            try:
                v = ast.literal_eval(self.text(t))
                if v == v and abs(v) != float("inf"):
                    return repr(v)
            except (SyntaxError, ValueError, OverflowError):
                pass
        return super().leaf(t)

    def constant(self, t: T) -> str | None:
        raw = self.text(t)
        if _BYTES.match(raw):
            try:
                return "b" + repr(ast.literal_eval(f"({raw})"))
            except Exception:
                pass
        return super().constant(t)

    def pieces(self, t: T) -> list[T | tuple[int, str]]:
        """An f-string, or several strings in a row, as literal text (offset, value) and interpolations."""
        out: list[T | tuple[int, str]] = []
        for s in [t] if t.type == "string" else [k for k in t.kids if k.type != "comment"]:
            if s.type != "string":
                out.append(s)
                continue
            prefix = self.text(s.kids[0]).lower() if s.kids else ""
            for k in s.kids:
                if k.type in ("string_start", "string_end"):
                    continue
                if k.type == "interpolation":
                    out.append(k)
                    continue
                text = self.text(k)
                if "r" not in prefix:
                    text = _ESCAPE.sub(_unescape, text)
                if "f" in prefix or "t" in prefix:
                    text = text.replace("{{", "{").replace("}}", "}")
                if out and isinstance(out[-1], tuple):
                    out[-1] = (out[-1][0], out[-1][1] + text)
                else:
                    out.append((k.start, text))
        return out

    def template(self, t: T) -> str:
        return "t" if "t" in re.split(r"['\"]", self.text(t), maxsplit=1)[0].lower() else "f"

    def canon(self, t: T, out: list[str], field: str | None = None) -> int:
        if t.type not in ("string", "concatenated_string") or t.skip or self.constant(t) is not None:
            return super().canon(t, out, field)
        n = 0
        out.append(f"({field or t.field or ''}:{self.template(t)}-string")
        for p in self.pieces(t):
            if isinstance(p, tuple):
                out.append("s" + repr(p[1]))
            else:
                n += self.canon(p, out)
        out.append(")")
        return n

    def string_tokens(self, t: T, tokens: list[tuple[int, str]]) -> list[tuple[int, str]]:
        out = [(t.start, self.template(t) + "-string")]
        for p in self.pieces(t):
            if isinstance(p, tuple):
                out.append((p[0], "s" + repr(p[1])))
            else:
                out += [x for x in tokens if p.start <= x[0] < p.end]
        return out

    def string(self, t: T) -> str | None:
        if any(k.type == "interpolation" for k in t.kids):
            return None
        raw = self.text(t)
        try:
            v = ast.literal_eval(raw)
        except Exception:  # invalid escapes, null bytes, broken source
            return raw
        return v if isinstance(v, str) else raw


class Scope:
    __slots__ = ("qual", "kind", "cls", "table", "typed", "nonlocal_", "raises", "asserts", "public", "bound", "prefix")

    def __init__(self, qual: str, kind: str, cls: str = "", public: bool = True, table: dict | None = None):
        self.qual, self.kind, self.cls, self.public = qual, kind, cls, public
        self.table: dict[str, list] = table if table is not None else {}
        self.typed: set[str] = set()
        self.nonlocal_: dict[str, str] = {}  # name -> scope it belongs to
        self.raises: list[str] = []
        self.asserts = 0
        self.bound = ""  # symbol whose initialiser, decorators or bases are being visited
        self.prefix: str | None = None  # naming prefix where it differs from qual

    def join(self, name: str) -> str:
        head = self.qual if self.prefix is None else self.prefix
        return f"{head}.{name}" if head else name


class PythonAnalyzer:
    name = "python"
    version = "6"

    def variant(self, path: str) -> str | None:
        return "py" if path.endswith((".py", ".pyi")) else None

    def analyze(self, data: bytes, variant: str) -> Facts:
        return Visitor(PyDoc(data, Parser(LANG).parse(data))).run()


class Visitor(SqlStrings):
    def __init__(self, doc: Doc):
        self.d = doc
        self.sql_init()
        self.usage = Usage(doc)
        self.f = Facts(language="python")
        self.scope = Scope("", "module")
        self.subst: list[dict[str, Chain]] = []
        self.syms: dict[str, dict] = {}
        self.cls_info: dict[str, dict] = {}  # class qualname -> what its body declared so far
        self.rebinds: list[tuple[str, str, list | None]] = []
        self.plain: set[int] = set()  # statements that always run when the module is loaded
        self.env_names: dict[str, str] = {}  # local name -> os | environ | getenv
        self.unreal = False  # inside "if TYPE_CHECKING:", which never runs
        self.makers: set[Chain] = set()  # names for object.__new__
        self.branch: list[int] = []  # the conditional blocks around the current statement
        self.defined: dict[str, list] = {}  # qualname -> [(branch, kind, line, body)] of its definitions, in order

    # -- entry -----------------------------------------------------------------------

    def run(self) -> Facts:
        for k in self.d.root.kids:  # "if TYPE_CHECKING:" is a place for plain imports too
            block = k.get("consequence") if k.type == "if_statement" and k.get("alternative") is None else None
            cond = self.d.text(k.get("condition")) if block is not None else ""
            self.plain |= {id(x) for x in ([k, *block.kids] if cond in ("TYPE_CHECKING", "typing.TYPE_CHECKING") else [k])}
        self.visit(self.d.root)
        self.rebind()
        self.choices()
        toks: list[str] = []
        self.d.canon(self.d.root, toks)
        self.f.body_hash = digest(*toks)
        tokens = self.d.token_digests()
        for q, s in self.syms.items():
            s["tokens"] = tokens.get(q, "")
        self.f.data["tokens"] = [tokens.get("", ""), tokens.get(IMPORTS, "")]
        self.f.symbols = list(self.syms.values())
        if self.d.error_line:
            self.f.error = f"syntax error at line {self.d.error_line}"
        return self.f

    def add_symbol(self, sym: dict) -> dict:
        """Two definitions of one name (overloads, setters, if/else) become one node covering both."""
        old = self.syms.get(sym["qualname"])
        sym["at"] = [*(old["at"] if old else []), sym["start_line"]]  # every line that defines the name
        if old is None:
            self.syms[sym["qualname"]] = sym
            return sym
        n = old["attrs"].get("definitions", 1) + 1
        accessor = sym["attrs"].get("accessor")
        overload = old["attrs"].get("overload")
        keep, other = (old, sym) if accessor else (sym, old)
        keep["at"] = sym["at"]
        keep["sig_hash"] = digest(old["sig_hash"], sym["sig_hash"])
        keep["body_hash"] = digest(old["body_hash"], sym["body_hash"])
        keep["start_line"] = min(old["start_line"], sym["start_line"])
        keep["end_line"] = max(old["end_line"], sym["end_line"])
        keep["complexity"] = max(old["complexity"], sym["complexity"])
        keep["attrs"] = {**other["attrs"], **keep["attrs"], "definitions": n}
        keep["attrs"].pop("accessor", None)
        if not (old["attrs"].get("typing_only") and sym["attrs"].get("typing_only")):
            keep["attrs"].pop("typing_only", None)
        if overload and not sym["attrs"].get("overload"):
            keep["attrs"].pop("overload", None)
        if {keep["kind"], other["kind"]} == {"class", "function"}:  # its members need the class; see "alternatives"
            keep["kind"] = "class"
        self.syms[sym["qualname"]] = keep
        return keep

    def define(self, qual: str, kind: str, t: T, body: str) -> None:
        self.defined.setdefault(qual, []).append((tuple(self.branch), kind, self.d.line(t), body))

    def choices(self) -> None:
        """A name defined in several branches means one of several things. Which one is decided at run time."""
        for qual, defs in self.defined.items():
            live: list = []
            for d in defs:
                # A definition replaces the earlier ones that lie in its own block or deeper.
                live = [x for x in live if x[0][: len(d[0])] != d[0]] + [d]
            if len(live) > 1 and len({(x[1], x[3]) for x in live}) > 1 and not self.syms[qual]["attrs"].get("overload"):
                self.syms[qual]["attrs"]["alternatives"] = [{"kind": k, "line": ln} for _, k, ln, _ in live]

    def block(self, t: T | None, visit=None) -> None:
        if t is not None:
            self.branch.append(t.start)
            (visit or self.visit)(t)
            self.branch.pop()

    def v_if_statement(self, t: T) -> None:
        cond = t.get("condition")
        if cond is not None and self.d.text(cond) in ("TYPE_CHECKING", "typing.TYPE_CHECKING"):
            before, self.unreal = self.unreal, True
            self.block(t.get("consequence"))
            self.unreal = before
            for k in t.all("alternative"):
                self.block(k)
            return
        for k in t.kids:
            if k.field == "condition":
                self.truth(self.use(k), k)
            elif k.type in ("block", "elif_clause", "else_clause"):
                self.block(k)

    def v_elif_clause(self, t: T) -> None:
        for k in t.kids:
            if k.field == "condition":
                self.truth(self.use(k), k)
            elif k.kids:
                self.visit(k)

    v_while_statement = v_if_statement

    def v_try_statement(self, t: T) -> None:
        for k in t.kids:
            if k.type == "except_clause" or k.type == "except_group_clause":
                self.block(k)
            elif k.kids:
                self.visit(k)

    def v_case_clause(self, t: T) -> None:
        self.branch.append(t.start)
        for k in t.kids:
            if k.kids or k.type == "identifier":
                self.use(k)
        self.branch.pop()

    def truth(self, c: Chain | None, t: T) -> None:
        self.implicit(c, t, "<bool>")

    # -- values made of several others: a or b, x if c else y, [f, g], {"k": f}

    def several(self, kind: str, chains: list[Chain]) -> Chain | None:
        """Give the values one name, so that a chain can start with it. None if nothing is known about any."""
        items = [None if c[0][0] in "?#" else list(c) for c in (chains if kind == "seq" else dict.fromkeys(chains))]  # places count in a sequence
        if not any(items) or len(items) > 80:
            return None
        entry = [self.scope.qual, items]
        name = digest(kind, repr(entry))[:12]
        self.f.data.setdefault("several", {})[name] = entry
        return (f"@{kind}:{name}",)

    def display(self, t: T) -> Chain:
        items = [self.use(k) for k in t.kids if k.type not in ("list_splat", "comment") or self.visit(k)]
        return self.several("seq", items) or ("#",)

    v_list = v_tuple = v_set = v_expression_list = display

    def v_dictionary(self, t: T) -> Chain:
        items = []
        for k in t.kids:
            if k.type == "pair":
                self.implicit(self.use(k.get("key")), k, "__hash__")
                items.append(self.use(k.get("value")))
            elif k.type == "dictionary_splat":
                c = self.use(k.kids[-1])
                items.append((*c, "[]") if c[0][0] not in "?#" else ("?",))
        return self.several("map", items) or ("#",)

    def v_not_operator(self, t: T) -> Chain:
        self.truth(self.use(t.kids[-1]), t)
        return ("#",)

    # -- references ------------------------------------------------------------------

    def emit(self, kind: str, chain: Chain, t: T, extra=None) -> None:
        src = self.scope.bound or self.scope.qual
        self.f.refs.append([src, kind, list(chain), self.d.line(t), extra, self.scope.qual])

    def implicit(self, c: Chain | None, t: T, *names: str) -> None:
        """Syntax and builtins that call special methods: a + b, with a, len(a), a[i]."""
        if c and c[0][0] not in "?#":
            for n in names:
                self.emit("implicit", (*c, "." + n), t)

    def v_binary_operator(self, t: T) -> Chain | None:
        a, b, op = t.get("left"), t.get("right"), t.get("operator")
        if op is not None and op.type in ("+", "%"):
            self.sql(t)
        ca, cb = self.use(a), self.use(b)
        name = BINARY.get(self.d.text(op)) if op is not None else None
        if name:
            self.implicit(ca, t, f"__{name}__")
            self.implicit(cb, t, f"__r{name}__")
            return self.result((ca, f"__{name}__"), (cb, f"__r{name}__"))
        return ("?",)

    def v_comparison_operator(self, t: T) -> Chain | None:
        sides = [k for k in t.kids if k.field != "operators"]
        ops = [self.d.text(k) for k in t.kids if k.field == "operators"]
        cs = [self.use(k) for k in sides]
        for op, a, b in zip(ops, cs, cs[1:]):
            if op in ("in", "not in"):
                self.implicit(b, t, "__contains__")
                self.implicit(a, t, "__hash__")
                self.implicit(a, t, "__eq__")
            elif op in COMPARE:
                self.implicit(a, t, COMPARE[op][0])
                self.implicit(b, t, COMPARE[op][1])
        return ("?",)

    def v_unary_operator(self, t: T) -> Chain | None:
        c = self.use(t.kids[-1])
        self.implicit(c, t, {"-": "__neg__", "+": "__pos__", "~": "__invert__"}.get(t.kids[0].type, "__neg__"))
        name = {"-": "__neg__", "+": "__pos__", "~": "__invert__"}.get(t.kids[0].type)
        return ("#",) if c[0] == "#" else self.result((c, name)) if name else ("?",)

    def result(self, *calls: tuple[Chain, str]) -> Chain:
        """The value of an operator: what one of these methods returns."""
        return self.several("alt", [(*c, "." + n, "()") if c[0][0] not in "?#" else ("?",) for c, n in calls]) or ("?",)

    def v_interpolation(self, t: T) -> None:
        for i, k in enumerate(t.kids):
            if k.kids or k.type == "identifier":
                c = self.use(k)
                if i == 0:
                    self.implicit(c, k, "__format__", "__str__")

    def use(self, t: T | None) -> Chain:
        """Visit an expression and record a reference if it names something."""
        if t is None:
            return ("?",)
        c = self.visit(t) or ("?",)
        if c[0] not in "?#" and c[-1][0] not in "([<" and (len(c) > 1 or ":" not in c[0]):
            self.emit("ref", c, t)
        return c

    def visit(self, t: T) -> Chain | None:
        h = getattr(self, "v_" + t.type, None)
        if h:
            return h(t)
        for k in t.kids:
            if k.kids or k.type == "identifier":
                self.use(k)
        return ("#",) if t.type in _LITERALS else None

    def lookup(self, name: str) -> Chain:
        for frame in reversed(self.subst):
            if name in frame:
                return frame[name]
        return (name,)

    def v_identifier(self, t: T) -> Chain:
        return self.lookup(self.d.text(t))

    def v_attribute(self, t: T) -> Chain:
        obj, attr = t.get("object"), t.get("attribute")
        if obj is None or attr is None:
            return ("?",)
        c = self.visit(obj) or ("?",)
        name = self.d.text(attr)
        return (*c, "." + name)

    def v_parenthesized_expression(self, t: T) -> Chain | None:
        return self.visit(t.kids[0]) if len(t.kids) == 1 else None

    v_await = lambda self, t: self.visit(t.kids[-1]) if t.kids else None  # noqa: E731
    v_type_conversion = v_format_specifier = lambda self, t: None

    def v_string(self, t: T) -> Chain:
        for k in t.kids:
            if k.type == "interpolation":
                self.visit(k)
        self.sql(t)
        return ("#",)

    def v_concatenated_string(self, t: T) -> Chain:
        self.sql(t)
        for k in t.kids:
            self.visit(k)
        return ("#",)

    def v_subscript(self, t: T) -> Chain:
        val = t.get("value")
        c = self.use(val)
        for s in t.all("subscript"):
            self.implicit(self.use(s), t, "__hash__")
        sub = t.get("subscript")
        if self.env_call(c) == "environ" and sub is not None and sub.type == "string":
            if t.field != "left":
                self.read_config(self.d.string(sub), t, None, True)
        self.implicit(c, t, "__setitem__" if t.field == "left" else "__getitem__")
        return (*c, "[]")

    def v_keyword_argument(self, t: T) -> None:
        self.use(t.get("value"))

    def v_named_expression(self, t: T) -> Chain:
        c = self.use(t.get("value"))
        name = t.get("name")
        if name is not None:
            self.bind(self.d.text(name), c)
        return c

    def v_conditional_expression(self, t: T) -> Chain:
        cs = [self.use(k) for k in t.kids if k.kids or k.type not in ("if", "else")]
        if len(cs) != 3:
            return ("?",)
        self.truth(cs[1], t)
        return self.several("alt", [cs[0], cs[2]]) or ("?",)

    def v_boolean_operator(self, t: T) -> Chain:
        a, b = self.use(t.get("left")), self.use(t.get("right"))
        self.truth(a, t)
        return self.several("alt", [a, b]) or ("?",)

    def v_lambda(self, t: T) -> Chain:
        frame: dict[str, Chain] = {}
        params = t.get("parameters")
        for p in params.kids if params else []:
            n = p if p.type == "identifier" else p.get("name") or p.first("identifier")
            if n is not None:
                frame[self.d.text(n)] = ("?",)
            self.use(p.get("value"))
        self.subst.append(frame)
        self.use(t.get("body"))
        self.subst.pop()
        return ("?",)

    def comprehension(self, t: T) -> Chain:
        self.subst.append({})
        for k in t.kids:
            if k.type == "for_in_clause":
                its = [self.use(x) for x in k.all("right")]
                for c in its:
                    self.implicit(c, k, "__iter__", "__aiter__")
                it = its[0] if len(its) == 1 else ("?",)
                self.pattern_frame(k.get("left"), self.element(it))
            elif k.type == "if_clause":
                self.truth(self.use(k.kids[-1]), k)
        body = t.get("body")
        pair = body is not None and body.type == "pair"
        if pair:
            self.use(body.get("key"))
        c = self.use(body.get("value") if pair else body)
        self.subst.pop()
        return self.several("map" if pair else "all", [c]) or ("#",)

    v_list_comprehension = v_set_comprehension = v_dictionary_comprehension = v_generator_expression = comprehension

    @staticmethod
    def element(c: Chain) -> Chain:
        return ("?",) if c[0] in "?#" else (*c, "<iter>")

    def names_in(self, t: T | None) -> list[str]:
        if t is None:
            return []
        if t.type == "identifier":
            return [self.d.text(t)]
        if t.type in ("attribute", "subscript"):
            return []
        return [n for k in t.kids for n in self.names_in(k)]

    def pattern_frame(self, left: T | None, elem: Chain) -> None:
        if left is not None and left.type == "identifier":
            self.subst[-1][self.d.text(left)] = elem
        elif left is not None:
            parts = self.parts(left)
            for i, k in enumerate(parts):
                if k.type in ("identifier", "tuple_pattern", "list_pattern"):
                    self.pattern_frame(k, (*elem, f"<#{i}>") if elem[0][0] not in "?#" else ("?",))
            for n in self.names_in(left) if not parts else ():
                self.subst[-1][n] = ("?",)

    @staticmethod
    def parts(left: T) -> list[T]:
        """The targets of an unpacking. None of them if one is starred, because then the places shift."""
        kids = [k for k in left.kids if k.type != "comment"]
        return kids if left.type in ("tuple_pattern", "list_pattern", "pattern_list", "expression_list", "tuple", "list") and not any("splat" in k.type for k in kids) else []

    # -- calls, config, http -----------------------------------------------------------

    def env_call(self, c: Chain) -> str | None:
        if c[0] == "os" and self.env_names.get("os") == "os" and len(c) == 2 and c[1] in (".environ", ".getenv"):
            return c[1][1:]
        return self.env_names.get(c[0]) if len(c) == 1 and self.env_names.get(c[0]) != "os" else None

    def read_config(self, key: str | None, t: T, default: str | None, required: bool) -> None:
        if not key or not re.fullmatch(r"[\w.\-]+", key):
            return
        src = self.scope.bound or self.scope.qual
        attrs = {"required": required}
        if default is not None:
            attrs["default"] = redact(key, tidy(default, 80))
        self.f.links.append([src, "config:" + key, "reads_config", self.d.line(t), attrs])

    def url(self, t: T) -> str | None:
        """Literal or f-string URL, with each interpolation written as {}."""
        if t.type != "string":
            return None
        if self.d.string(t) is not None:
            return self.d.string(t)
        return "".join("{}" if k.type == "interpolation" else self.d.text(k)
                       for k in t.kids if k.type in ("interpolation", "string_content"))  # fmt: skip

    def v_call(self, t: T) -> Chain:
        fn, args = t.get("function"), t.get("arguments")
        c = (self.visit(fn) if fn else None) or ("?",)
        pos: list[T] = []
        kw: dict[str, T] = {}
        given: list[Chain] = []  # what the arguments are, up to the first *args
        named: dict[str, Chain] = {}
        star = False
        for a in args.kids if args else []:
            if a.type == "keyword_argument":
                name, val = a.get("name"), a.get("value")
                if name is not None and val is not None:
                    kw[self.d.text(name)] = val
                    named[self.d.text(name)] = self.use(val)
            elif a.type in ("list_splat", "dictionary_splat"):
                star = True
                self.visit(a)
            else:
                pos.append(a)
                (given if not star else []).append(self.use(a))
        if args is not None and args.type == "generator_expression":
            pos = [args]
            self.comprehension(args)
        if c == ("super",):
            return ("@super",)
        if len(c) == 1 and c[0] in PROTOCOL and pos:
            self.implicit(self.quiet(pos[0]), t, *PROTOCOL[c[0]])
        if c[0] != "#":
            self.emit("call", c, fn or t, [len(pos), sorted(kw), int(star), "", self.usage.of(t), *self.passed(given, named)])
        self.special_call(t, c, pos, kw)
        if c in (("functools", ".partial"), ("partial",)) and given and given[0][0][0] not in "?#":
            return given[0]  # calling it calls the function
        if c in COPIES and len(pos) == 1 and given and given[0][0][0] not in "?#":
            return (*given[0], "<copy>")
        if c[-1] in RAISES and given and given[0][0][0] not in "?#":
            return self.several("box", [(*given[0], "()")]) or ("?",)
        if (c[-1] == ".__new__" or c in self.makers) and given and given[0][0][0] not in "?#":  # object.__new__(cls)
            return (*given[0], "()")
        if c == ("abs",) and len(given) == 1:
            return self.result((given[0], "__abs__"))
        if (base := self.made_class(c, pos, kw)) is not None:
            return base
        if c == ("type",) and len(pos) == 1 and given and given[0][0][0] not in "?#":
            return (*given[0], ".__class__")
        return (*c, "()")

    def made_class(self, c: Chain, pos: list[T], kw: dict[str, T]) -> Chain | None:
        """type("A", (B,), {}) and types.new_class("A", (B,)) make a class that has what B has."""
        if not (c == ("type",) and len(pos) == 3 or c in (("types", ".new_class"), ("new_class",))):
            return None
        bases = pos[1] if len(pos) > 1 else kw.get("bases")
        kids = [k for k in bases.kids if k.type != "comment"] if bases is not None and bases.type == "tuple" else []
        base = self.quiet(kids[0]) if len(kids) == 1 else ("?",)
        plain = c == ("type",) and pos[2].type == "dictionary" and not pos[2].kids  # adds and replaces nothing
        return (*base, "<sub>" if plain else "<sub?>") if base[0][0] not in "?#" else None

    @staticmethod
    def passed(given: list[Chain], named: dict[str, Chain]) -> list:
        """The arguments of which something is known, for the parameters that receive them."""
        known = lambda c: None if c[0][0] in "?#" else list(c)  # noqa: E731
        pos, kw = [known(c) for c in given], {k: x for k, c in sorted(named.items()) if (x := known(c))}
        while pos and pos[-1] is None:
            pos.pop()
        return [[pos, kw]] if pos or kw else []

    def alembic(self, op: str, t: T, pos: list[T], kw: dict[str, T]) -> None:
        """Schema operations of Alembic, in the form that SQL migrations have."""
        names = [self.d.string(p) if p.type == "string" else None for p in pos]
        if not names or not names[0] or "downgrade" in self.scope.qual.split("."):
            return
        table, second = names[0].lower(), names[1].lower() if len(names) > 1 and names[1] else None
        cols: dict[str, str] = {}
        whole = True
        for p in pos[1:]:
            args = p.get("arguments") if p.type == "call" else None
            maker = self.d.text(p.get("function") or p).split(".")[-1]
            if args is not None and args.kids and maker == "Column" and args.kids[0].type == "string":
                cols[(self.d.string(args.kids[0]) or "").lower()] = tidy(", ".join(self.d.text(a) for a in args.kids[1:]), 160)
            elif not maker.endswith(("Constraint", "Index")) and p.type != "string":
                whole = False
        ln, end = self.d.line(t), self.d.end_line(t)
        ops: list[dict] = []
        if op == "create_table":
            refs = re.findall(r"ForeignKey(?:Constraint)?\([^)]*?['\"](\w+)\.\w+['\"]", self.d.text(t))
            ops = [{"op": "create", "t": table, "cols": cols, "refs": [r.lower() for r in refs], **({} if whole else {"open": True})}]
        elif op == "drop_table":
            ops = [{"op": "droptable", "t": table}]
        elif op == "rename_table" and second:
            ops = [{"op": "renametable", "t": table, "to_name": second}]
        elif op == "add_column":
            ops = [{"op": "add", "t": table, "col": c, "def": d} for c, d in cols.items()]
        elif op == "drop_column" and second:
            ops = [{"op": "drop", "t": table, "col": second}]
        elif op == "alter_column" and second:
            new = self.d.string(kw["new_column_name"]) if "new_column_name" in kw and kw["new_column_name"].type == "string" else None
            rest = ", ".join(f"{k}={self.d.text(v)}" for k, v in kw.items() if not k.startswith("existing_") and k != "new_column_name")
            if rest:
                ops.append({"op": "alter", "t": table, "col": second, "def": tidy(rest, 160)})
            if new:
                ops.append({"op": "rename", "t": table, "col": second, "def": f"to {new}"})
        self.f.data.setdefault("sql", []).extend({**o, "ln": ln, "end": end} for o in ops)

    def special_call(self, t: T, c: Chain, pos: list[T], kw: dict[str, T]) -> None:
        last = c[-1].lstrip(".")
        env = self.env_call(c)
        if env is None and last in ("get", "pop", "setdefault") and len(c) > 1 and self.env_call(c[:-1]) == "environ":
            env = "getenv"
        if env == "getenv" and pos and pos[0].type == "string":
            dflt = pos[1] if len(pos) > 1 else kw.get("default")
            self.read_config(self.d.string(pos[0]), t, self.d.text(dflt) if dflt else None, False)
        if len(c) < 2:
            return
        if c[0] == "op" and len(c) == 2 and last in ALEMBIC:
            self.alembic(last, t, pos, kw)
        src = self.scope.qual
        if last.startswith("assert") and self.scope.kind == "func":
            self.scope.asserts += 1
        elif last in ("raises", "warns") and c[0] == "pytest":
            self.scope.asserts += 1
        elif last in ("include_router", "register_blueprint", "mount") and (pos or kw):
            child = pos[-1] if last == "mount" and len(pos) > 1 else pos[0] if pos else kw.get("router")
            pre = kw.get("prefix") or kw.get("url_prefix") or (pos[0] if last == "mount" else None)
            if child is not None:
                self.f.mounts.append({"s": src, "c": list(self.quiet(child)), "r": list(c[:-1]),
                                      "p": (self.url(pre) if pre else "") or ""})  # fmt: skip
        elif last in ("add_api_route", "add_url_rule") and pos:
            h = kw.get("endpoint") if last == "add_api_route" else kw.get("view_func")
            h = h or (pos[1] if last == "add_api_route" and len(pos) > 1 else pos[2] if len(pos) > 2 else None)
            if h is not None and self.url(pos[0]) is not None:
                self.f.endpoints.append({"s": src, "h": list(self.quiet(h)), "m": self.methods(kw), "p": self.url(pos[0]),
                                         "r": list(c[:-1]), "ln": self.d.line(t)})  # fmt: skip
        elif last in HTTP or last in ("request", "websocket_connect"):
            i = 1 if last == "request" else 0
            arg = pos[i] if len(pos) > i else kw.get("url")
            u = self.url(arg) if arg is not None else None
            if u and re.match(r"(https?://|/|\{\}/)", u):
                m = "WEBSOCKET" if last == "websocket_connect" else last.upper()
                if last == "request":
                    m = (self.d.string(pos[0]) or "GET").upper() if pos and pos[0].type == "string" else "GET"
                self.f.requests.append({"s": src, "m": m, "p": u, "r": list(c[:-1]), "ln": self.d.line(t)})

    def quiet(self, t: T) -> Chain:
        """Chain of an expression that was already visited, without recording its references again."""
        n, r = len(self.f.refs), len(self.f.requests)
        links = len(self.f.links)
        c = self.visit(t) or ("?",)
        del self.f.refs[n:], self.f.requests[r:], self.f.links[links:]
        return c

    def methods(self, kw: dict[str, T]) -> list[str]:
        m = kw.get("methods")
        found = [self.d.string(k) for k in m.kids if k.type == "string"] if m else []
        return [x.upper() for x in found if x] or ["GET"]

    # -- annotations -------------------------------------------------------------------

    def annotation(self, t: T | None) -> str | None:
        if t is None:
            return None
        text = tidy(self.d.text(t))
        self.type_refs(t)
        return text

    def type_refs(self, t: T) -> None:
        if t.type == "string":
            for name in re.findall(r"[A-Za-z_][\w.]*", self.d.string(t) or ""):
                self.emit("type", tuple([name.split(".")[0], *("." + p for p in name.split(".")[1:])]), t)
        elif t.type in ("identifier", "attribute"):
            c = self.visit(t)
            if c and c[0] not in "?#":
                self.emit("type", c, t)
        elif t.type == "subscript" or t.type == "generic_type":
            head = t.kids[0] if t.kids else None
            for k in t.kids:
                # Literal["a"] holds values, and only the first argument of Annotated is a type
                if k is not head and head is not None and self.d.text(head).split(".")[-1] == "Literal":
                    break
                self.type_refs(k)
        elif t.type == "call":
            self.use(t)
        else:
            for k in t.kids:
                self.type_refs(k)

    # -- bindings ----------------------------------------------------------------------

    def bind(self, name: str, value: Chain | None, typed: bool = False) -> None:
        sc = self.scope
        if sc.kind == "module" or name in sc.nonlocal_:
            names = self.f.data.setdefault("other_names", [])
            if name not in names:
                names.append(name)
        v = None if value is None or value[0] in "?" else list(value)
        if name in sc.nonlocal_:
            self.rebinds.append((sc.nonlocal_[name], name, v))
        if sc.kind != "func" or name in sc.nonlocal_:
            return
        if typed:
            sc.typed.add(name)
            sc.table[name] = [list(value) if value else None]
            return
        vals = sc.table.setdefault(name, [])
        if v not in vals and (v or name not in sc.typed):  # an unknown value still has the declared type
            vals.append(v)

    def bind_pattern(self, left: T | None, value: Chain | None) -> None:
        if left is None:
            return
        if left.type == "identifier":
            self.bind(self.d.text(left), value)
        elif left.type in ("attribute", "subscript"):
            self.visit(left)
        else:
            parts = self.parts(left) if value and value[0][0] not in "?#" else []
            for i, k in enumerate(parts or left.kids):
                self.bind_pattern(k, (*value, f"<#{i}>") if parts else None)

    def set_attr(self, left: T, value: Chain | None, ann: str | None) -> bool:
        """``self.x = ...`` inside a method: remember how the attribute can be typed."""
        obj, attr = left.get("object"), left.get("attribute")
        if self.scope.kind != "func" or not self.scope.cls or obj is None or attr is None or obj.type != "identifier":
            return False
        if self.scope.table.get(self.d.text(obj)) not in ([["@self"]], [["@cls"]]):
            return False
        name = self.d.text(attr)
        entries = self.f.attr_types.setdefault(self.scope.cls, {}).setdefault(name, [])
        v = None if value is None or value[0] in "?" else list(value)
        entry = [self.scope.qual, [":" + ann] if ann else v]
        if ann:
            entries.insert(0, entry)
        elif entry not in entries:
            entries.append(entry)
        return True

    def v_assignment(self, t: T) -> Chain | None:
        c = self.assignment(t)
        self.sql_assign(t.get("left"), t.get("right"))
        return c

    def assignment(self, t: T) -> Chain | None:
        left, right, typ = t.get("left"), t.get("right"), t.get("type")
        sc = self.scope
        if left is None:
            return None
        if sc.kind != "func" and left.type == "identifier":
            self.variable(t, left, right, typ)
            return None
        ann = self.annotation(typ)
        value: Chain | None = None
        if right is not None:
            value = self.visit(right) if right.type == "assignment" else self.use(right)
            if right.type == "none":
                value = ("#none",)
            value = value or ("?",)
        if left.type == "identifier":
            if ann:
                self.bind(self.d.text(left), (":" + ann,), typed=True)
            elif value is not None:
                name = self.d.text(left)
                if sc.join(name) in self.syms and right.type == "call" and name in [self.d.text(a) for a in right.get("arguments").kids]:
                    value = (name,)  # f = wrap(f): taken for f, as with a decorator
                self.bind(name, value)
        elif left.type == "attribute":
            c = self.visit(left)
            self.implicit(c, left, "<set>")
            if not self.set_attr(left, value, ann):
                if c and c[0] not in "?#":
                    self.emit("ref", c, left, "write")
        else:
            parts = [k for k in left.kids if k.type != "comment"]
            sides = right.kids if right is not None and right.type in ("tuple", "expression_list", "list") else []
            if len(sides) == len(parts) and not any("splat" in k.type for k in [*parts, *sides]):  # a, b = x, y
                for k, v in zip(parts, sides):
                    c = ("#none",) if v.type == "none" else self.quiet(v)
                    if k.type == "attribute":
                        self.visit(k)
                        self.set_attr(k, c, None)
                    else:
                        self.bind_pattern(k, c if k.type == "identifier" else None)
            else:
                for i, k in enumerate(parts):
                    c = (*value, f"<#{i}>") if value and value[0][0] not in "?#" and not any("splat" in x.type for x in parts) else None
                    self.bind_pattern(k, c if k.type == "identifier" else None)
                    if k.type == "attribute":
                        self.set_attr(k, c, None)
            if sc.kind != "func":
                for k in left.kids:
                    if k.type == "identifier":
                        self.variable(t, k, None, None)
                        sym = self.syms[sc.join(self.d.text(k))]
                        sym["attrs"]["expr"] = redact("", tidy(self.d.text(right), 200)) if right is not None else ""
                        sym["body_hash"] = self.d.hash(left, right)
        return value

    def v_augmented_assignment(self, t: T) -> None:
        c = self.use(t.get("left"))
        self.use(t.get("right"))
        self.sql_extend(t.get("left"), t.get("right"))
        name = BINARY.get(self.d.text(t.get("operator")).rstrip("=")) if t.get("operator") is not None else None
        if name:
            self.implicit(c, t, f"__i{name}__", f"__{name}__")
        if (left := t.get("left")) is not None and left.type == "identifier" and self.scope.kind == "func":
            v = self.result((c, f"__i{name}__"), (c, f"__{name}__")) if name else ("?",)
            vals = self.scope.table.setdefault(self.d.text(left), [])
            vals += [x for x in (None, list(v) if v[0] != "?" else None) if x not in vals]

    def v_for_statement(self, t: T) -> None:
        it = self.use(t.get("right"))
        self.implicit(it, t, "__iter__", "__aiter__")
        self.implicit((*it, ".__iter__", "()"), t, "__next__")
        self.bind_pattern(t.get("left"), self.element(it))
        for f in ("body", "alternative"):
            if (b := t.get(f)) is not None:
                self.visit(b)

    def v_with_item(self, t: T) -> None:
        for k in t.kids:
            if k.type == "as_pattern":
                self.visit(k)
            else:
                self.implicit(self.use(k), t, "__enter__", "__exit__", "__aenter__", "__aexit__")

    def v_as_pattern(self, t: T) -> None:
        val = t.kids[0]
        c = self.use(val)
        self.implicit(c, t, "__enter__", "__exit__", "__aenter__", "__aexit__")
        target = t.get("alias")
        parent_except = getattr(self, "_in_except", False)
        if target is not None and target.kids:
            tgt = target.kids[0]
            if parent_except:
                self.bind_pattern(tgt, (*c, "()") if c[0] not in "?#" and val.type in ("identifier", "attribute") else None)
            else:
                self.bind_pattern(tgt, (*c, "<enter>") if c[0] not in "?#" else None)

    def v_except_clause(self, t: T) -> None:
        for k in t.kids:
            if k.type == "as_pattern":
                self._in_except = True
                self.v_as_pattern(k)
                self._in_except = False
            else:
                # grammar versions differ: "except E as e" may put the alias in its own field
                if k.field == "alias":
                    self.bind_pattern(k, None)
                else:
                    self.use(k)

    v_except_group_clause = v_except_clause

    def v_case_pattern(self, t: T) -> None:
        # A bare name in a pattern captures, it does not refer; classes and dotted names refer.
        def walk(p: T) -> None:
            if p.type == "class_pattern" and p.kids:
                self.use(p.kids[0])
                for k in p.kids[1:]:
                    walk(k)
            elif p.type == "keyword_pattern":
                for k in p.kids[1:]:
                    walk(k)
            elif p.type == "dotted_name" and len(p.kids) > 1:
                self.use(p)
            elif p.type in ("identifier", "dotted_name"):
                self.bind(self.d.text(p), None)
            else:
                for k in p.kids:
                    walk(k)

        for k in t.kids:
            walk(k)

    def v_dotted_name(self, t: T) -> Chain:
        parts = [self.d.text(k) for k in t.kids]
        return (*self.lookup(parts[0]), *("." + p for p in parts[1:])) if parts else ("?",)

    def v_global_statement(self, t: T) -> None:
        for k in t.kids:
            if k.type == "identifier":
                self.scope.nonlocal_[self.d.text(k)] = ""

    def v_nonlocal_statement(self, t: T) -> None:
        for k in t.kids:
            if k.type == "identifier":
                name, s = self.d.text(k), self.scope.qual.rpartition(".")[0]
                while s and name not in self.f.locals.get(s, {}):
                    s = s.rpartition(".")[0]
                if s:
                    self.scope.nonlocal_[name] = s

    def rebind(self) -> None:
        """Assignments made through global and nonlocal reach names that others read."""
        for scope, name, v in self.rebinds:
            if scope:
                table = self.f.locals[scope].setdefault(name, [])
            elif name in self.syms and self.syms[name]["kind"] != "variable":
                table = self.f.data.setdefault("replaced", {}).setdefault(name, [])
            else:
                table = self.f.locals.setdefault("=", {}).setdefault(name, [])
            if v not in table:
                table.append(v)

    def v_return_statement(self, t: T) -> None:
        c = self.use(t.kids[-1]) if len(t.kids) > 1 else None
        if self.scope.kind == "func" and c is not None and t.kids[-1].type != "none":
            self.returned(c)

    def v_yield(self, t: T) -> Chain:
        c = self.use(t.kids[-1]) if len(t.kids) > 1 else None
        if self.scope.kind == "func" and c is not None and t.kids[1].type != "from":
            self.returned(c)
        return ("?",)

    def returned(self, c: Chain) -> None:
        vals = self.f.returns.setdefault(self.scope.qual, [])
        v = None if c[0] == "?" else list(c)
        if v not in vals:
            vals.append(v)

    def v_raise_statement(self, t: T) -> None:
        for i, k in enumerate(k for k in t.kids if k.type not in ("raise", "from")):
            c = self.use(k)
            if i:
                continue
            # "raise err" names a variable: report the type it was bound to, if that is known
            local = self.scope.table.get(c[0]) if len(c) == 1 else None
            for ch in [c] if local is None else [x for x in local if x and x[-1] == "()"]:
                name = "".join(p for p in ch if p != "()")
                if ch[0][0] not in "?#@:" and name not in self.scope.raises:
                    self.scope.raises.append(name)

    def v_assert_statement(self, t: T) -> None:
        self.scope.asserts += 1
        for k in t.kids:
            self.use(k)

    # -- imports -----------------------------------------------------------------------

    def add_import(self, module: str, level: int, name: str | None, alias: str, t: T) -> None:
        self.f.imports.append({"m": module, "l": level, "n": name, "a": alias, "s": self.scope.qual, "ln": self.d.line(t)})
        if self.scope.kind == "func":
            self.scope.table.pop(alias, None)

    def v_import_statement(self, t: T) -> None:
        self.hide(t)
        for k in t.all("name"):
            if k.type == "aliased_import":
                mod, alias = self.d.text(k.get("name")), self.d.text(k.get("alias"))
                self.add_import(mod, 0, None, alias, k)
            else:
                mod = self.d.text(k)
                alias = mod.split(".")[0]
                self.add_import(mod, 0, None, "" if "." in mod else alias, k)
                if "." in mod:  # binds only the first component, but loads all of them
                    self.add_import(alias, 0, None, alias, k)
            if mod == "os":
                self.env_names[alias] = "os"

    def hide(self, t: T) -> None:
        """Plain imports are compared by what they bind (see diff.py), so that adding one is not a body
        change. An import inside a function, a class or a branch is part of the code around it."""
        if id(t) in self.plain:
            t.skip = True
            self.d.spans.append((t.start, t.end, IMPORTS))

    def v_import_from_statement(self, t: T) -> None:
        self.hide(t)
        m = t.get("module_name")
        if m is None:
            return
        level, mod = 0, self.d.text(m)
        if m.type == "relative_import":
            level = len(mod) - len(mod.lstrip("."))
            mod = mod[level:].strip()
        if t.first("wildcard_import"):
            self.add_import(mod, level, "*", "*", t)
        for k in t.all("name"):
            name = self.d.text(k.get("name")) if k.type == "aliased_import" else self.d.text(k)
            alias = self.d.text(k.get("alias")) if k.type == "aliased_import" else name
            self.add_import(mod, level, name, alias, k)
            if mod == "os" and name in ("environ", "getenv"):
                self.env_names[alias] = name

    def v_future_import_statement(self, t: T) -> None:
        pass  # changes how the whole module is compiled, so it stays part of the module's code

    # -- definitions -------------------------------------------------------------------

    def variable(self, t: T, left: T, right: T | None, typ: T | None) -> None:
        sc, name = self.scope, self.d.text(left)
        qual = sc.join(name)
        ann = self.annotation(typ)
        prev, sc.bound = sc.bound, qual
        if sc.kind == "class" and (typ is not None or self.cls_info[sc.qual]["fieldlike"]):
            sc.bound = ""
        value = self.use(right) if right is not None else None
        sc.bound = prev
        if right is not None and right.type == "assignment":  # a = b = 1
            value = None
        known = list(value) if value and value[0] not in "?#" else None
        types = [":" + ann] if ann and not (known and ann.split(".")[-1] == "TypeAlias") else known
        text = self.d.text(right) if right is not None else None
        if sc.kind == "class":
            info = self.cls_info[sc.qual]
            if types:
                outer = sc.qual.rpartition(".")[0]  # "Unit = Unit" in a class takes the outer one
                self.f.attr_types.setdefault(sc.qual, {}).setdefault(name, []).append([outer if types[0] == name else sc.qual, types])
            is_col = bool(text and COLUMN.search(text))
            if name in ("__tablename__", "__table_name__") and right is not None and right.type == "string":
                info["table"] = self.d.string(right)
            if ann is not None or is_col or info["fieldlike"]:
                if ann and ann.split("[")[0].split(".")[-1] == "ClassVar":
                    pass
                elif name != "model_config" and not name.startswith("__"):
                    info["fields"][name] = ann or ("" if info["enum"] else tidy(text or "", 200))
                    if info["enum"] or (is_col and ann):
                        info["fields"][name] = tidy(f"{ann} = {text}" if ann else text or "", 200)
                    if right is not None and not info["enum"] and not is_col and tidy(text or "") not in ("...", "Field(...)"):
                        info["defaults"][name] = redact(name, tidy(text or "", 120))
                    if is_col:
                        info["columns"] = True
                        for ref in re.findall(r"ForeignKey\(\s*['\"](\w+)\.", text or ""):
                            self.f.links.append([sc.qual, f"table:{ref.lower()}", "references", self.d.line(t), {"via": "foreign_key"}])
                    t.skip = False
                    info["field_hash"].append(self.d.hash(left, typ, right))
                    return
        t.skip = True
        self.own(qual, t, left)
        attrs: dict = {}
        if ann:
            attrs["annotation"] = ann
        if self.unreal:
            attrs["typing_only"] = True
        literal = right is not None and self.is_literal(right)
        if text == "object.__new__":
            self.makers.add((name,))
        if right is not None and not literal:
            attrs["expr"] = redact(name, tidy(text or "", 200))
        if right is not None and right.type == "call":
            self.router_prefix(right, attrs)
        if types:
            self.f.locals.setdefault("=", {}).setdefault(qual, []).append(types)
            if sc.kind == "class" and types[-1] == "()":
                self.f.data.setdefault("made", {}).setdefault(sc.qual, []).append(name)
        elif right is not None and right.type != "none":
            self.f.locals.setdefault("=", {}).setdefault(qual, []).append(None)
        if name in ("revision", "down_revision") and not sc.qual and right is not None and right.type in ("string", "none"):
            self.f.data.setdefault("revision", {})[name] = self.d.string(right) if right.type == "string" else None
        if name == "pytestmark":
            self.used_fixtures([text or ""], attrs)
        if name == "__all__" and right is not None and not sc.qual:
            for k in right.kids:
                if k.type == "string" and self.d.string(k):
                    self.f.exports.append({"n": self.d.string(k), "o": self.d.string(k), "m": None, "ln": self.d.line(k)})
        toks: list[str] = []
        if right is not None:
            self.d.canon(right, toks)
        old = self.syms.get(qual)
        sym = {
            "kind": "variable", "name": name, "qualname": qual, "start_line": self.d.line(t),
            "end_line": self.d.end_line(t), "signature": None, "fields": {}, "doc": None,
            "value": redact(name, tidy(text or "")) if literal else None,
            "sig_hash": digest("var", self.d.hash(typ)), "body_hash": digest(*toks),
            "is_public": sc.public and not (name.startswith("_") and not name.endswith("__")),
            "complexity": 0, "attrs": attrs, "sketch": sketch(toks),
        }  # fmt: skip
        if old is not None and old["kind"] != "variable":  # f = decorate(f): keep the function, note the rebinding
            old["body_hash"] = digest(old["body_hash"], sym["body_hash"])
            old["attrs"]["rebound"] = True
            old["at"].append(sym["start_line"])
            if right is None or not re.search(rf"\b{re.escape(name)}\b", text or ""):  # not a wrapper around the old value
                self.f.data.setdefault("replaced", {}).setdefault(qual, []).append(types)
            return
        self.add_symbol(sym)

    def own(self, qual: str, t: T, name: T) -> None:
        self.d.spans += [(t.start, t.end, qual), (name.start, name.end, None)]

    @staticmethod
    def used_fixtures(texts: list[str], attrs: dict) -> None:
        names = [n for x in texts for args in re.findall(r"\busefixtures\(([^)]*)\)", x) for n in re.findall(r"['\"](\w+)['\"]", args)]
        if names:
            attrs["usefixtures"] = names

    def router_prefix(self, call: T, attrs: dict) -> None:
        fn, args = call.get("function"), call.get("arguments")
        name = self.d.text(fn).split(".")[-1] if fn else ""
        if name in ("APIRouter", "Blueprint", "FastAPI", "Flask") and args is not None:
            attrs["router"] = ""
            for a in args.kids:
                if a.type == "keyword_argument" and self.d.text(a.get("name")) in ("prefix", "url_prefix"):
                    attrs["router"] = self.url(a.get("value")) or ""

    def is_literal(self, t: T) -> bool:
        if t.type == "string":
            return not any(k.type == "interpolation" for k in t.kids)
        if t.type in CONTAINER:
            return all(self.is_literal(k) for k in t.kids if k.type not in ("-", "+", "~", "not"))
        return t.type in LITERAL

    def v_decorated_definition(self, t: T) -> None:
        d = t.get("definition")
        decos = [k for k in t.kids if k.type == "decorator"]
        if d is None:
            return
        t.skip = True
        self.definition(d, t, decos)

    def v_function_definition(self, t: T) -> None:
        t.skip = True
        self.definition(t, t, [])

    v_class_definition = v_function_definition

    def definition(self, d: T, outer: T, decos: list[T]) -> None:
        name_t = d.get("name")
        if name_t is None:
            return
        if d.type == "class_definition":
            self.klass(d, outer, decos, self.d.text(name_t))
        else:
            self.function(d, outer, decos, self.d.text(name_t))

    def docstring(self, body: T | None) -> str | None:
        first = body.kids[0] if body and body.kids else None
        if first is not None and first.type == "expression_statement" and len(first.kids) == 1:
            s = first.kids[0]
            if s.type in ("string", "concatenated_string") and self.d.text(s)[:1] not in "bBfF":
                first.skip = True
                self.d.spans.append((first.start, first.end, None))
                import inspect

                return (inspect.cleandoc(self.d.string(s) or "") if s.type == "string" else self.d.text(s))[:2000]
        return None

    def decorators(self, decos: list[T]) -> tuple[list[str], list[str], list[T]]:
        """Texts, short names of interface-changing ones, and the rest (which count as behaviour)."""
        texts, iface, rest = [], [], []
        for k in decos:
            text = tidy(self.d.text(k)[1:].strip(), 200)
            texts.append(text)
            short = re.split(r"[(]", text)[0].split(".")[-1]
            if short in INTERFACE_DECORATORS:
                iface.append(short)
        # One bare interface decorator is fully described by its name in the signature hash. Arguments
        # (frozen=True, scope="session", a route's dependencies) and the order of several are behaviour.
        if not (len(decos) == 1 and iface and "(" not in texts[0]):
            rest = decos
        return texts, iface, rest

    def function(self, d: T, outer: T, decos: list[T], name: str) -> None:
        sc = self.scope
        qual = sc.join(name)
        texts, iface, rest = self.decorators(decos)
        accessor = iface[-1] if iface and iface[-1] in ("setter", "getter", "deleter") else None
        in_class = sc.kind == "class"
        is_public = sc.public and sc.kind != "func" and (not name.startswith("_") or (name.startswith("__") and name.endswith("__")))
        inner = Scope(qual, "func", sc.qual if in_class else sc.cls if sc.kind == "func" else "", False)
        if qual in self.f.locals:  # a second definition of the same name shares the table
            inner.table = self.f.locals[qual]
        self.f.locals[qual] = inner.table
        body = d.get("body")
        doc = self.docstring(body)
        returns = d.get("return_type")
        prev_scope, prev_subst = self.scope, self.subst
        self.subst = []
        for k in decos:  # evaluated in the enclosing scope, but the function depends on them
            prev_bound, sc.bound = sc.bound, qual
            self.decorator(k, qual)
            sc.bound = prev_bound
        self.scope = inner
        params, sig_parts = self.params(d.get("parameters"), in_class and "staticmethod" not in iface, "classmethod" in iface)
        ret_text = self.annotation(returns)
        self.visit_body(body)
        self.scope, self.subst = prev_scope, prev_subst
        toks: list[str] = []
        cx = 1
        if body is not None:
            cx += self.d.canon(body, toks)
        for k in rest:
            self.d.canon(k, toks)
        is_async = any(k.type == "async" for k in d.kids)
        attrs: dict = {}
        if sc.kind == "func":
            attrs["nested"] = True
        if accessor:
            attrs["accessor"] = accessor
        for flag in ("staticmethod", "classmethod", "property", "abstractmethod", "contextmanager", "fixture"):
            if flag in iface or (flag == "property" and "cached_property" in iface) or (
                flag == "contextmanager" and "asynccontextmanager" in iface):  # fmt: skip
                attrs[flag] = True
        if any(x.split(".")[-1] == "overload" for x in texts):
            attrs["overload"] = True
        if self.unreal:
            attrs["typing_only"] = True
        if inner.asserts:
            attrs["assertions"] = inner.asserts
        if any(k.type == "yield" for k in self.shallow(body)):
            attrs["generator"] = True
        if inner.raises == ["NotImplementedError"] and cx == 1:
            attrs["abstractmethod"] = True
        if "fixture" in iface and any(re.search(r"\bautouse\s*=\s*True", x) for x in texts):
            attrs["autouse"] = True
        self.used_fixtures(texts, attrs)
        self.own(qual, outer, d.get("name") or d)
        if not accessor:
            self.define(qual, "function", outer, digest(*toks))
        self.add_symbol({
            "kind": "method" if in_class else "function", "name": name, "qualname": qual,
            "start_line": self.d.line(outer), "end_line": self.d.end_line(outer),
            "signature": {"params": params, "returns": ret_text, "raises": inner.raises, "is_async": is_async, "decorators": texts},
            "fields": {}, "value": None, "doc": doc,
            "sig_hash": digest("fn", is_async, iface, self.d.hash(returns), *sig_parts),
            "body_hash": digest(*toks), "is_public": is_public, "complexity": cx, "attrs": attrs, "sketch": sketch(toks),
        })  # fmt: skip

    def shallow(self, t: T | None):
        """Nodes of a body without entering nested definitions."""
        todo = [t] if t else []
        while todo:
            n = todo.pop()
            yield n
            todo += [k for k in n.kids if k.type not in ("function_definition", "class_definition", "lambda")]

    def visit_body(self, body: T | None) -> None:
        for k in body.kids if body else []:
            if not k.skip:
                self.visit(k)

    def decorator(self, k: T, qual: str) -> None:
        expr = k.kids[-1] if k.kids else None
        if expr is None:
            return
        n = len(self.f.requests)
        c = self.visit(expr) or ("?",)  # decorating is calling
        if c[0][0] not in "?#" and c[0] not in INTERFACE_DECORATORS:
            self.emit("call", c, expr, [1, [], 0, "decorator", None, [[[qual.rpartition(".")[2]]], {}]])
            self.f.data.setdefault("wrapped", {}).setdefault(qual, []).append(list(c))
            if self.scope.kind == "func":  # the enclosing function is what runs a decorator on a function inside it
                self.f.refs.append([self.scope.qual, "call", list(c), self.d.line(expr), [1, [], 0, "decorator"], self.scope.qual])
        if c[-1] == "()" and c[-2].lstrip(".") == "parametrize":
            self.parametrized(expr, qual)
        del self.f.requests[n:]  # @app.get("/x") declares an endpoint, it does not request one
        if expr.type != "call":
            return
        fn, args = expr.get("function"), expr.get("arguments")
        if fn is None or fn.type != "attribute" or args is None:
            return
        verb = self.d.text(fn.get("attribute"))
        pos = [a for a in args.kids if a.type != "keyword_argument"]
        kw = {self.d.text(a.get("name")): a.get("value") for a in args.kids if a.type == "keyword_argument"}
        path = pos[0] if pos else kw.get("path") or kw.get("rule")
        p = self.url(path) if path is not None else None
        if p is None or (p and not p.startswith("/")):
            return
        if verb in HTTP:
            methods = [verb.upper()]
        elif verb in ("route", "api_route"):
            methods = self.methods(kw)
        elif verb == "websocket":
            methods = ["WEBSOCKET"]
        else:
            return
        ep = {"s": qual, "h": None, "m": methods, "p": p, "r": list(self.quiet(fn.get("object"))), "ln": self.d.line(k)}
        if "response_model" in kw:
            ep["response_model"] = tidy(self.d.text(kw["response_model"]))
            self.emit("type", self.quiet(kw["response_model"]), k)
        self.f.endpoints.append(ep)

    def parametrized(self, call: T, qual: str) -> None:
        """@pytest.mark.parametrize("a,b", [(f, 1), (g, 2)]) says what a and b are."""
        args = [a for a in call.get("arguments").kids if a.type not in ("comment", "keyword_argument")] if call.get("arguments") else []
        if len(args) < 2 or args[1].type not in ("list", "tuple"):
            return
        names = re.split(r"\s*,\s*", self.d.string(args[0]).strip()) if args[0].type == "string" and self.d.string(args[0]) else [
            self.d.string(k) or "" for k in args[0].kids if k.type == "string"]  # fmt: skip
        for row in args[1].kids:
            if row.type == "call" and row.get("arguments") is not None:  # pytest.param(f, 1, id="...")
                cells = [a for a in row.get("arguments").kids if a.type not in ("comment", "keyword_argument")]
            else:
                cells = [row] if len(names) == 1 else row.kids if row.type in ("tuple", "list") else []
            for name, cell in zip(names, cells):
                c = self.quiet(cell)
                vals = self.f.data.setdefault("given", {}).setdefault(f"{qual}|{name}", [])
                if c[0][0] not in "?#" and list(c) not in vals:
                    vals.append(list(c))

    def params(self, t: T | None, bound: bool, is_cls: bool) -> tuple[list[dict], list[str]]:
        out: list[dict] = []
        parts: list[str] = []
        table = self.scope
        kw_only = False
        for p in t.kids if t else []:
            ty = p.type
            if ty == "keyword_separator" or ty == "*":
                kw_only = True
                parts.append("*")
                continue
            if ty == "positional_separator" or ty == "/":
                for q in out:
                    q["kind"] = "positional_only" if q["kind"] == "positional" else q["kind"]
                parts.append("/")
                continue
            name_t = p if ty in ("identifier", "list_splat_pattern", "dictionary_splat_pattern") else p.get("name") or (p.kids[0] if p.kids else p)
            kind = "keyword" if kw_only else "positional"
            star = name_t if name_t.type in ("list_splat_pattern", "dictionary_splat_pattern") else p
            if star.type == "list_splat_pattern":
                kind, kw_only = "vararg", True
            elif star.type == "dictionary_splat_pattern":
                kind = "kwarg"
            names = self.names_in(name_t)
            if not names:
                continue
            name = names[0]
            ann_t, dflt = p.get("type"), p.get("value")
            ann = self.annotation(ann_t)
            given = self.use(dflt) if dflt is not None else None
            if bound and not out and kind == "positional":
                table.table[name] = [["@cls" if is_cls else "@self"]]
                table.typed.add(name)
            elif ann and kind in ("positional", "keyword"):
                self.bind(name, (":" + ann,), typed=True)
            elif kind in ("positional", "keyword"):
                self.bind(name, (f"@p:{name}",))
                if given and given[0][0] not in "?#":
                    self.bind(name, given)
            else:
                self.bind(name, None)
            out.append({"name": name, "annotation": ann, "kind": kind, "required": dflt is None and kind in ("positional", "keyword"),
                        "default": redact(name, tidy(self.d.text(dflt))) if dflt is not None else None})  # fmt: skip
            parts.append(digest(name, kind, self.d.hash(ann_t, dflt)))
        return out, parts

    def klass(self, d: T, outer: T, decos: list[T], name: str) -> None:
        sc = self.scope
        qual = sc.join(name)
        texts, iface, rest = self.decorators(decos)
        supers = d.get("superclasses")
        bases: list[str] = []
        info = {"fields": {}, "defaults": {}, "table": None, "columns": False, "enum": False, "fieldlike": False, "field_hash": []}
        self.cls_info[qual] = info
        prev_bound, sc.bound = sc.bound, qual
        for k in decos:
            self.decorator(k, qual)
        kwargs = []
        for k in supers.kids if supers else []:
            if k.type == "keyword_argument":
                kwargs.append(tidy(self.d.text(k)))
                self.visit(k)
                if self.d.text(k.get("name")) == "metaclass":
                    c = self.quiet(k.get("value"))
                    if c[0][0] not in "?#":
                        self.f.data.setdefault("metaclass", {})[qual] = list(c)
            else:
                bases.append(tidy(self.d.text(k)))
                target = k.get("value") if k.type == "subscript" else k
                c = self.visit(target)
                if k.type == "subscript":
                    for s in k.all("subscript"):
                        self.type_refs(s)
                if c and c[0] not in "?#":
                    self.emit("inherit", c, k)
        sc.bound = prev_bound
        shorts = [re.split(r"[\[(]", b)[0].split(".")[-1] for b in bases]
        info["enum"] = info["fieldlike"] = any(s in ("Enum", "IntEnum", "StrEnum", "Flag", "IntFlag") for s in shorts)
        model = any(re.search(r"\bmodels\.Model$|\bdb\.Model$", b) for b in bases) or "table=True" in "".join(kwargs).replace(" ", "")
        is_public = sc.public and sc.kind != "func" and not name.startswith("_")
        inner = Scope(qual, "class", qual, is_public)
        body = d.get("body")
        doc = self.docstring(body)
        prev_scope, prev_subst = self.scope, self.subst
        self.scope, self.subst = inner, []
        self.visit_body(body)
        self.scope, self.subst = prev_scope, prev_subst
        attrs: dict = {"bases": bases} if bases else {}
        if sc.kind == "func":
            attrs["nested"] = True
        fields, defaults = info["fields"], info["defaults"]
        # Public instance attributes are part of the interface even without annotations.
        if not info["enum"]:
            for attr, entries in self.f.attr_types.get(qual, {}).items():
                if attr.startswith("_") or attr in fields or qual + "." + attr in self.syms:
                    continue
                scoped = [e for e in entries if e[0] != qual]
                if scoped:
                    first = scoped[0][1]
                    fields[attr] = self.attr_text(scoped[0][0], first)
                    attrs.setdefault("instance_attrs", []).append(attr)
        dataclass_like = "dataclass" in iface or any(x.split("(")[0] in ("define", "attr.s", "attrs.define", "frozen") for x in texts)
        if dataclass_like:
            attrs["dataclass"] = True
        if any(s in ("BaseModel", "SQLModel", "BaseSettings") for s in shorts):
            attrs["pydantic"] = True
        if "BaseSettings" in shorts:
            attrs["settings"] = True
            prefix = re.search(r"env_prefix['\"]?\s*[=:]\s*['\"](\w*)['\"]", self.d.text(d))
            for f in fields:
                key = ((prefix.group(1) if prefix else "") + f).upper()
                self.f.links.append([qual, "config:" + key, "reads_config", self.d.line(d),
                                     {"field": f, "required": f not in defaults}])  # fmt: skip
            attrs["env_prefix"] = prefix.group(1) if prefix else ""
        if defaults:
            attrs["defaults"] = defaults
        if info["enum"]:
            attrs["enum"] = True
        db = model or (info["table"] and fields) or (info["columns"] and "models.Model" in bases)
        if db:
            table = info["table"] or name.lower()
            attrs["table"] = table
            if info["table"] or not any("models.Model" in b for b in bases):
                self.f.links.append([qual, "table:" + table.lower(), "uses_model", self.d.line(outer), {"via": "orm"}])
        toks: list[str] = []
        cx = 1
        for k in body.kids if body else []:
            cx += self.d.canon(k, toks) if not self.is_field(k) else 0
        for k in rest:
            self.d.canon(k, toks)
        if texts:
            attrs["decorators"] = texts
        self.used_fixtures(texts, attrs)
        self.own(qual, outer, d.get("name") or d)
        self.define(qual, "class", outer, digest(*toks, *map(str, fields.items())))
        self.add_symbol({
            "kind": "db_model" if db else "type" if info["enum"] else "class", "name": name, "qualname": qual,
            "start_line": self.d.line(outer), "end_line": self.d.end_line(outer), "signature": None,
            "fields": fields, "value": None, "doc": doc,
            "sig_hash": digest("cls", bases, kwargs, iface, info["field_hash"], sorted(fields.items())),
            "body_hash": digest(*toks), "is_public": is_public, "complexity": cx, "attrs": attrs,
            "sketch": sketch(toks + [x for f in fields.items() for x in f]),
        })  # fmt: skip

    @staticmethod
    def is_field(k: T) -> bool:
        """Field declarations are interface, so they are fingerprinted there and not as behaviour."""
        inner = k.kids[0] if k.type == "expression_statement" and k.kids else k
        left = inner.get("left") if inner.type == "assignment" else None
        return left is not None and left.type == "identifier"

    def attr_text(self, scope: str, chain: list | None) -> str:
        if not chain:
            return ""
        if chain[0].startswith(":"):
            return chain[0][1:]
        local = self.f.locals.get(scope, {}).get(chain[0]) if len(chain) == 1 else None
        if local and local[0] and local[0][0].startswith(":"):
            return local[0][0][1:]
        if chain[-1] == "()" and chain[0][:1] not in "@#?":
            head = "".join(chain[:-1])
            if head.split(".")[-1][:1].isupper():
                return head
        return ""


_LITERALS = LITERAL | {"list", "tuple", "set", "dictionary", "binary_operator", "comparison_operator", "not_operator",
                       "unary_operator", "expression_list", "slice", "ellipsis"}  # fmt: skip
