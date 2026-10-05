"""Tables and columns in SQL text: what a statement reads and writes, and what a migration changes.

This reads the common core of SQL, not one dialect. Whatever it cannot place is left out or marked:
an unqualified column names every table in scope as a candidate, and text with holes (HOLE marks an
interpolated piece) is ``partial``. It knows nothing about schemas; the linker compares columns with them.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from typing import Any

from .base import T

HOLE = "\x00"  # interpolated text: anything could be there
VALUE = "\x01"  # an interpolated value that the driver passes separately

TOKEN = re.compile(
    r"""(?P<skip>\s+|--[^\n]*|/\*.*?\*/)|(?P<str>[eEnNbBxX]?'(?:[^'\\]|''|\\.)*'|\$\$.*?\$\$)|(?P<quoted>"[^"]*"|`[^`]*`|\[[A-Za-z_][\w ]*\])
    |(?P<hole>[\w$]*(?:\x00|\{\w*\})[\w$\x00]*)|(?P<param>\x01|%\(\w+\)s|%s|:\w+|\$\d+|@\w+|\?)|(?P<cast>::)|(?P<num>\d[\w.]*)|(?P<word>[A-Za-z_][\w$]*)
    |(?P<op><>|[<>!=|]=|\|\||->>?|\#>>?|.)""",
    re.S | re.X,
)
START = re.compile(r"\s*(?:\(\s*)*(?:select|insert\s+(?:or\s+\w+\s+)?into|replace\s+into|update|delete\s+from|with(?:\s+recursive)?|create|alter|drop)\b", re.I)
SHAPE = re.compile(r"\b(?:from|into|set|table|values)\b|^\s*select\b.*(?:,|\*|\()", re.I | re.S)
CLAUSES = {"select": "select", "from": "from", "where": "where", "group": "group", "having": "having", "order": "order", "limit": "", "offset": "",
           "fetch": "", "window": "", "for": "", "returning": "returning", "set": "update", "values": "", "on": "join", "qualify": "where"}  # fmt: skip
JOINS = frozenset("join inner left right full outer cross natural lateral straight_join only".split())
KEYWORDS = frozenset(
    "select distinct all as from where and or not in is null true false like ilike rlike regexp similar between exists case when then else end asc desc by "
    "nulls first last over partition rows range unbounded preceding following current row interval at time zone collate escape any some union intersect except "
    "using on limit offset fetch next only for update share of nowait skip locked with recursive filter within ignore respect unknown default do nothing conflict "
    "constraint current_date current_time current_timestamp localtime localtimestamp current_user session_user excluded values set array separator to isnull "
    "notnull glob match div mod xor binary groups ties exclude materialized returning group order having qualify window".split()
)  # fmt: skip
NOT_COLUMN = ("PRIMARY", "FOREIGN", "UNIQUE", "CONSTRAINT", "CHECK", "KEY", "INDEX", "EXCLUDE", "LIKE", "FULLTEXT", "SPATIAL", "PERIOD")
FIELDS = frozenset("century day decade dow doy epoch hour isodow isoyear microseconds millennium milliseconds minute month quarter second week year".split())
DDL = re.compile(r"\s*(?:create|alter|drop)\b", re.I)
DOWN = re.compile(r"^\s*--\s*(?:\+goose\s+down|migrate:down|\+migrate\s+down|!downs|@down|down\b).*$", re.I | re.M)


def looks_like_sql(text: str) -> bool:
    return 12 < len(text) <= 50_000 and START.match(text) is not None and SHAPE.search(text) is not None


class Tok(tuple):
    """(kind, text, offset); words are lower case."""

    __slots__ = ()
    kind = property(lambda s: s[0])
    text = property(lambda s: s[1])
    at = property(lambda s: s[2])


def tokens(text: str) -> list[Tok]:
    out = []
    for m in TOKEN.finditer(text):
        kind = m.lastgroup or "op"
        if kind == "skip":
            continue
        s = m.group()
        if kind == "word":
            s = s.lower()
        elif kind == "quoted":
            s = s[1:-1].lower()
        out.append(Tok((kind, s, m.start())))
    return out


class Scope:
    def __init__(self, outer: "Scope | None" = None):
        self.outer = outer
        self.names: dict[str, str | None] = {}  # alias -> table, None for a subquery, a CTE or an unknown table
        self.aliases: set[str] = set()  # names given in the select list
        self.ctes: set[str] = set(outer.ctes) if outer else set()

    def tables(self) -> list[str]:
        return list(dict.fromkeys(t for t in self.names.values() if t))


class Reader:
    def __init__(self, text: str):
        self.toks = tokens(text)
        self.partial = HOLE in text or any(t.kind == "hole" for t in self.toks)
        self.tables: dict[str, tuple[int, bool]] = {}  # name -> (offset, written)
        # [candidate tables, column or "*", how, offset, "one" | "inner" | "many", quoted]
        self.columns: list[list[Any]] = []
        self.close: dict[int, int] = {}
        stack = []
        for i, t in enumerate(self.toks):
            if t.kind == "op" and t.text == "(":
                stack.append(i)
            elif t.kind == "op" and t.text == ")" and stack:
                self.close[stack.pop()] = i
        for i in stack:  # cut off in the middle
            self.close[i] = len(self.toks)
            self.partial = True

    def read(self) -> None:
        start, i = 0, 0
        while i <= len(self.toks):
            if i == len(self.toks) or self.toks[i][:2] == ("op", ";"):
                if i > start:
                    self.statement(start, i, None)
                start = i + 1
            i += 1

    # -- helpers

    def word(self, i: int, end: int) -> str:
        return self.toks[i].text if i < end and self.toks[i].kind == "word" else ""

    def is_op(self, i: int, end: int, op: str) -> bool:
        return i < end and self.toks[i].kind == "op" and self.toks[i].text == op

    def flat(self, a: int, b: int):
        """Token positions outside nested parentheses. An opening one is given, its content skipped."""
        i = a
        while i < b:
            yield i
            i = min(self.close.get(i, i), b) + 1

    def name(self, i: int, end: int) -> tuple[str | None, int]:
        """A possibly schema-qualified name; None if part of it is not known."""
        known, last = True, None
        while i < end and self.toks[i].kind in ("word", "quoted", "hole", "param"):
            last = self.toks[i].text
            known = known and self.toks[i].kind in ("word", "quoted")
            i += 1
            if not self.is_op(i, end, "."):
                break
            i += 1
        return (last if known else None), i

    def table(self, name: str | None, at: int, write: bool, scope: Scope) -> str | None:
        if name is None:
            self.partial = True
            return None
        if name in scope.ctes:
            return None
        old = self.tables.get(name)
        self.tables[name] = (old[0] if old else at, write or bool(old and old[1]))
        return name

    def column(self, scope: Scope, qualifier: str | None, name: str, how: str, at: int, quoted: bool) -> None:
        if qualifier is not None:
            s: Scope | None = scope
            while s is not None and qualifier not in s.names:
                s = s.outer
            table = s.names[qualifier] if s else qualifier if qualifier in self.tables else None
            if table:
                self.columns.append([[table], name, how, at, "one", quoted])
            return
        own = scope.tables()
        hidden = any(t is None for t in scope.names.values())
        outer, s = [], scope.outer
        while s is not None:
            outer += s.tables()
            s = s.outer
        cands = list(dict.fromkeys([*own, *outer]))
        if cands:
            mode = "many" if hidden or len(own) != 1 else "inner" if outer else "one"
            self.columns.append([cands, name, how, at, mode, quoted])

    # -- statements

    def statement(self, a: int, b: int, outer: Scope | None) -> None:
        while self.is_op(a, b, "(") and self.close.get(a, b) >= b - 1:
            a, b = a + 1, min(self.close[a], b)
        scope = Scope(outer)
        first = self.word(a, b)
        if first == "with":
            a += 2 if self.word(a + 1, b) == "recursive" else 1
            while a < b:
                cte, a = self.name(a, b)
                if cte:
                    scope.ctes.add(cte)
                if self.is_op(a, b, "("):
                    a = self.close[a] + 1
                while self.word(a, b) in ("as", "not", "materialized"):
                    a += 1
                if self.is_op(a, b, "("):
                    self.statement(a + 1, min(self.close[a], b), scope)
                    a = self.close[a] + 1
                if not self.is_op(a, b, ","):
                    break
                a += 1
            first = self.word(a, b)
        if first in ("create", "alter", "drop"):
            return
        cut = a
        parts = []
        for i in self.flat(a, b):  # UNION and friends: each side has its own tables
            if self.word(i, b) in ("union", "intersect", "except"):
                parts.append((cut, i))
                cut = i + 1 + (self.word(i + 1, b) in ("all", "distinct"))
        parts.append((cut, b))
        for x, y in parts:
            inner = scope if len(parts) == 1 else Scope(outer)
            inner.ctes |= scope.ctes
            first = self.word(x, y)
            if first in ("insert", "replace"):
                self.insert(x, y, inner)
            elif first == "update":
                self.update(x, y, inner)
            elif first == "delete":
                self.query(x + 1, y, inner, write=True)
            elif first in ("select", "values", "from"):
                self.query(x, y, inner)
            elif self.is_op(x, y, "("):
                self.statement(x + 1, min(self.close[x], y), self.only_ctes(inner) if inner.ctes else outer)

    def insert(self, a: int, b: int, scope: Scope) -> None:
        while a < b and self.word(a, b) != "into":
            a += 1
        at = self.toks[min(a + 1, b - 1)].at
        name, i = self.name(a + 1, b)
        table = self.table(name, at, True, scope)
        alias = table
        if self.word(i, b) == "as":
            alias, i = self.name(i + 1, b)
        scope.names[alias or ""] = table
        if self.is_op(i, b, "(") and self.word(i + 1, b) not in ("select", "with"):
            self.targets(i + 1, min(self.close[i], b), scope, "insert")
            i = self.close[i] + 1
        elif table:  # by position, so every column matters
            self.columns.append([[table], "*", "insert", at, "one", False])
        end = i
        for j in self.flat(i, b):
            if self.word(j, b) in ("returning",) or self.word(j, b) == "on" and self.word(j + 1, b) in ("conflict", "duplicate"):
                break
            end = j + 1
        end = max(end, i)
        for j in self.flat(i, end):
            if self.word(j, end) in ("select", "with"):
                self.statement(j, end, None if not scope.ctes else self.only_ctes(scope))
                break
        else:
            for j in self.flat(i, end):
                if self.is_op(j, end, "("):
                    self.subqueries(j + 1, min(self.close[j], end), self.only_ctes(scope))
        mode, start = "", end
        for j in [*self.flat(end, b), b]:
            w = self.word(j, b)
            if j == b or w in ("set", "where", "returning", "conflict"):
                if mode == "update":
                    self.assignments(start, j, scope)
                elif mode:
                    self.expression(start, j, scope, mode)
                mode, start = {"set": "update", "where": "where", "returning": "returning"}.get(w, ""), j + 1
                if w == "conflict" and self.is_op(j + 1, b, "("):
                    self.targets(j + 2, min(self.close[j + 1], b), scope, "conflict")
            elif w == "update" and self.word(j - 1, b) == "key":  # MySQL: ON DUPLICATE KEY UPDATE
                mode, start = "update", j + 1

    @staticmethod
    def only_ctes(scope: Scope) -> Scope:
        s = Scope()
        s.ctes = scope.ctes
        return s

    def targets(self, a: int, b: int, scope: Scope, how: str) -> None:
        for i in self.flat(a, b):
            t = self.toks[i]
            if t.kind in ("word", "quoted") and (i == a or self.is_op(i - 1, b, ",")) and not self.is_op(i + 1, b, "("):
                self.column(scope, None, t.text, how, t.at, False)

    def assignments(self, a: int, b: int, scope: Scope) -> None:
        start = a
        for i in [*self.flat(a, b), b]:
            if i == b or self.is_op(i, b, ","):
                name, j = self.name(start, i)
                if self.is_op(start, i, "("):  # (a, b) = (...)
                    self.targets(start + 1, min(self.close[start], i), scope, "update")
                    j = self.close[start] + 1
                elif name and self.is_op(j, i, "="):
                    owner = self.toks[start].text if j - start > 1 else None
                    self.column(scope, owner, name, "update", self.toks[start].at, False)
                self.expression(j + 1, i, scope, "update")
                start = i + 1

    def update(self, a: int, b: int, scope: Scope) -> None:
        i = a + 1
        while self.word(i, b) in ("only", "or", "ignore", "rollback", "abort", "fail", "replace"):
            i += 1
        end = next((j for j in self.flat(i, b) if self.word(j, b) == "set"), b)
        conditions = self.sources(i, end, scope, True)
        stop = next((j for j in self.flat(end + 1, b) if self.word(j, b) in ("from", "where", "returning", "order", "limit")), b)
        self.query(stop, b, scope)
        for x, y in conditions:
            self.expression(x, y, scope, "join")
        self.assignments(end + 1, stop, scope)

    def query(self, a: int, b: int, scope: Scope, write: bool = False) -> None:
        marks: list[tuple[str, int]] = []
        for i in self.flat(a, b):
            w = self.word(i, b)
            if w in CLAUSES and w not in ("on", "set") and not (w == "from" and self.word(i - 1, b) == "distinct" and self.word(i - 2, b) in ("is", "not")):
                marks.append((w, i))
        spans = [(w, i + 1, marks[k + 1][1] if k + 1 < len(marks) else b) for k, (w, i) in enumerate(marks)]
        conditions = []
        for w, x, y in spans:  # first, because the select list uses these names
            if w == "from":
                conditions += self.sources(x, y, scope, write)
        for w, x, y in spans:
            if w == "from":
                continue
            if how := CLAUSES[w]:
                self.expression(x + (self.word(x, y) == "by"), y, scope, how)
            else:
                self.subqueries(x, y, scope)
        for x, y in conditions:
            self.expression(x, y, scope, "join")

    def sources(self, a: int, b: int, scope: Scope, write: bool) -> list[tuple[int, int]]:
        """FROM list. Returns the join conditions, to be read once every table is known."""
        conditions = []
        i = a
        while i < b:
            w = self.word(i, b)
            if self.is_op(i, b, ",") or w in JOINS or w in ("as", "using") and not self.is_op(i + 1, b, "("):
                i += 1
                continue
            if w == "on":
                end = next((j for j in self.flat(i + 1, b) if self.word(j, b) in JOINS and not self.is_op(j + 1, b, "(") or self.is_op(j, b, ",")), b)
                conditions.append((i + 1, end))
                i = end
                continue
            if w == "using" and self.is_op(i + 1, b, "("):
                conditions.append((i + 2, min(self.close[i + 1], b)))
                i = self.close[i + 1] + 1
                continue
            table: str | None = None
            at = self.toks[i].at
            name = None
            if self.is_op(i, b, "("):
                end = min(self.close[i], b)
                if self.word(i + 1, end) in ("select", "with", "values") or self.is_op(i + 1, end, "("):
                    self.statement(i + 1, end, self.only_ctes(scope))
                else:  # a parenthesised join
                    conditions += self.sources(i + 1, end, scope, write)
                    i = end + 1
                    continue
                i = end + 1
            elif self.toks[i].kind in ("word", "quoted", "hole", "param"):
                name, i = self.name(i, b)
                if self.is_op(i, b, "("):  # generate_series(...)
                    self.subqueries(i + 1, min(self.close[i], b), scope)
                    i = self.close[i] + 1
                else:
                    table = self.table(name, at, write, scope)
                    write = False  # DELETE and UPDATE change the first table only
            else:
                i += 1
                continue
            alias = None
            if self.word(i, b) == "as":
                i += 1
            if i < b and self.toks[i].kind in ("word", "quoted") and self.toks[i].text not in JOINS and self.word(i, b) not in KEYWORDS:
                alias = self.toks[i].text
                i += 1
                if self.is_op(i, b, "("):
                    i = self.close[i] + 1
            scope.names[alias or name or f"?{at}"] = table
        return conditions

    def subqueries(self, a: int, b: int, scope: Scope) -> None:
        for i in self.flat(a, b):
            if self.is_op(i, b, "("):
                end = min(self.close[i], b)
                if self.word(i + 1, end) in ("select", "with"):
                    self.statement(i + 1, end, scope)
                else:
                    self.subqueries(i + 1, end, scope)

    def expression(self, a: int, b: int, scope: Scope, how: str, nested: bool = False) -> None:
        operand = False  # the previous token ended a value, so a name here is an alias
        i = a
        while i < b:
            t = self.toks[i]
            if t.kind == "op" and t.text == "(":
                end = min(self.close[i], b)
                if self.word(i + 1, end) in ("select", "with"):
                    self.statement(i + 1, end, scope)
                else:
                    self.expression(i + 1, end, scope, how, True)
                i, operand = end + 1, True
                continue
            if t.kind == "op" and t.text == "*":
                if how in ("select", "returning") and not nested and (i == a or self.is_op(i - 1, b, ",")):  # not count(*), not a * b
                    for table in scope.tables():
                        self.columns.append([[table], "*", how, t.at, "one", False])
                    operand = True
                else:
                    operand = False
                i += 1
                continue
            if t.kind == "cast":  # ::type, ::varchar(20)[]
                i += 2
                while self.is_op(i, b, "[") or self.is_op(i, b, "]"):
                    i += 1
                operand = True
                continue
            if t.kind in ("word", "quoted"):
                w = t.text
                if t.kind == "word" and w == "as":
                    if i + 1 < b and self.toks[i + 1].kind in ("word", "quoted"):
                        scope.aliases.add(self.toks[i + 1].text)
                    i, operand = i + 2, True
                    continue
                if t.kind == "word" and w in KEYWORDS and not self.is_op(i + 1, b, "."):
                    if how in ("select", "returning") and w in ("distinct", "all") and self.is_op(i + 1, b, "*"):
                        for table in scope.tables():
                            self.columns.append([[table], "*", how, t.at, "one", False])
                        i += 1
                    operand = w in ("null", "true", "false", "end") or w.startswith("current_")
                    i += 1
                    continue
                if self.is_op(i + 1, b, "("):  # a function
                    i += 1
                    operand = False
                    continue
                if operand and how in ("select", "returning"):
                    scope.aliases.add(w)
                    i += 1
                    continue
                if i + 1 < b and self.toks[i + 1].kind == "str" and t.kind == "word":  # DATE '2024-01-01'
                    i += 1
                    continue
                if w in FIELDS and self.word(i + 1, b) == "from":  # extract(year from x)
                    i += 2
                    continue
                parts = [t]
                j = i + 1
                while self.is_op(j, b, ".") and j + 1 < b and (self.toks[j + 1].kind in ("word", "quoted") or self.is_op(j + 1, b, "*")):
                    parts.append(self.toks[j + 1])
                    j += 2
                if self.is_op(j, b, "("):  # schema.function(...)
                    i = j
                    continue
                if len(parts) > 1:
                    if parts[-2].text != "excluded":
                        self.column(scope, parts[-2].text, parts[-1].text, how, t.at, False)
                elif not (w in scope.aliases and how in ("order", "group", "having")):
                    self.column(scope, None, w, how, t.at, t.kind == "quoted")
                i, operand = j, True
                continue
            operand = t.kind in ("str", "num", "param", "hole") or t.kind == "op" and t.text in ("]",)
            i += 1


def read(text: str) -> dict | None:
    """{"tables": {name: [offset, written]}, "columns": [...], "partial": bool}, or None if this is not SQL."""
    if not looks_like_sql(text):
        return None
    r = Reader(text)
    try:
        r.read()
    except RecursionError:  # nested far deeper than any real query
        return None
    return {"tables": {t: list(v) for t, v in r.tables.items()}, "columns": r.columns, "partial": r.partial}


# ---------------------------------------------------------------- schema changes


def split(text: str) -> list[str]:
    """Split on commas outside parentheses and quotes."""
    out, depth, quote, cur = [], 0, "", []
    for ch in text:
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch in "()":
            depth += 1 if ch == "(" else -1
        elif ch == "," and depth <= 0:
            out.append("".join(cur))
            cur = []
            continue
        cur.append(ch)
    out.append("".join(cur))
    return [x for x in out if x.strip()]


def schema_changes(text: str) -> list[tuple[int, dict]]:
    """(offset, operation) for CREATE, ALTER and DROP TABLE. Statements below a "down" marker undo others and are ignored."""
    if down := DOWN.search(text):
        text = text[: down.start()]
    tidy = lambda s: " ".join(s.split())[:160]  # noqa: E731
    text = re.sub(r"--[^\n]*|/\*.*?\*/", lambda m: re.sub(r"[^\n]", " ", m.group()), text, flags=re.S)
    ops: list[tuple[int, dict]] = []
    name = r"[\"`\[]?(?:\w+[\"`\]]?\.[\"`\[]?)?(\w+)[\"`\]]?"
    for m in re.finditer(rf"\bcreate\s+(?:(?:global|local)\s+)?(temp(?:orary)?\s+|unlogged\s+)?table\s+(?:if\s+not\s+exists\s+)?{name}\s*\(", text, re.I):
        depth, i = 1, m.end()
        while i < len(text) and depth:
            depth += {"(": 1, ")": -1}.get(text[i], 0)
            i += 1
        cols: dict[str, str] = {}
        for part in split(text[m.end() : i - 1 if not depth else i]):
            c = re.match(r"\s*[\"`\[]?(\w+)[\"`\]]?(?:\s+(.+))?", part, re.S)
            if c and c.group(1).upper() not in NOT_COLUMN:
                cols[c.group(1).lower()] = tidy(c.group(2) or "")
        refs = re.findall(rf"\breferences\s+{name}", text[m.end() : i], re.I)
        ops.append((m.start(), {"op": "create", "t": m.group(2).lower(), "cols": cols, "refs": [r.lower() for r in refs], "to": i,
                                **({"open": True} if depth or HOLE in text[m.end() : i] else {})}))  # fmt: skip
    for m in re.finditer(rf"\balter\s+table\s+(?:if\s+exists\s+)?(?:only\s+)?{name}\s+([^;]+)", text, re.I):
        table = m.group(1).lower()
        for act in split(m.group(2)):
            if to := re.match(rf"\s*rename\s+(?:to|as)\s+{name}", act, re.I):
                ops.append((m.start(), {"op": "renametable", "t": table, "to_name": to.group(1).lower()}))
                continue
            a = re.match(r"\s*(add|drop|rename|alter|modify|change)\s+(?:column\s+)?(?:if\s+(?:not\s+)?exists\s+)?[\"`\[]?(\w+)[\"`\]]?\s*(.*)", act, re.I | re.S)
            if a and a.group(2).upper() not in (*NOT_COLUMN, "TO"):
                op, col, rest = a.group(1).lower(), a.group(2).lower(), tidy(a.group(3))
                if op == "change":  # MySQL: CHANGE old new definition
                    new, _, rest = rest.strip('"`').partition(" ")
                    ops.append((m.start(), {"op": "rename", "t": table, "col": col, "def": f"to {new}"}))
                    op, col = "modify", new.strip('"`').lower()
                ops.append((m.start(), {"op": op, "t": table, "col": col, "def": rest}))
    for m in re.finditer(rf"\bdrop\s+table\s+(?:if\s+exists\s+)?{name}", text, re.I):
        ops.append((m.start(), {"op": "droptable", "t": m.group(1).lower()}))
    ops.sort(key=lambda x: x[0])
    return ops


# ---------------------------------------------------------------- strings in code


class SqlStrings:
    """Mixin for the visitors: puts string literals back together and records the SQL in them.

    A string built with +, an f-string or .format() has holes. ``q += " AND ..."`` extends the statement
    recorded for q. The offsets of the pieces are kept, so a column is reported on its own line.
    """

    def sql_init(self) -> None:
        self.sql_seen: set[int] = set()  # nodes that are part of a longer string already read
        self.sql_vars: dict[tuple[str, str], tuple[list, list | None]] = {}  # (scope, name) -> (pieces, ref)

    def pieces(self, t: T, hole: str = HOLE) -> list[tuple[str, int]]:
        """[(text, offset in the file)]; the text has the length it has in the source."""
        ty = t.type
        if ty in ("string", "template_string"):
            holes = [k for k in t.kids if k.type in ("interpolation", "template_substitution")]
            raw = self.d.text(t)
            m = re.match(r"[A-Za-z]*(\"\"\"|'''|\"|'|`)", raw)
            if m is None:
                return [(HOLE, t.start)]
            out, at, end = [], t.start + len(m.group()), max(t.end - len(m.group(1)), t.start + len(m.group()))
            for k in [*holes, None]:
                stop = k.start if k is not None else end
                s = self.d.src[at:stop].decode("latin-1")  # one character per byte keeps the offsets
                s = re.sub(r"\\(.)", lambda e: "  " if e.group(1) in "nrt\n" else " " + e.group(1), s, flags=re.S)
                out.append((s.replace("{{", "{ ").replace("}}", "} ") if holes and ty == "string" else s, at))
                if k is not None:
                    out.append((hole, k.start))
                    at = k.end
            return out
        if ty == "concatenated_string":
            return [p for k in t.kids for p in self.pieces(k)]
        if ty in ("parenthesized_expression",) and len(t.kids) == 1:
            return self.pieces(t.kids[0])
        if ty in ("binary_operator", "binary_expression") and (op := t.get("operator")) is not None and self.d.text(op) == "+":
            return [*self.pieces(t.get("left")), *self.pieces(t.get("right"))]
        if ty == "binary_operator" and op is not None and self.d.text(op) == "%":  # "... %s" % x writes x into the text
            return [(re.sub(r"%(?:\(\w+\))?[a-z]", lambda m: HOLE + " " * (len(m.group()) - 1), p), at) for p, at in self.pieces(t.get("left"))]
        if ty == "identifier" and (known := self.sql_vars.get((self.scope.qual, self.d.text(t)))):
            return known[0]
        return [(HOLE, t.start)]

    def sql(self, t: T, tagged: bool = False) -> None:
        """Read a string expression once, from its outermost part."""
        if id(t) in self.sql_seen:
            return
        todo, strings = [t], False
        while todo:
            k = todo.pop()
            if k.type in ("string", "template_string"):
                self.sql_seen.add(id(k))
                strings = True
            elif k.type in ("concatenated_string", "binary_operator", "binary_expression", "parenthesized_expression"):
                self.sql_seen.add(id(k))
                todo += k.kids
        if strings and t.end - t.start > 12:
            self.sql_text(self.pieces(t, VALUE if tagged else HOLE), t)

    def sql_text(self, pieces: list[tuple[str, int]], t: T, old: list | None = None) -> list | None:
        text = "".join(p for p, _ in pieces)
        if not looks_like_sql(text):
            return None
        starts, n = [], 0
        for p, _ in pieces:
            starts.append(n)
            n += len(p)

        def line(at: int) -> int:
            i = max(bisect_right(starts, at) - 1, 0)
            return bisect_right(self.d.newlines, pieces[i][1] + min(at - starts[i], len(pieces[i][0])) - 1) + 1

        if DDL.match(text):
            undo = {"downgrade", "down", "rollback", "teardown", "tearDown"} & set(self.scope.qual.split("."))
            ops = [] if undo else schema_changes(text)
            for at, op in ops:
                end = op.pop("to", at)
                self.f.data.setdefault("sql", []).append({**op, "ln": line(at), "end": line(end)})
            return None
        q = read(text)
        if q is None or not q["tables"]:
            return None
        q["tables"] = {n: [line(at), w] for n, (at, w) in q["tables"].items()}
        q["columns"] = [[c, n, how, line(at), mode, quoted] for c, n, how, at, mode, quoted in q["columns"]]
        if old is not None:
            q["partial"] = True  # extended under some condition, most likely
            old[4] = q
            return old
        self.emit("sql", tuple(q["tables"]), t, q)
        return self.f.refs[-1]

    def sql_assign(self, left: T | None, right: T | None) -> None:
        """Remember the string a variable holds."""
        if left is None or right is None or left.type != "identifier" or right.type not in (
                "string", "template_string", "concatenated_string", "binary_operator", "binary_expression", "parenthesized_expression"):  # fmt: skip
            return
        ref = self.f.refs[-1] if self.f.refs and self.f.refs[-1][1] == "sql" else None
        self.sql_vars[self.scope.qual, self.d.text(left)] = (self.pieces(right), ref)

    def sql_extend(self, left: T | None, right: T | None) -> None:
        if left is None or right is None or left.type != "identifier":
            return
        key = (self.scope.qual, self.d.text(left))
        if known := self.sql_vars.get(key):
            pieces = [*known[0], *self.pieces(right)]
            self.sql_vars[key] = (pieces, self.sql_text(pieces, right, known[1]) or known[1])
