"""How the result of each call is used, for Python and for JavaScript or TypeScript.

One pass over the light tree. A call is judged by what encloses it; a result stored in a local variable
is judged by every use of that variable in the same function, without regard to order or branches.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .base import Doc, T

FUNCTIONS = frozenset("function_definition lambda function_declaration generator_function_declaration function_expression generator_function "
                      "arrow_function method_definition".split())  # fmt: skip
CALLS = frozenset(("call", "call_expression", "new_expression"))
NAMES = frozenset(("identifier", "shorthand_property_identifier"))
THROUGH = frozenset(("parenthesized_expression", "as_expression", "satisfies_expression", "non_null_expression"))
CONDITION = frozenset("if_statement elif_clause while_statement do_statement for_statement ternary_expression".split())
MEMBER = frozenset(("attribute", "member_expression"))
SUBSCRIPT = frozenset(("subscript", "subscript_expression"))
PATTERNS = frozenset("pattern_list tuple_pattern list_pattern array_pattern object_pattern".split())
NOTHING = frozenset(("none", "null", "undefined"))


@dataclass
class Use:
    result: list[str] = field(default_factory=list)  # discarded truthiness none_check iterated attribute subscript returned other
    members: list[str] = field(default_factory=list)  # names read from the result
    via: str = ""  # the local variable it was followed through
    awaited: bool = False

    def add(self, how: str) -> None:
        if how not in self.result:
            self.result.append(how)

    def facts(self) -> list:
        return [sorted(self.result), sorted(self.members), self.via, self.awaited]


class Usage:
    def __init__(self, doc: Doc):
        self.d = doc
        self.up: dict[int, T] = {}
        self.calls: list[tuple[T, T]] = []  # (call, enclosing function or root)
        self.reads: dict[tuple[int, str], list[T]] = {}
        self.writes: dict[tuple[int, str], int] = {}
        self.inside: dict[int, T] = {}  # function -> enclosing function
        self.walk(doc.root)
        self.uses = {id(c): self.use(c, f) for c, f in self.calls}

    def of(self, call: T) -> list:
        u = self.uses.get(id(call))
        return u.facts() if u else [["other"], [], "", False]

    def walk(self, root: T) -> None:
        up, text = self.up, self.d.text
        todo: list[tuple[T, T, bool]] = [(root, root, False)]  # node, function, is it being assigned to
        while todo:
            t, fn, store = todo.pop()
            ty = t.type
            if ty in NAMES:
                key = (id(fn), text(t))
                if store:
                    self.writes[key] = self.writes.get(key, 0) + 1
                else:
                    self.reads.setdefault(key, []).append(t)
                continue
            if ty == "shorthand_property_identifier_pattern":
                key = (id(fn), text(t))
                self.writes[key] = self.writes.get(key, 0) + 1
                continue
            if ty in CALLS:
                self.calls.append((t, fn))
            inner = fn
            if ty in FUNCTIONS:
                self.inside[id(t)] = fn
                inner = t
            for k in t.kids:
                up[id(k)] = t
                f = k.field
                if ty == "attribute" and f == "attribute" or ty == "keyword_argument" and f == "name" or ty == "import_statement" or ty == "import_from_statement":
                    continue
                if f in ("left", "alias", "parameters", "parameter", "pattern") and ty != "binary_expression" and ty != "binary_operator":
                    s = True
                elif f == "name" and ty in ("variable_declarator", "named_expression", "function_definition", "class_definition", "function_declaration", "class_declaration"):
                    s = True
                elif f in ("value", "right", "type", "body", "default_value") or ty in MEMBER or ty in SUBSCRIPT:
                    s = False
                else:
                    s = store
                if ty == "augmented_assignment" and f == "left" or ty == "augmented_assignment_expression" and f == "left":
                    s = False  # reads it as well
                todo.append((k, fn if f in ("decorator", "name") else inner, s))

    # -- one place

    def place(self, t: T, u: Use, fn: T | None, depth: int = 0) -> None:
        """Record what the parent of t does with the value of t."""
        p = self.up.get(id(t))
        while p is not None and (p.type in THROUGH and (p.kids[0] is t) or p.type in ("await", "await_expression")):
            u.awaited = u.awaited or p.type.startswith("await")
            t, p = p, self.up.get(id(p))
        if p is None:
            return u.add("other")
        ty, f = p.type, t.field
        kids = p.kids
        if ty == "expression_statement" or ty == "unary_expression" and kids[0].type == "void":
            return u.add("discarded")
        if ty in CONDITION and f == "condition" or ty in ("not_operator", "boolean_operator") or ty == "unary_expression" and kids[0].type == "!":
            return u.add("truthiness")
        if ty in ("assert_statement", "if_clause") and len(kids) > 1 and kids[1] is t:
            return u.add("truthiness")
        if ty == "conditional_expression" and any(k is t and i and kids[i - 1].type == "if" for i, k in enumerate(kids)):
            return u.add("truthiness")
        if ty == "comparison_operator" or ty == "binary_expression":
            op = next((self.d.text(k) for k in kids if k.field in ("operator", "operators")), "")
            if ty == "binary_expression" and op in ("&&", "||"):
                return u.add("truthiness")
            if op == "??" and f == "left":
                return u.add("none_check")
            others = [k for k in kids if k is not t and k.field not in ("operator", "operators")]
            none = any(k.type in NOTHING or self.d.text(k) == "undefined" for k in others)
            return u.add("none_check" if none and op in ("is", "is not", "==", "!=", "===", "!==") else "other")
        if ty in ("for_statement", "for_in_statement", "for_in_clause") and f == "right" or ty in ("list_splat", "spread_element", "dictionary_splat"):
            return u.add("iterated")
        if ty == "yield" and any(k.type == "from" for k in kids):
            return u.add("iterated")
        if ty in MEMBER and f == "object":
            name = p.get("attribute") or p.get("property")
            u.add("attribute")
            if name is not None and self.d.text(name) not in u.members:
                u.members.append(self.d.text(name))
            if any(k.type in ("?.", "optional_chain") for k in kids):
                u.add("none_check")
            return None
        if ty in SUBSCRIPT and f in ("value", "object"):
            return u.add("subscript")
        if ty == "return_statement" or ty == "arrow_function" and f == "body" or ty == "lambda" and f == "body":
            return u.add("returned")
        if ty == "argument_list" and len(kids) == 1 and (q := self.up.get(id(p))) is not None and q.type == "call" and self.d.text(q.get("function") or q) == "bool":
            return u.add("truthiness")
        if ty in ("assignment", "variable_declarator", "assignment_expression", "named_expression") and f in ("right", "value"):
            left = p.get("left") or p.get("name")
            if ty == "named_expression":
                self.place(p, u, None)
            if left is not None and left.type == "identifier" and fn is not None and depth == 0:
                return self.follow(left, u, fn)
            if left is not None and left.type == "object_pattern":
                u.add("attribute")
                for k in left.kids:
                    n = k.get("key") or k.get("left") or k
                    if n.type != "rest_pattern" and self.d.text(n) not in u.members:
                        u.members.append(self.d.text(n))
                return None
            return u.add("iterated" if left is not None and left.type in PATTERNS else "other")
        return u.add("other")

    def follow(self, name: T, u: Use, fn: T) -> None:
        text = self.d.text(name)
        key = (id(fn), text)
        found = [t for t in self.reads.get(key, []) if t.start >= name.start]
        u.via = text
        if fn.type in ("module", "program") or self.writes.get(key, 0) > 1:
            u.add("other")  # visible elsewhere, or some of these uses see another value
        for (f, n), _ in self.reads.items():
            if n == text and f != id(fn) and (f, n) not in self.writes and self.within(f, fn):
                u.add("other")  # captured by a nested function
                break
        if not found and not u.result:
            u.add("discarded")
        for t in found:
            self.place(t, u, None, 1)

    def within(self, f: int, fn: T) -> bool:
        while f in self.inside:
            up = self.inside[f]
            if up is fn:
                return True
            f = id(up)
        return False

    def use(self, call: T, fn: T) -> Use:
        u = Use()
        self.place(call, u, fn)
        return u
