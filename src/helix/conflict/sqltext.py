"""Tables and columns named in SQL text. Lexical, not a SQL parser: enough to say which columns a statement uses.

Anything the reading cannot place (an unqualified name in a join) is returned with a lower confidence.
"""

from __future__ import annotations

import ast
import re

_START = re.compile(r"^\s*(select|insert|update|delete|replace|with|create|alter)\b", re.I)
_CREATE = re.compile(r"\bcreate\s+(?:temp(?:orary)?\s+)?table\s+(?:if\s+not\s+exists\s+)?([\w.\"`\[\]]+)\s*\(", re.I)
_ALTER = re.compile(r"\balter\s+table\s+(?:if\s+exists\s+)?([\w.\"`\[\]]+)\s+(add|drop|rename)\s+(?:column\s+)?"
                    r"(?:if\s+(?:not\s+)?exists\s+)?([\w\"`\[\]]+)(?:\s+to\s+([\w\"`\[\]]+))?([^;]*)", re.I)
_TABLE = re.compile(r"\b(?:from|join|into|update)\s+([\w.\"`\[\]]+)(?:\s+(?:as\s+)?([a-z_]\w*))?", re.I)
_CONSTRAINT = ("primary", "foreign", "unique", "check", "constraint", "index", "key", "exclude")
_WORDS = frozenset("""select insert update delete replace with from join into where and or not null is in on as set
 values order group by having limit offset asc desc distinct inner left right outer full cross natural using union all
 except intersect case when then else end exists between like ilike glob collate nocase true false returning conflict
 do nothing current_timestamp current_date recursive over partition cast ignore rollback abort fail default""".split())


def is_sql(text: str) -> bool:
    return bool(_START.match(text) or _CREATE.search(text) or _ALTER.search(text))


def _bare(name: str) -> str:
    return re.sub(r"[\"`\[\]]", "", name).rpartition(".")[2].lower()


def strings(tree: ast.AST) -> list[tuple[str, int]]:
    """SQL in the string literals under ``tree`` with its line. A formatted value becomes ``?``."""
    out, inside = [], set()
    for n in ast.walk(tree):
        if isinstance(n, ast.JoinedStr):
            inside |= {id(v) for v in n.values}
            text = "".join(str(v.value) if isinstance(v, ast.Constant) else " ? " for v in n.values)
        elif isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in inside:
            text = n.value
        else:
            continue
        if is_sql(text):
            out.append((text, n.lineno))
    return out


def _split(text: str) -> list[str]:
    """Top-level comma-separated parts."""
    parts, depth, start = [], 0, 0
    for i, ch in enumerate(text):
        depth += (ch == "(") - (ch == ")")
        if ch == "," and depth == 0:
            parts.append(text[start:i])
            start = i + 1
    return [*parts, text[start:]]


def tables(text: str) -> dict[str, dict[str, str]]:
    """``CREATE TABLE`` statements: table -> column -> its definition."""
    text, out = re.sub(r"--[^\n]*", "", text), {}
    for m in _CREATE.finditer(text):
        depth, end = 1, m.end()
        while end < len(text) and depth:
            depth += (text[end] == "(") - (text[end] == ")")
            end += 1
        cols = {}
        for part in _split(text[m.end():end - 1]):
            words = part.split(None, 1)
            if words and words[0].lower() not in _CONSTRAINT:
                cols[_bare(words[0])] = " ".join(words[1].split()) if len(words) > 1 else ""
        out[_bare(m[1])] = cols
    return out


def alterations(text: str) -> tuple[set[tuple[str, str]], dict[tuple[str, str], str]]:
    """``ALTER TABLE``: columns that go and columns that come, as (table, column)."""
    gone, new = set(), {}
    for table, verb, col, to, rest in _ALTER.findall(text):
        t, c = _bare(table), _bare(col)
        if verb.lower() == "add":
            new[t, c] = " ".join(rest.split())
        elif verb.lower() == "drop" or to:
            gone.add((t, c))
            if to:
                new[t, _bare(to)] = ""
    return gone, new


def optional(definition: str) -> bool:
    """Rows can be written without naming the column. Knows SQL definitions and the usual model annotations."""
    d = definition.lower()
    if any(k in d for k in ("default", "optional", "none", "nullable=true", "null=true", "autoincrement")):
        return True
    return "not null" not in d and "primary key" not in d and "nullable=false" not in d and bool(
        re.match(r"^(text|int|integer|real|blob|numeric|varchar|char|bool|date|time|decimal|double|float|bigint|json)",
                 d)) and not re.match(r"^(int|bool|float|str)$", definition)


def columns(sql: str) -> dict[tuple[str, str], float]:
    """(table, column) -> confidence that the statement uses it."""
    if _CREATE.search(sql) or _ALTER.search(sql):
        return {}
    sql = re.sub(r"'(?:[^']|'')*'", " ", sql)
    names: dict[str, str] = {}
    for table, alias in _TABLE.findall(sql):
        names[_bare(table)] = _bare(table)
        if alias and alias.lower() not in _WORDS:
            names[alias.lower()] = _bare(table)
    known = set(names.values())
    defined = {a.lower() for a in re.findall(r"\bas\s+([a-z_]\w*)", sql, re.I)}
    out: dict[tuple[str, str], float] = {}
    for m in re.finditer(r"(?<![\w:@$%.])(?:([a-z_]\w*)\s*\.\s*)?\"?([a-z_]\w*)\"?", sql, re.I):
        owner, word = (m[1] or "").lower(), m[2].lower()
        if owner:
            if owner in names:
                out[names[owner], word] = 1.0
            continue
        after = sql[m.end():m.end() + 1] == "("  # a function, not a column
        if word in _WORDS or word in names or word in defined or after:
            continue
        for t in known:
            out.setdefault((t, word), 1.0 if len(known) == 1 else 0.5)
    return out


def everything(sql: str, table: str) -> bool:
    """The statement depends on all columns of the table: ``SELECT *`` or an INSERT that names none."""
    put = inserted(sql)
    if put and put[0] == table and put[1] is None:
        return True
    return table in {_bare(t) for t, _ in _TABLE.findall(sql)} and bool(
        re.search(r"(?:\bselect\s+(?:distinct\s+)?|,\s*|\w\.)\*", sql, re.I))


def inserted(sql: str) -> tuple[str, set[str] | None] | None:
    """(table, named columns) of an INSERT; None for the columns when it relies on their order."""
    m = re.search(r"\b(?:insert|replace)\b[^;(]*?\binto\s+([\w.\"`\[\]]+)\s*(\(([^)]*)\))?", sql, re.I)
    if not m:
        return None
    return _bare(m[1]), {_bare(c.strip()) for c in m[3].split(",")} if m[3] and "select" not in m[3].lower() else None


def extends(old: str, new: str) -> bool:
    """``new`` does what ``old`` does and only names further columns or adds optional ones to a table."""
    if tables(old) or tables(new):
        a, b = tables(old), tables(new)
        return all(t in b and all(b[t].get(c) == d for c, d in cols.items()) for t, cols in a.items()) and all(
            optional(d) for t, cols in b.items() if t in a for c, d in cols.items() if c not in a[t])
    x, y = (" ".join(s.split()) for s in (old, new))
    select = re.compile(r"^select\s+(.*?)\s+(from\b.*)$", re.I)
    p, q = select.match(x), select.match(y)
    if p and q:
        a, b = ([c.strip().lower() for c in _split(m[1])] for m in (p, q))
        return p[2] == q[2] and set(a) <= set(b) and "distinct" not in x.lower()
    i, j = inserted(x), inserted(y)
    if i and j and i[1] is not None and j[1] is not None:
        tail = [re.sub(r"\s+|\?|:\w+|%s|%\(\w+\)s|,", "", s.partition(")")[2]).lower() for s in (x, y)]
        return i[0] == j[0] and i[1] <= j[1] and tail[0] == tail[1]
    return False
