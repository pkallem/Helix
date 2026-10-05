"""TypeScript, TSX, JavaScript and JSX facts from tree-sitter."""

from __future__ import annotations

import json
import re

import tree_sitter_javascript
import tree_sitter_typescript
from tree_sitter import Language, Parser

from .base import IMPORTS, Chain, Doc, Facts, T, digest, redact, sketch, tidy
from .python import HTTP, Scope
from .sql import SqlStrings
from .usage import Usage

LANGS = {
    "ts": Language(tree_sitter_typescript.language_typescript()),
    "tsx": Language(tree_sitter_typescript.language_tsx()),
    "js": Language(tree_sitter_javascript.language()),
}
EXT = {".ts": "ts", ".mts": "ts", ".cts": "ts", ".tsx": "tsx", ".js": "js", ".jsx": "js", ".mjs": "js", ".cjs": "js"}
FUNCS = {"arrow_function", "function_expression", "function", "generator_function"}
CLASSES = {"class_declaration", "abstract_class_declaration", "class"}
ELEMENT_CALLBACKS = {"map", "filter", "find", "forEach", "some", "every", "flatMap", "findIndex", "findLast"}
LITERAL = {"string", "number", "true", "false", "null", "undefined", "regex"}
MODIFIERS = frozenset("accessibility_modifier override_modifier readonly declare accessor static abstract".split())
TEST_CALLS = {"it", "test", "specify"}
ROUTER_MAKERS = re.compile(r"^(?:new )?(?:express\.)?(?:express|Router|Hono|fastify|Fastify)\s*(?:<[^>]*>)?\(")


class JsDoc(Doc):
    def string(self, t: T) -> str | None:
        raw = self.text(t)
        if len(raw) < 2:
            return raw
        body = raw[1:-1]
        if "\\" not in body:
            return body
        try:  # JSON decodes the common escapes; anything unusual is compared as written
            return json.loads('"' + re.sub(r"\\'", "'", re.sub(r'(?<!\\)"', '\\"', body)) + '"')
        except ValueError:
            return body


class TypeScriptAnalyzer:
    name = "typescript"
    version = "4"

    def variant(self, path: str) -> str | None:
        return EXT.get("." + path.rsplit(".", 1)[-1]) if "." in path.rsplit("/", 1)[-1] else None

    def analyze(self, data: bytes, variant: str) -> Facts:
        # TypeScript 5 "export type * from" is newer than the grammar. Blanking the keyword keeps offsets.
        data = re.sub(rb"(?m)^(\s*export\s+)type(\s+\*)", rb"\1    \2", data)
        return Visitor(JsDoc(data, Parser(LANGS[variant]).parse(data)), variant).run()


class Visitor(SqlStrings):
    def __init__(self, doc: Doc, variant: str):
        self.d = doc
        self.sql_init()
        self.usage = Usage(doc)
        self.js = variant == "js"
        self.f = Facts(language="javascript" if self.js else "typescript")
        self.scope = Scope("", "module")
        self.subst: list[dict[str, Chain]] = []
        self.syms: dict[str, dict] = {}
        self.describe: list[str] = []
        self.exported: set[str] = set()
        self.param_fields: dict[str, str] = {}
        self.parents: dict[str, str] = {}  # scope -> enclosing scope, where the name does not show it

    def run(self) -> Facts:
        self.visit(self.d.root)
        toks: list[str] = []
        self.d.canon(self.d.root, toks)
        self.f.body_hash = digest(*toks)
        module = bool(self.f.imports or self.f.exports)
        for e in self.f.exports:
            if e["m"] is None and e["n"] != "*":
                self.exported.add(e["o"])
        for q, s in self.syms.items():
            root = q.split(".")[0]
            if s["kind"] == "test" or s["attrs"].get("nested") or s["attrs"].get("hidden"):
                s["is_public"] = False
            else:  # without import/export the file is a script and its top level is global
                s["is_public"] = root in self.exported or not module
        tokens = self.d.token_digests()
        for q, s in self.syms.items():
            s["tokens"] = tokens.get(q, "")
        self.f.data["tokens"] = [tokens.get("", ""), tokens.get(IMPORTS, "")]
        self.f.symbols = list(self.syms.values())
        if self.parents:
            self.f.data["parents"] = self.parents
        if self.d.error_line:
            self.f.error = f"syntax error at line {self.d.error_line}"
        return self.f

    # -- references ------------------------------------------------------------------

    def emit(self, kind: str, chain: Chain, t: T, extra=None) -> None:
        self.f.refs.append([self.scope.bound or self.scope.qual, kind, list(chain), self.d.line(t), extra, self.scope.qual])

    def use(self, t: T | None) -> Chain:
        if t is None:
            return ("?",)
        c = self.visit(t) or ("?",)
        if c[0] not in "?#" and c[-1] not in ("()", "[]", "<iter>"):
            self.emit("ref", c, t)
        return c

    def visit(self, t: T) -> Chain | None:
        h = getattr(self, "v_" + t.type, None)
        if h:
            return h(t)
        for k in t.kids:
            if k.kids or k.type in ("identifier", "shorthand_property_identifier", "this"):
                self.use(k)
        return ("#",) if t.type in LITERAL or t.type in ("array", "object", "binary_expression", "unary_expression") else None

    def v_identifier(self, t: T) -> Chain:
        name = self.d.text(t)
        for frame in reversed(self.subst):
            if name in frame:
                return frame[name]
        return (name,)

    v_shorthand_property_identifier = v_type_identifier = v_identifier

    def v_this(self, t: T) -> Chain:
        return ("@self",) if self.scope.cls else ("?",)

    def v_super(self, t: T) -> Chain:
        return ("@super",)

    def v_property_identifier(self, t: T) -> None:
        return None

    v_predefined_type = v_import_specifier = v_property_identifier

    def v_member_expression(self, t: T) -> Chain:
        c = self.visit(t.get("object")) or ("?",)
        name = self.d.text(t.get("property"))
        full = (*c, "." + name)
        if len(full) == 3 and full[:2] == ("process", ".env") or full[:3] == ("import.meta", ".env") and len(full) == 3:
            if t.field != "left":
                self.read_config(name, t)
        return full

    def v_nested_type_identifier(self, t: T) -> Chain:
        return (*(self.visit(t.kids[0]) or ("?",)), "." + self.d.text(t.kids[-1]))

    v_nested_identifier = v_nested_type_identifier

    def v_meta_property(self, t: T) -> Chain:
        return ("import.meta",)

    def v_subscript_expression(self, t: T) -> Chain:
        c = self.use(t.get("object"))
        i = t.get("index")
        self.use(i)
        if c == ("process", ".env") and i is not None and i.type == "string":
            self.read_config(self.d.string(i), t)
        return (*c, "[]")

    def inner(self, t: T) -> Chain | None:
        return self.visit(t.kids[0]) if t.kids else None

    v_parenthesized_expression = v_non_null_expression = inner

    def v_await_expression(self, t: T) -> Chain | None:
        return self.visit(t.kids[-1])

    def v_as_expression(self, t: T) -> Chain:
        inner = self.use(t.kids[0])
        ann = self.annotation(t.kids[-1]) if len(t.kids) > 1 else None
        if ann == "const" or not ann:
            return inner
        return (":" + ann,)

    def v_satisfies_expression(self, t: T) -> Chain:
        self.v_as_expression(t)
        return self.quiet(t.kids[0])

    def v_ternary_expression(self, t: T) -> Chain:
        for k in t.kids:
            self.use(k)
        return ("?",)

    def v_binary_expression(self, t: T) -> Chain:
        if (plus := t.get("operator")) is not None and plus.type == "+":
            self.sql(t)
        for k in t.kids:
            self.use(k)
        op = t.get("operator")
        return ("?",) if op is not None and op.type in ("||", "&&", "??") else ("#",)

    def v_template_string(self, t: T) -> Chain:
        for k in t.kids:
            if k.type == "template_substitution":
                self.visit(k)
        self.sql(t)
        return ("#",)

    def v_string(self, t: T) -> Chain:
        self.sql(t)
        return ("#",)

    def v_pair(self, t: T) -> None:
        self.use(t.get("value"))
        k = t.get("key")
        if k is not None and k.type == "computed_property_name":
            self.visit(k)

    def read_config(self, key: str | None, t: T, default: str | None = None) -> None:
        if key and re.fullmatch(r"\w+", key) and key not in ("NODE_ENV",):
            attrs = {"required": False} if default is None else {"required": False, "default": redact(key, default)}
            self.f.links.append([self.scope.bound or self.scope.qual, "config:" + key, "reads_config", self.d.line(t), attrs])

    def quiet(self, t: T | None) -> Chain:
        if t is None:
            return ("?",)
        marks = len(self.f.refs), len(self.f.requests), len(self.f.links)
        c = self.visit(t) or ("?",)
        del self.f.refs[marks[0] :], self.f.requests[marks[1] :], self.f.links[marks[2] :]
        return c

    # -- calls -------------------------------------------------------------------------

    def url(self, t: T | None) -> str | None:
        if t is None:
            return None
        if t.type == "string":
            return self.d.string(t)
        if t.type == "template_string":
            return "".join("{}" if k.type == "template_substitution" else self.d.text(k) for k in t.kids)
        return None

    def object_get(self, t: T | None, key: str) -> T | None:
        for k in t.kids if t is not None and t.type == "object" else []:
            if k.type == "pair" and self.d.text(k.get("key")).strip("'\"") == key:
                return k.get("value")
        return None

    def v_new_expression(self, t: T) -> Chain:
        c = self.visit(t.get("constructor")) or ("?",)
        args = t.get("arguments")
        self.arguments(args, c)
        if (ta := t.get("type_arguments")) is not None:
            self.type_refs(ta)
        if c[0] != "#":
            self.emit("call", c, t, [len(args.kids) if args else 0, [], self.has_spread(args), "", self.usage.of(t)])
        return (*c, "()")

    @staticmethod
    def has_spread(args: T | None) -> int:
        return int(any(a.type == "spread_element" for a in args.kids)) if args else 0

    def arguments(self, args: T | None, fn: Chain) -> None:
        if args is None:
            return
        if args.type == "template_string":
            self.sql(args, tagged=True)  # sql`... ${x}` passes x as a parameter
            self.visit(args)
            return
        elem: Chain | None = None
        if len(fn) > 1 and fn[-1][1:] in ELEMENT_CALLBACKS and fn[0] not in "?#":
            elem = (*fn[:-1], "<iter>")
        for a in args.kids:
            if a.type in FUNCS:
                self.closure(a, elem)
            else:
                self.use(a)

    def v_call_expression(self, t: T) -> Chain:
        fn, args = t.get("function"), t.get("arguments")
        if fn is None:
            return ("?",)
        name = self.d.text(fn) if fn.end - fn.start < 60 else ""
        pos = args.kids if args is not None and args.type == "arguments" else []
        if name in ("require", "import") and pos and pos[0].type == "string":
            mod = self.d.string(pos[0]) or ""
            local = "@req:" + mod
            if not any(i["a"] == local for i in self.f.imports):
                self.add_import(mod, "=", local, t)
            return (local,) if name == "require" else ("?",)
        if self.test_call(name, pos, t):
            return ("?",)
        c = self.visit(fn) or ("?",)
        if (ta := t.get("type_arguments")) is not None:
            self.type_refs(ta)
        self.arguments(args, c)
        if name == "expect" or name.startswith("assert"):
            sc = self.scope
            sc.asserts += 1
        if c == ("@super",):
            self.emit("call", ("@super", ".constructor"), t, [len(pos), [], self.has_spread(args)])
            return ("?",)
        if c[0] != "#":
            self.emit("call", c, fn, [len(pos), [], self.has_spread(args), "", self.usage.of(t)])
        self.http(t, c, name, pos)
        last = c[-1].lstrip(".") if len(c) > 1 else ""
        if last in ("filter", "slice", "sort", "reverse", "concat") and c[0] not in "?#":
            return c[:-1]  # still the same kind of collection
        if last in ("find", "at", "pop", "shift", "findLast") and c[0] not in "?#":
            return (*c[:-1], "[]")
        return (*c, "()")

    def http(self, t: T, c: Chain, name: str, pos: list[T]) -> None:
        last = c[-1].lstrip(".")
        ln, s = self.d.line(t), self.scope.qual
        url = self.url(pos[0]) if pos else None
        looks_url = bool(url and re.match(r"(https?://|/|\{\}/)", url))
        if name in ("fetch", "window.fetch", "axios") and looks_url:
            m = self.object_get(pos[1], "method") if len(pos) > 1 else None
            verb = (self.d.string(m) if m is not None and m.type == "string" else "GET") or "GET"
            self.f.requests.append({"s": s, "m": verb.upper(), "p": url, "r": list(c), "ln": ln})
            return
        if len(c) < 2:
            return
        if last == "use" and pos:
            child = pos[-1]
            if child.type in ("identifier", "member_expression", "call_expression"):
                self.f.mounts.append({"s": s, "c": list(self.quiet(child)), "r": list(c[:-1]), "p": (url or "") if len(pos) > 1 else ""})
            return
        verb = {"del": "delete"}.get(last, last)
        if verb not in HTTP and verb != "all":
            return
        recv = list(c[:-1])
        route = None
        fn = t.get("function")
        obj = fn.get("object") if fn is not None else None
        # router.route("/x").get(h).post(h2): walk back to the call that names the path
        while obj is not None and obj.type == "call_expression":
            f2, a2 = obj.get("function"), obj.get("arguments")
            if f2 is not None and f2.type == "member_expression" and self.d.text(f2.get("property")) == "route" and a2 and a2.kids:
                route = self.url(a2.kids[0])
                recv = list(self.quiet(f2.get("object")))
                break
            obj = f2.get("object") if f2 is not None and f2.type == "member_expression" else None
        handler = pos[-1] if pos else None
        callable_ = handler is not None and handler.type in (FUNCS | {"identifier", "member_expression", "call_expression"})
        if route is not None and callable_:
            path = route
        elif looks_url and len(pos) > 1 and callable_ and url and url.startswith("/"):
            path = url
        else:
            if looks_url:
                self.f.requests.append({"s": s, "m": verb.upper(), "p": url, "r": recv, "ln": ln})
            return
        h = None if handler is None or handler.type in FUNCS else list(self.quiet(handler))
        self.f.endpoints.append({"s": s, "h": h, "m": [verb.upper()] if verb != "all" else ["ANY"], "p": path, "r": recv, "ln": ln})

    def test_call(self, name: str, pos: list[T], t: T) -> bool:
        base = name.split(".")[0]
        body = next((a for a in pos[1:] if a.type in FUNCS), None)
        title = self.url(pos[0]) if pos else None
        if body is None or title is None or base not in TEST_CALLS | {"describe", "suite", "context"}:
            return False
        if self.scope.kind == "func" and not self.describe:
            return False
        t.skip = True
        if base not in TEST_CALLS:
            self.describe.append(title)
            self.closure(body, None)
            self.describe.pop()
            return True
        qual = " > ".join([*self.describe, title])
        self.own(qual, t, pos[0])
        prev, prev_subst = self.scope, self.subst
        inner = Scope(qual, "func", "", False)
        if prev.kind == "func":
            self.parents[qual] = prev.qual
        self.f.locals[qual] = inner.table = self.f.locals.get(qual, {})
        self.scope, self.subst = inner, []
        params = body.get("parameters")
        for n in self.names_in(params):
            self.bind(n, None)
        self.visit_block(body.get("body"))
        self.scope, self.subst = prev, prev_subst
        toks: list[str] = []
        cx = 1 + self.d.canon(body, toks)
        self.add_symbol({
            "kind": "test", "name": title, "qualname": qual, "start_line": self.d.line(t), "end_line": self.d.end_line(t),
            "signature": None, "fields": {}, "value": None, "doc": None, "sig_hash": digest("test"),
            "body_hash": digest(*toks), "is_public": False, "complexity": cx,
            "attrs": {"assertions": inner.asserts}, "sketch": sketch(toks),
        })  # fmt: skip
        return True

    # -- JSX ---------------------------------------------------------------------------

    def v_jsx_opening_element(self, t: T) -> None:
        name = t.get("name")
        attrs = []
        spread = 0
        for k in t.kids:
            if k.type == "jsx_attribute" and k.kids:
                attrs.append(self.d.text(k.kids[0]))
                for v in k.kids[1:]:
                    self.visit(v)
            elif k.type == "jsx_expression":
                spread = 1
                self.visit(k)
        if name is not None:
            text = self.d.text(name)
            if text[:1].isupper() or "." in text:  # lower case names are DOM elements
                c = self.visit(name)
                if c and c[0] not in "?#":
                    self.emit("call", c, t, [0, sorted(attrs), spread, "jsx"])

    v_jsx_self_closing_element = v_jsx_opening_element

    def v_jsx_closing_element(self, t: T) -> None:
        return None

    # -- types -------------------------------------------------------------------------

    def annotation(self, t: T | None) -> str | None:
        if t is None:
            return None
        self.type_refs(t)
        return tidy(self.d.text(t).lstrip(":").strip())

    def type_refs(self, t: T) -> None:
        if t.type in ("type_identifier", "nested_type_identifier"):
            c = self.visit(t)
            if c and c[0] not in "?#":
                self.emit("type", c, t)
        elif t.type == "type_query":
            for k in t.kids:
                self.use(k)
        elif t.type == "extends_clause":
            return
        else:
            for k in t.kids:
                if k.type not in ("property_identifier", "identifier", "string"):
                    self.type_refs(k)

    # -- bindings ----------------------------------------------------------------------

    def bind(self, name: str, value: Chain | None, typed: bool = False) -> None:
        sc = self.scope
        if sc.kind != "func" or (name in sc.typed and not typed):
            return
        if typed:
            sc.typed.add(name)
            sc.table[name] = [list(value) if value else None]
            return
        vals = sc.table.setdefault(name, [])
        v = None if value is None or value[0] == "?" else list(value)
        if v not in vals:
            vals.append(v)

    def names_in(self, t: T | None) -> list[str]:
        if t is None:
            return []
        if t.type in ("identifier", "shorthand_property_identifier_pattern"):
            return [self.d.text(t)]
        out = []
        for k in t.kids:
            if k.field in ("type", "key", "right", "value") and t.type != "pair_pattern" and k.type != "assignment_pattern":
                continue
            if t.type == "pair_pattern" and k.field == "key":
                continue
            out += self.names_in(k)
        return out

    def closure(self, t: T, elem: Chain | None) -> None:
        """Anonymous function: part of the enclosing symbol, with its parameters shadowing outer names."""
        frame: dict[str, Chain] = {}
        params = t.get("parameters") or t.get("parameter")
        plist = [params] if params is not None and params.type == "identifier" else params.kids if params is not None else []
        for i, p in enumerate(plist):
            pat = p.get("pattern") or p
            ann = self.annotation(p.get("type"))
            for n in self.names_in(pat):
                frame[n] = ("?",)
            if pat.type == "identifier":
                name = self.d.text(pat)
                frame[name] = (":" + ann,) if ann else elem if elem is not None and i == 0 else ("?",)
            self.use(p.get("value"))
        self.subst.append(frame)
        # names declared inside must not leak into the enclosing scope or resolve to outer symbols
        if self.scope.kind == "module":
            prev = self.scope
            holder = f"<closure:{self.d.line(t)}:{t.start}>"
            inner = Scope(holder, "func", "", False)
            inner.prefix = ""
            self.f.locals[holder] = inner.table
            inner.bound = prev.bound or "\0"
            self.scope = inner
            self.visit_block(t.get("body"))
            self.scope = prev
            prev.asserts += inner.asserts
        else:
            self.visit_block(t.get("body"))
        self.subst.pop()

    def visit_block(self, body: T | None) -> None:
        if body is None:
            return
        if body.type == "statement_block":
            self.visit(body)
        else:
            self.returned(self.use(body))

    def v_arrow_function(self, t: T) -> Chain:
        self.closure(t, None)
        return ("?",)

    v_function_expression = v_function = v_generator_function = v_arrow_function

    def v_for_in_statement(self, t: T) -> None:
        it = self.use(t.get("right"))
        left = t.get("left")
        of = any(k.type == "of" for k in t.kids)
        elem = (*it, "<iter>") if of and it[0] not in "?#" else None
        frame = {n: ("?",) for n in self.names_in(left)}
        if left is not None and left.type == "identifier" and elem:
            frame[self.d.text(left)] = elem
        self.subst.append(frame)
        if (b := t.get("body")) is not None:
            self.visit(b)
        self.subst.pop()

    def v_for_statement(self, t: T) -> None:
        init = t.get("initializer")
        names = [n for k in (init.kids if init else []) if k.type == "variable_declarator" for n in self.names_in(k.get("name"))]
        for k in init.kids if init else []:
            self.use(k.get("value")) if k.type == "variable_declarator" else self.visit(k)
        self.subst.append({n: ("?",) for n in names})
        for k in t.kids:
            if k is not init:
                self.use(k)
        self.subst.pop()

    def v_catch_clause(self, t: T) -> None:
        self.subst.append({n: ("?",) for n in self.names_in(t.get("parameter"))})
        if (b := t.get("body")) is not None:
            self.visit(b)
        self.subst.pop()

    def v_return_statement(self, t: T) -> None:
        if len(t.kids) > 1:
            self.returned(self.use(t.kids[1]))

    def returned(self, c: Chain) -> None:
        if self.scope.kind != "func" or self.subst:
            return
        vals = self.f.returns.setdefault(self.scope.qual, [])
        v = None if c[0] == "?" else list(c)
        if v not in vals:
            vals.append(v)

    def v_throw_statement(self, t: T) -> None:
        c = self.use(t.kids[-1])
        if c[0] not in "?#@" and c[-1] == "()":
            name = "".join(c[:-1])
            if name not in self.scope.raises:
                self.scope.raises.append(name)

    # -- imports and exports -------------------------------------------------------------

    def add_import(self, module: str, name: str | None, alias: str, t: T) -> None:
        self.f.imports.append({"m": module, "l": 0, "n": name, "a": alias, "s": self.scope.qual if alias[:1] != "@" else "",
                               "ln": self.d.line(t)})  # fmt: skip

    def add_export(self, name: str, orig: str, module: str | None, t: T) -> None:
        self.f.exports.append({"n": name, "o": orig, "m": module, "ln": self.d.line(t)})

    def v_import_statement(self, t: T) -> None:
        self.hide(t)
        src = t.get("source")
        clause = t.first("import_clause")
        req = t.first("import_require_clause")
        if req is not None and req.get("source") is not None:
            self.add_import(self.d.string(req.get("source")) or "", "=", self.d.text(req.kids[0]), t)
            return
        if src is None:
            return
        mod = self.d.string(src) or ""
        if clause is None:
            self.add_import(mod, None, "", t)
            return
        for k in clause.kids:
            if k.type == "identifier":
                self.add_import(mod, "default", self.d.text(k), t)
            elif k.type == "namespace_import":
                self.add_import(mod, None, self.d.text(k.kids[-1]), t)
            elif k.type == "named_imports":
                for s in k.kids:
                    if s.type == "import_specifier":
                        name = self.d.text(s.get("name")).strip("'\"")
                        self.add_import(mod, name, self.d.text(s.get("alias") or s.get("name")), s)

    def v_export_statement(self, t: T) -> None:
        src, decl, value = t.get("source"), t.get("declaration"), t.get("value")
        mod = self.d.string(src) if src is not None else None
        default = any(k.type == "default" for k in t.kids)
        if mod is not None:
            self.hide(t)
            clause, ns = t.first("export_clause"), t.first("namespace_export")
            if ns is not None:
                self.add_export(self.d.text(ns.kids[-1]), "*", mod, t)
            elif clause is None:
                self.add_export("*", "*", mod, t)
        clause = t.first("export_clause")
        if clause is not None:
            self.hide(t)
            for s in clause.kids:
                if s.type == "export_specifier":
                    orig = self.d.text(s.get("name")).strip("'\"")
                    self.add_export(self.d.text(s.get("alias") or s.get("name")).strip("'\""), orig, mod, s)
                    if mod is None:
                        self.emit("ref", (orig,), s)
            return
        for k in t.kids:
            if k.type == "decorator":
                self.visit(k)
        if decl is not None:
            before = set(self.syms)
            anonymous = decl.get("name") is None and decl.type not in ("lexical_declaration", "variable_declaration", "ambient_declaration")
            self.declaration(decl, t, "default" if anonymous else None)
            t.skip = t.skip or decl.skip
            for q in [q for q in self.syms if q not in before and "." not in q]:
                self.add_export("default" if default else q, q, None, t)
            name = decl.get("name")
            if name is not None and self.d.text(name) in before:  # further overloads of one function
                self.exported.add(self.d.text(name))
            return
        if value is None and any(k.type == "=" for k in t.kids):
            value = t.kids[-1]
            self.assign_exports("=", value, t)
        elif value is not None and default:
            if value.type == "identifier":
                self.use(value)
                self.add_export("default", self.d.text(value), None, t)
            else:
                self.define_value("default", value, t, None)
                self.add_export("default", "default", None, t)

    def assign_exports(self, name: str, value: T, t: T) -> None:
        """module.exports = X, exports.name = X, export = X."""
        if value.type == "identifier":
            self.use(value)
            self.add_export(name, self.d.text(value), None, t)
        elif value.type == "object" and name == "=":
            for k in value.kids:
                if k.type == "shorthand_property_identifier":
                    self.use(k)
                    self.add_export(self.d.text(k), self.d.text(k), None, k)
                elif k.type == "pair":
                    key, v = self.d.text(k.get("key")).strip("'\""), k.get("value")
                    if v is not None and v.type == "identifier":
                        self.use(v)
                        self.add_export(key, self.d.text(v), None, k)
                    elif v is not None:
                        self.define_value(key, v, k, None)
                        self.add_export(key, key, None, k)
                elif k.type == "method_definition":
                    self.function(k, k, self.d.text(k.get("name")), False)
                    self.add_export(self.d.text(k.get("name")), self.d.text(k.get("name")), None, k)
                else:
                    self.use(k)
        elif value.type == "call_expression" and self.d.text(value).startswith("require("):
            c = self.visit(value)
            if c and c[0].startswith("@req:"):
                self.add_export("*" if name == "=" else name, "*", c[0][5:], t)
        else:
            own = value.get("name")
            local = self.d.text(own) if own is not None and value.type in FUNCS | CLASSES else "default" if name == "=" else name
            self.define_value(local, value, t, None)
            self.add_export(name, local, None, t)

    def v_augmented_assignment_expression(self, t: T) -> Chain:
        for k in t.kids:
            self.use(k)
        self.sql_extend(t.get("left"), t.get("right"))
        return ("?",)

    def v_assignment_expression(self, t: T) -> Chain | None:
        left, right = t.get("left"), t.get("right")
        if left is None or right is None:
            return None
        text = self.d.text(left) if left.end - left.start < 80 else ""
        if self.scope.kind == "module" and re.match(r"(module\.)?exports\b", text):
            self.hide(t)
            m = re.fullmatch(r"(?:module\.)?exports\.(\w+)", text)
            if text == "module.exports":
                self.assign_exports("=", right, t)
            elif m:
                self.assign_exports(m.group(1), right, t)
            return None
        value = None
        if right.type in FUNCS:
            self.closure(right, None)
        else:
            value = self.use(right)
        if left.type == "identifier":
            if self.scope.kind == "func" and self.d.text(left) in self.scope.table:
                self.bind(self.d.text(left), value)
            else:
                self.use(left)
        elif left.type == "member_expression":
            c = self.visit(left)
            obj = left.get("object")
            if obj is not None and obj.type == "this" and self.scope.cls:
                name = self.d.text(left.get("property"))
                entry = [self.scope.qual, list(value) if value and value[0] != "?" else None]
                known = self.f.attr_types.setdefault(self.scope.cls, {}).setdefault(name, [])
                if not (known and known[0][0] == self.scope.cls) and entry not in known:
                    known.append(entry)  # a declared field type takes precedence over assignments
            elif c and c[0] not in "?#":
                self.emit("ref", c, left, "write")
        else:
            self.visit(left)
        return value

    # -- declarations ------------------------------------------------------------------

    def own(self, qual: str, t: T, name: T | None) -> None:
        self.d.spans.append((t.start, t.end, qual))
        if name is not None:
            self.d.spans.append((name.start, name.end, None))

    def hide(self, t: T) -> None:
        """Compared by what it binds or provides (see diff.py), so that adding one is not a body change."""
        t.skip = True
        self.d.spans.append((t.start, t.end, IMPORTS))

    def modifiers(self, t: T) -> list[str]:
        """private, readonly, static, declare, ... "public" is the default and says nothing."""
        words = [self.d.text(k) for k in t.kids if k.type in MODIFIERS]
        return sorted(w for w in words if w != "public")

    def add_symbol(self, s: dict) -> None:
        q = s["qualname"]
        old = self.syms.get(q)
        s["at"] = [*(old["at"] if old else []), s["start_line"]]
        if old is not None:  # overloads, declaration merging, getter and setter, repeated test titles
            s["attrs"] = {**old["attrs"], **s["attrs"], "definitions": old["attrs"].get("definitions", 1) + 1}
            s["fields"] = {**old["fields"], **s["fields"]}
            s["sig_hash"] = digest(old["sig_hash"], s["sig_hash"])
            s["body_hash"] = digest(old["body_hash"], s["body_hash"])
            s["start_line"] = min(old["start_line"], s["start_line"])
            s["end_line"] = max(old["end_line"], s["end_line"])
            if old["kind"] == "class" and s["kind"] == "type":
                s["kind"] = "class"
        self.syms[q] = s

    def declaration(self, t: T, outer: T, default_name: str | None = None) -> None:
        name_t = t.get("name")
        name = self.d.text(name_t) if name_t is not None else default_name
        ty = t.type
        if ty in ("function_declaration", "generator_function_declaration", "function_signature") or ty in FUNCS:
            self.function(t, outer, name or "default", False)
        elif ty in CLASSES:
            self.klass(t, outer, name or "default")
        elif ty == "interface_declaration":
            self.interface(t, outer, name or "default")
        elif ty == "type_alias_declaration":
            self.type_alias(t, outer, name or "default")
        elif ty == "enum_declaration":
            self.enum(t, outer, name or "default")
        elif ty == "ambient_declaration":
            for k in t.kids:
                if k.kids:
                    self.declaration(k, t)
        else:
            self.visit(t)

    def v_function_declaration(self, t: T) -> None:
        self.declaration(t, t)

    v_generator_function_declaration = v_function_signature = v_class_declaration = v_function_declaration
    v_abstract_class_declaration = v_interface_declaration = v_type_alias_declaration = v_function_declaration
    v_enum_declaration = v_ambient_declaration = v_function_declaration

    def v_class(self, t: T) -> Chain:
        for k in t.kids:
            self.visit(k)
        return ("?",)

    def v_internal_module(self, t: T) -> None:
        name = self.d.text(t.get("name")) if t.get("name") else ""
        body = t.get("body")
        prev = self.scope
        self.scope = Scope(prev.join(name), "namespace", "", True)
        marks = len(self.f.exports)
        if body is not None:
            self.visit(body)
        del self.f.exports[marks:]  # exported from the namespace, not from the file
        self.scope = prev

    v_module = v_internal_module

    def v_lexical_declaration(self, t: T) -> None:
        for k in t.kids:
            if k.type == "variable_declarator":
                self.declarator(k, t)
                self.sql_assign(k.get("name"), k.get("value"))

    v_variable_declaration = v_lexical_declaration

    def declarator(self, k: T, outer: T) -> None:
        name_t, value, typ = k.get("name"), k.get("value"), k.get("type")
        if name_t is None:
            return
        if name_t.type != "identifier":
            c = self.use(value) if value is not None else ("?",)
            if c == ("process", ".env") or c == ("import.meta", ".env"):
                for p in name_t.kids:
                    key = p.get("key") or p.get("left") or p
                    self.read_config(self.d.text(key), p)
            mod = c[0][5:] if c[0].startswith("@req:") and len(c) == 1 else None
            for p in name_t.kids:
                if mod is not None and p.type == "shorthand_property_identifier_pattern":
                    self.add_import(mod, self.d.text(p), self.d.text(p), p)
                elif mod is not None and p.type == "pair_pattern":
                    for n in self.names_in(p.get("value")):
                        self.add_import(mod, self.d.text(p.get("key")), n, p)
                else:
                    for n in self.names_in(p):
                        key = p.get("key")
                        prop = self.d.text(key) if key is not None else n
                        chain = (*c, "." + prop) if c[0] not in "?#" and name_t.type == "object_pattern" else None
                        self.local(n, chain)
            return
        name = self.d.text(name_t)
        if value is not None and value.type == "call_expression":
            text = self.d.text(value)[:200]
            if re.match(r"require\(\s*['\"]", text):
                c = self.visit(value) or ("?",)
                if c[0].startswith("@req:") and len(c) == 1:
                    self.add_import(c[0][5:], "=", name, k)
                    if self.scope.kind == "module":
                        if len([x for x in outer.kids if x.type == "variable_declarator"]) == 1:
                            self.hide(outer)
                    return
        self.define_value(name, value, k if len(outer.kids) > 2 else outer, typ)

    def local(self, name: str, value: Chain | None, ann: str | None = None) -> None:
        if self.scope.kind == "func":
            self.bind(name, (":" + ann,) if ann else value, typed=bool(ann))
        else:
            self.f.locals.setdefault("=", {}).setdefault(self.scope.join(name), []).append(
                [":" + ann] if ann else list(value) if value and value[0] not in "?" else None)  # fmt: skip

    def define_value(self, name: str, value: T | None, outer: T, typ: T | None) -> None:
        """A named binding: function or class node when the value is one, else a variable."""
        sc = self.scope
        inner = value
        wrappers: list[str] = []
        # React.memo(fn), forwardRef(fn), asyncHandler(fn): the interesting symbol is the function
        while inner is not None and inner.type == "call_expression" and inner.get("arguments") is not None:
            args = inner.get("arguments").kids
            head = self.d.text(inner.get("function")) if inner.get("function") else ""
            if not args or not re.fullmatch(r"(React\.)?(memo|forwardRef|useCallback)|\w*[hH]andler|\w*[wW]rap\w*", head):
                break
            wrappers.append(head)
            self.use(inner.get("function"))
            inner = args[0]
        if inner is not None and inner.type in FUNCS:
            ann = self.annotation(typ)
            self.function(inner, outer, name, False, {"wrappers": wrappers} if wrappers else None, ann)
            return
        if inner is not None and inner.type == "class":
            self.klass(inner, outer, name)
            return
        ann = self.annotation(typ)
        if sc.kind == "func":
            c = self.use(value) if value is not None else None
            self.local(name, c, ann)
            return
        qual = sc.join(name)
        prev, sc.bound = sc.bound, qual
        c = self.use(value) if value is not None else None
        sc.bound = prev
        self.local(name, c, ann)
        outer.skip = True
        self.own(qual, outer, outer.get("name") or next((x.get("name") for x in outer.kids if x.type == "variable_declarator"), None))
        text = self.d.text(value) if value is not None else ""
        literal = value is not None and self.is_literal(value)
        attrs: dict = {"annotation": ann} if ann else {}
        if value is not None and not literal:
            attrs["expr"] = redact(name, tidy(text, 200))
            if ROUTER_MAKERS.match(text):
                attrs["router"] = ""
        toks: list[str] = []
        if value is not None:
            self.d.canon(value, toks)
        self.add_symbol({
            "kind": "variable", "name": name, "qualname": qual, "start_line": self.d.line(outer),
            "end_line": self.d.end_line(outer), "signature": None, "fields": {}, "doc": None,
            "value": redact(name, tidy(text)) if literal else None, "sig_hash": digest("var", self.d.hash(typ)),
            "body_hash": digest(*toks), "is_public": True, "complexity": 0, "attrs": attrs, "sketch": sketch(toks),
        })  # fmt: skip

    def is_literal(self, t: T) -> bool:
        if t.type in ("array", "object", "pair", "unary_expression", "as_expression", "parenthesized_expression"):
            return all(self.is_literal(k) for k in t.kids
                       if k.field not in ("key", "operator") and k.type not in ("as", "const", "hole", "-", "!"))  # fmt: skip
        if t.type == "template_string":
            return not any(k.type == "template_substitution" for k in t.kids)
        return t.type in LITERAL

    def docstring(self, outer: T) -> str | None:
        """JSDoc block that ends right above the declaration."""
        head = self.d.src[max(0, outer.start - 4000) : outer.start].decode("utf-8", "replace").rstrip()
        head = re.sub(r"\*/\s*export(\s+default)?(\s+declare)?$", "*/", head)
        if not head.endswith("*/"):
            return None
        i = head.rfind("/**")
        if i < 0:
            return None
        return "\n".join(re.sub(r"^\s*\*? ?", "", x) for x in head[i + 3 : -2].strip().splitlines())[:2000] or None

    def params(self, t: T | None) -> tuple[list[dict], list[str]]:
        out: list[dict] = []
        parts: list[str] = []
        plist = [t] if t is not None and t.type == "identifier" else t.kids if t is not None else []
        for i, p in enumerate(plist):
            pat = p.get("pattern") or (p.get("left") if p.type == "assignment_pattern" else None) or p
            dflt = p.get("value") or (p.get("right") if p.type == "assignment_pattern" else None)
            if pat.type == "assignment_pattern":
                dflt, pat = pat.get("right"), pat.get("left") or pat
            ann_t = p.get("type")
            ann = self.annotation(ann_t)
            if dflt is not None:
                self.use(dflt)
            names = self.names_in(pat)
            rest = pat.type == "rest_pattern"
            simple = pat.type == "identifier" or rest
            if pat.type == "this":
                continue
            name = names[0] if simple and names else tidy(self.d.text(pat), 120)
            if simple and names:
                self.bind(name, (":" + ann,) if ann and not rest else None, typed=bool(ann) and not rest)
            else:
                for n in names:
                    self.bind(n, None)
            for k in p.kids:  # constructor(private repo: Repo) declares a field
                if k.type in ("accessibility_modifier", "readonly", "override_modifier") and self.scope.cls:
                    self.f.attr_types.setdefault(self.scope.cls, {}).setdefault(name, []).insert(0, [self.scope.cls, [":" + ann] if ann else None])
                    if self.d.text(k) not in ("private", "protected"):
                        self.param_fields[name] = ann or ""
                    break
            optional = p.type == "optional_parameter" or dflt is not None
            out.append({"name": name, "annotation": ann, "default": redact(name, tidy(self.d.text(dflt))) if dflt is not None else None,
                        "kind": "vararg" if rest else "positional", "required": not optional and not rest})  # fmt: skip
            extras = [self.d.hash(k) for k in p.kids if k.type in MODIFIERS or k.type == "decorator"]
            parts.append(digest(name if simple else self.d.hash(pat), rest, optional, self.d.hash(ann_t, dflt), extras))
        return out, parts

    def function(self, t: T, outer: T, name: str, method: bool, attrs: dict | None = None, ann: str | None = None) -> None:
        sc = self.scope
        qual = sc.join(name)
        attrs = dict(attrs or {})
        nested = sc.kind == "func"
        inner = Scope(qual, "func", sc.qual if method else sc.cls if nested and t.type == "arrow_function" else "", False)
        self.f.locals[qual] = inner.table = self.f.locals.get(qual, {})
        if sc.prefix is not None and nested:
            self.parents[qual] = sc.qual
        outer.skip = t.skip = True
        self.own(qual, outer, self.name_of(t, outer))
        prev, prev_subst, self.scope, self.subst = self.scope, self.subst, inner, []
        prev_bound, inner.bound = inner.bound, ""
        params, parts = self.params(t.get("parameters") or t.get("parameter"))
        ret_t = t.get("return_type")
        ret = self.annotation(ret_t)
        body = t.get("body")
        self.visit_block(body)
        inner.bound = prev_bound
        self.scope, self.subst = prev, prev_subst
        toks: list[str] = []
        cx = 1 + (self.d.canon(body, toks) if body is not None else 0)
        if body is not None and body.type != "statement_block":  # x => y is { return y }
            toks = ["(statement_block", "(return_statement", "return", *toks, ")", ")"]
        for w in attrs.get("wrappers", []):
            toks.append(w)
        self.decorators(t, outer, toks)
        text_kids = {k.type for k in t.kids}
        if nested:
            attrs["nested"] = True
        if inner.asserts:
            attrs["assertions"] = inner.asserts
        access = t.first("accessibility_modifier")
        if (access is not None and self.d.text(access) in ("private", "protected")) or name.startswith("#"):
            attrs["hidden"] = True
        flags = sorted({*(text_kids & {"static", "get", "set", "abstract", "*"}), *self.modifiers(t), *(self.modifiers(outer) if outer is not t else [])})
        if "get" in flags:
            attrs["property"] = True
        if "static" in flags:
            attrs["staticmethod"] = True
        if t.type == "abstract_method_signature":
            attrs["abstractmethod"] = True
        if ann:
            attrs["annotation"] = ann
        if not nested and body is not None and re.match(r"[A-Z]", name) and any(x.startswith("(jsx_") for x in toks):
            attrs["component"] = True
        decos = [tidy(self.d.text(k)[1:], 200) for k in t.kids if k.type == "decorator"]
        self.add_symbol({
            "kind": "method" if method else "function", "name": name, "qualname": qual, "start_line": self.d.line(outer),
            "end_line": self.d.end_line(outer),
            "signature": {"params": params, "returns": ret, "raises": inner.raises, "is_async": "async" in text_kids, "decorators": decos},
            "fields": {}, "value": None, "doc": self.docstring(outer),
            "sig_hash": digest("fn", "async" in text_kids, flags, ann or "", self.d.hash(ret_t, t.get("type_parameters")), *parts),
            "body_hash": digest(*toks), "is_public": True, "complexity": cx, "attrs": attrs, "sketch": sketch(toks),
        })  # fmt: skip

    def name_of(self, t: T, outer: T) -> T | None:
        """The identifier a definition is stored under, which a rename changes without changing the code."""
        for x in (t, outer, *outer.kids):
            n = x.get("name") or (x.get("key") if x.type == "pair" else None)
            if n is not None:
                return n
        return None

    def decorators(self, t: T, outer: T, toks: list[str]) -> None:
        for k in [*t.kids, *(outer.kids if outer is not t else [])]:
            if k.type == "decorator":
                self.d.canon(k, toks)

    def heritage(self, t: T) -> list[str]:
        bases = []
        for h in t.kids:
            if h.type in ("class_heritage", "extends_clause", "implements_clause", "extends_type_clause"):
                if h.type == "class_heritage" and any(k.type in ("extends_clause", "implements_clause") for k in h.kids):
                    bases += self.heritage(h)
                    continue
                for k in h.kids:
                    if k.type == "type_arguments":
                        self.type_refs(k)
                    elif k.type not in ("extends", "implements"):
                        target = k.get("name") or k.kids[0] if k.type == "generic_type" else k
                        for a in k.kids if k.type == "generic_type" else []:
                            if a.type == "type_arguments":
                                self.type_refs(a)
                        c = self.visit(target)
                        bases.append(tidy(self.d.text(k), 200))
                        if c and c[0] not in "?#":
                            self.emit("inherit", c, k)
        return bases

    def klass(self, t: T, outer: T, name: str) -> None:
        sc = self.scope
        qual = sc.join(name)
        outer.skip = t.skip = True
        self.own(qual, outer, self.name_of(t, outer))
        prev_bound, sc.bound = sc.bound, qual
        bases = self.heritage(t)
        for k in [*t.kids, *(outer.kids if outer is not t else [])]:
            if k.type == "decorator":
                self.visit(k)
        sc.bound = prev_bound
        inner = Scope(qual, "class", qual, True)
        prev, prev_subst, self.scope, self.subst = self.scope, self.subst, inner, []
        prev_fields, self.param_fields = self.param_fields, {}
        fields: dict[str, str] = {}
        defaults: dict[str, str] = {}
        hashes: list[str] = []
        body = t.get("body")
        for k in body.kids if body is not None else []:
            if k.type in ("method_definition", "abstract_method_signature", "method_signature"):
                mname = self.d.text(k.get("name"))
                for x in k.kids:
                    if x.type == "decorator":
                        self.visit(x)
                self.function(k, k, mname, True)
            elif k.type in ("public_field_definition", "field_definition"):
                n = k.get("name") or k.get("property")
                if n is None:
                    continue
                fname, value, typ = self.d.text(n), k.get("value"), k.get("type")
                if value is not None and value.type in FUNCS:
                    self.function(value, k, fname, True)
                    continue
                ann = self.annotation(typ)
                c = self.use(value) if value is not None else None
                entry = [qual, [":" + ann] if ann else list(c) if c and c[0] != "?" else None]
                self.f.attr_types.setdefault(qual, {}).setdefault(fname, []).insert(0, entry)
                access = k.first("accessibility_modifier")
                hidden = (access is not None and self.d.text(access) != "public") or fname.startswith("#")
                if not hidden:
                    opt = any(x.type == "?" for x in k.kids)
                    fields[fname + ("?" if opt else "")] = ann or ""
                    if value is not None:
                        defaults[fname] = redact(fname, tidy(self.d.text(value), 120)) or ""
                    hashes.append(self.d.hash(*(x for x in k.kids if x.type != "accessibility_modifier")))
                    k.skip = True
            elif k.kids:
                self.visit(k)
        fields.update({n: a for n, a in self.param_fields.items() if n not in fields})
        self.param_fields = prev_fields
        self.scope, self.subst = prev, prev_subst
        if self.js:  # no field declarations in most JavaScript, so assignments in methods stand in
            for a in self.f.attr_types.get(qual, {}):
                if not a.startswith(("_", "#")) and a not in fields and f"{qual}.{a}" not in self.syms:
                    fields[a] = ""
        toks: list[str] = []
        cx = 1 + (self.d.canon(body, toks) if body is not None else 0)
        self.decorators(t, outer, toks)
        attrs: dict = {"bases": bases} if bases else {}
        if defaults:
            attrs["defaults"] = defaults
        if sc.kind == "func":
            attrs["nested"] = True
        self.add_symbol({
            "kind": "class", "name": name, "qualname": qual, "start_line": self.d.line(outer), "end_line": self.d.end_line(outer),
            "signature": None, "fields": fields, "value": None, "doc": self.docstring(outer),
            "sig_hash": digest("cls", t.type == "abstract_class_declaration", bases, hashes, sorted(fields.items()), self.d.hash(t.get("type_parameters"))),
            "body_hash": digest(*toks), "is_public": True, "complexity": cx, "attrs": attrs, "sketch": sketch(toks + sorted(fields)),
        })  # fmt: skip

    def member_hashes(self, t: T | None) -> list[str]:
        return sorted(self.d.hash(k) for k in (t.kids if t is not None else []))

    def member_fields(self, t: T | None, qual: str) -> dict[str, str]:
        fields: dict[str, str] = {}
        for k in t.kids if t is not None else []:
            n = k.get("name")
            opt = "?" if any(x.type == "?" for x in k.kids) else ""
            if k.type == "property_signature" and n is not None:
                ann = self.annotation(k.get("type")) or ""
                fname = self.d.text(n).strip("'\"")
                fields[fname + opt] = ann
                self.f.attr_types.setdefault(qual, {}).setdefault(fname, []).append([self.scope.qual, [":" + ann] if ann else None])
            elif k.type in ("method_signature", "call_signature", "construct_signature"):
                fname = self.d.text(n) if n is not None else "()"
                self.type_refs(k)
                ps, ret = k.get("parameters"), k.get("return_type")
                sig = tidy((self.d.text(ps) if ps else "()") + (self.d.text(ret) if ret else ""))
                fields[fname + opt] = (fields.get(fname + opt, "") + " & " if fname + opt in fields else "") + sig
            elif k.type == "index_signature":
                self.type_refs(k)
                fields["[" + self.d.text(n) + "]" if n else "[]"] = tidy(self.d.text(k))
        return fields

    def type_symbol(self, t: T, outer: T, name: str, fields: dict, value: str | None, attrs: dict, sig: str, sk: list[str]) -> None:
        outer.skip = t.skip = True
        self.own(self.scope.join(name), outer, t.get("name"))
        if self.scope.kind == "func":
            attrs["nested"] = True
        self.add_symbol({
            "kind": "type", "name": name, "qualname": self.scope.join(name), "start_line": self.d.line(outer),
            "end_line": self.d.end_line(outer), "signature": None, "fields": fields, "value": value, "doc": self.docstring(outer),
            "sig_hash": sig, "body_hash": digest("type"), "is_public": True, "complexity": 0, "attrs": attrs, "sketch": sketch(sk),
        })  # fmt: skip

    def interface(self, t: T, outer: T, name: str) -> None:
        qual = self.scope.join(name)
        prev, self.scope.bound = self.scope.bound, qual
        bases = self.heritage(t)
        fields = self.member_fields(t.get("body"), qual)
        self.scope.bound = prev
        attrs = {"form": "interface", **({"bases": bases} if bases else {})}
        toks: list[str] = []
        self.d.canon(t.get("body") or t, toks)
        # member order is irrelevant to an interface
        self.d.unordered.add(qual)
        sig = digest("iface", bases, self.member_hashes(t.get("body")), self.d.hash(t.get("type_parameters")))
        self.type_symbol(t, outer, name, fields, None, attrs, sig, toks)

    def type_alias(self, t: T, outer: T, name: str) -> None:
        qual, v = self.scope.join(name), t.get("value")
        prev, self.scope.bound = self.scope.bound, qual
        if v is not None and v.type == "object_type":
            fields = self.member_fields(v, qual)
            self.d.unordered.add(qual)
            value, sig = None, digest("iface", [], self.member_hashes(v), self.d.hash(t.get("type_parameters")))
        else:
            fields = {}
            value = self.annotation(v)
            sig = digest("alias", self.d.hash(v, t.get("type_parameters")))
        self.scope.bound = prev
        toks: list[str] = []
        self.d.canon(v or t, toks)
        self.type_symbol(t, outer, name, fields, value, {"form": "alias"}, sig, toks)

    def enum(self, t: T, outer: T, name: str) -> None:
        fields: dict[str, str] = {}
        body = t.get("body")
        for i, k in enumerate(body.kids if body is not None else []):
            if k.type == "enum_assignment":
                fields[self.d.text(k.get("name")).strip("'\"")] = tidy(self.d.text(k.get("value")))
            else:  # implicit values depend on position
                fields[self.d.text(k).strip("'\"")] = f"#{i}"
        self.type_symbol(t, outer, name, fields, None, {"form": "enum", "enum": True}, digest("enum", *fields.items()), [*fields, *fields.values()])
