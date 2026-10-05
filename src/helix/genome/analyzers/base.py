"""What an analyzer produces, and the registry that maps files to analyzers.

An analyzer sees one file's bytes and nothing else, and its Facts never contain the path, so a
result can be cached by content and reused after a move. Everything that needs a second file
(import resolution, call targets, endpoint prefixes) happens in ``genome.linker``.

Expressions that the linker must resolve are *chains*: a tuple whose first item is a base and
whose other items are operations. ``self.repo.get(k).name`` is
``("@self", ".repo", ".get", "()", ".name")``.

  base  ``name`` a lexical name, ``:T`` a value annotated with type text T, ``@self`` ``@cls``
        ``@super``, ``@req:x`` a CommonJS require, ``#`` a builtin literal, ``?`` unknown
  op    ``.x`` attribute, ``()`` call, ``[]`` subscript, ``<iter>`` element of an iteration,
        ``<enter>`` value bound by a with statement
"""

from __future__ import annotations

import hashlib
import json
import re
import zlib
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Iterable, Protocol, runtime_checkable

Chain = tuple[str, ...]


@dataclass
class Facts:
    """Everything one file says about itself. JSON-serialisable; field contents are plain data."""

    language: str = ""
    # symbol dicts: Node fields without id/path, plus "sketch" (token shingles for rename detection)
    # and "tokens" (digest of every token the symbol owns, a second opinion on whether it changed)
    symbols: list[dict] = field(default_factory=list)
    # {m: module, l: relative level, n: imported name | None | "*" | "=", a: local alias, s: scope, ln: line}
    imports: list[dict] = field(default_factory=list)
    # {n: exported name | "*", o: original name, m: module or None, ln}. Python uses it for __all__.
    exports: list[dict] = field(default_factory=list)
    # [source symbol, kind, chain, line, extra, lookup scope]; kind: call | ref | type | inherit | sql
    # extra for a call is [positional count, keyword names, has *args/**kwargs]
    refs: list[list] = field(default_factory=list)
    # scope -> local name -> possible values as chains (None entry: an assignment we cannot type)
    locals: dict[str, dict[str, list]] = field(default_factory=dict)
    # class qualname -> attribute -> [[scope, chain | None], ...]
    attr_types: dict[str, dict[str, list]] = field(default_factory=dict)
    returns: dict[str, list] = field(default_factory=dict)  # scope -> returned or yielded chains
    endpoints: list[dict] = field(default_factory=list)  # {s, h: handler chain|None, m: [methods], p, r, ln}
    mounts: list[dict] = field(default_factory=list)  # {s, c: router chain, p: prefix, r: parent chain}
    requests: list[dict] = field(default_factory=list)  # {s, m, p, r, ln}
    # nodes with repository-wide ids (config:X, package:x, table:t); {id, kind, name, ...Node fields}
    globals: list[dict] = field(default_factory=list)
    # [src scope, dst, edge kind, line, attrs]; dst is a global id, or "::qual" for this file
    links: list[list] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)  # analyzer specific, e.g. tsconfig paths
    body_hash: str = ""  # module level code outside every symbol; imports excluded
    error: str = ""

    def dumps(self) -> bytes:
        # vars() and not asdict(): the contents are plain data already, and a deep copy is slow
        return zlib.compress(json.dumps(vars(self), separators=(",", ":")).encode(), 1)

    @classmethod
    def loads(cls, raw: bytes) -> "Facts":
        return cls(**json.loads(zlib.decompress(raw)))


@runtime_checkable
class Analyzer(Protocol):
    name: str
    version: str  # change it whenever output changes; it is part of the cache key

    def variant(self, path: str) -> str | None:
        """None if the file is not handled, else a tag that selects the grammar or file format."""

    def analyze(self, data: bytes, variant: str) -> Facts: ...


class Registry:
    """Later registrations win, so a third party can replace a built-in analyzer."""

    def __init__(self, analyzers: Iterable[Analyzer] = ()):
        self._items: list[Analyzer] = list(analyzers)

    def register(self, analyzer: Analyzer) -> None:
        self._items.append(analyzer)

    def find(self, path: str) -> tuple[Analyzer, str] | None:
        for a in reversed(self._items):
            v = a.variant(path)
            if v is not None:
                return a, v
        return None

    def __iter__(self):
        return iter(self._items)


_extra: list[Analyzer] = []


def register(analyzer: Analyzer) -> None:
    """Add an analyzer to every registry created by default_registry() from now on."""
    _extra.append(analyzer)


def default_registry() -> Registry:
    from .config import ConfigAnalyzer
    from .python import PythonAnalyzer
    from .typescript import TypeScriptAnalyzer

    return Registry([ConfigAnalyzer(), PythonAnalyzer(), TypeScriptAnalyzer(), *_extra])


# ----------------------------------------------------------------------- text helpers


def digest(*parts: Any) -> str:
    return hashlib.sha256("\x1f".join(str(p) for p in parts).encode("utf-8", "replace")).hexdigest()[:16]


_SECRET_NAME = re.compile(r"(secret|passw|token|api_?key|private_?key|credential|auth_?key)", re.I)
_SECRET_VALUE = re.compile(
    r"(sk-[\w-]{12,}|gh[pousr]_\w{20,}|AKIA[0-9A-Z]{12,}|xox[abpr]-[\w-]{10,}|-----BEGIN|AIza[\w-]{30,}|://[^/\s:@]+:[^/\s@{}]+@)"
)


def redact(name: str, text: str | None) -> str | None:
    """Snapshots are stored and served, so string values that look like credentials stay out of them."""
    if text and (_SECRET_VALUE.search(text) or (_SECRET_NAME.search(name) and re.search(r"['\"`][^'\"`]{6,}", text))):
        return "<redacted>"
    return text


_SIMPLE_STR = re.compile(r"'([^'\"\\\n]*)'")


def tidy(text: str, limit: int = 400) -> str:
    """Readable one-line source text; formatting differences mostly disappear."""
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"([(\[{]) | (?=[)\]}])", r"\1", text)
    text = re.sub(r",(?=[)\]])", "", text) if not re.search(r"\([^(),]*,\)", text) else text
    text = _SIMPLE_STR.sub(r'"\1"', text)
    return text if len(text) <= limit else text[:limit] + "..."


# ----------------------------------------------------------------------- syntax trees


class T:
    """Light copy of a tree-sitter node. Attribute access on the bindings is slow and we visit often."""

    __slots__ = ("type", "start", "end", "kids", "field", "skip")

    def __init__(self, type: str, start: int, end: int, field: str | None):
        self.type, self.start, self.end, self.field = type, start, end, field
        self.kids: list[T] = []
        self.skip = False  # leave out of the enclosing body hash: it has a node of its own

    def get(self, name: str) -> "T | None":
        for k in self.kids:
            if k.field == name:
                return k
        return None

    def all(self, name: str) -> "list[T]":
        return [k for k in self.kids if k.field == name]

    def first(self, *types: str) -> "T | None":
        for k in self.kids:
            if k.type in types:
                return k
        return None


_DROP = frozenset("( ) [ ] { } , ; : ` ${ \" '".split()) | {"comment", "html_comment", "line_continuation"}
_SILENT = frozenset("; ` ${ \" '".split()) | {"comment", "html_comment", "line_continuation"}
_BYTES = re.compile(r"[rR]?[bB]")


IMPORTS = "@imports"  # owner of import and export statements in Doc.spans


class Doc:
    """A parsed file: source bytes, light tree, line lookup and canonical form."""

    # formatting-only alternatives collapse to one spelling
    ALIAS = {"expression_list": "tuple", "pattern_list": "tuple_pattern", "with_clause": "with"}
    UNWRAP = frozenset({"parenthesized_expression", "expression_statement"})
    BRANCH = frozenset(
        "if_statement elif_clause for_statement while_statement except_clause conditional_expression "
        "boolean_operator case_clause for_in_clause if_clause for_in_statement do_statement catch_clause "
        "ternary_expression switch_case && || ??".split()
    )

    # Whitespace between children counts here: the grammar leaves literal text outside its nodes.
    VERBATIM = frozenset({"string", "string_content", "format_specifier", "template_string", "string_fragment", "regex"})
    UNORDERED = frozenset({"interface_body", "object_type", "enum_body", "class_body"})  # separators are "," or ";"
    BLANK = b" \t\r\n\f\\\xef\xbb\xbf"

    def __init__(self, src: bytes, tree):
        self.src = src
        self.newlines = [i for i, b in enumerate(src) if b == 10]
        self.error_line = 0
        # Every token in file order as (offset, text), independent of canon(): the check that a change
        # which canon() failed to express is still noticed. See token_digests().
        self.net: list[tuple[int, str]] = []
        self.spans: list[tuple[int, int, str | None]] = []  # who owns which bytes; None hides them
        self.unordered: set[str] = set()  # symbols whose member order means nothing
        root = tree.root_node
        broken = root.has_error
        cur = tree.walk()
        self.root = T(root.type, 0, len(src), None)
        stack, ends, marks = [self.root], [0], [0]
        net = self.net
        if not cur.goto_first_child():
            return
        while True:
            n = cur.node
            ty, start, end = n.type, n.start_byte, n.end_byte
            if broken and not self.error_line and (ty == "ERROR" or n.is_missing):
                self.error_line = n.start_point[0] + 1
            parent = stack[-1]
            if start > ends[-1]:
                self.gap(parent, ends[-1], start)
            ends[-1] = end
            if ty in _DROP:
                if ty not in _SILENT and not (ty == "," and parent.type in self.UNORDERED):
                    net.append((start, ty))
                # A comma or colon whose position carries meaning: [, a]   x[a,]   x[:n]
                if ty == "," and parent.type in ("array", "array_pattern"):
                    if not parent.kids or parent.kids[-1].type == ",":
                        parent.kids.append(T("hole", start, start, None))
                    parent.kids.append(T(",", start, end, None))
                elif ty == "," and parent.type == "subscript" or ty == ":" and parent.type == "slice":
                    parent.kids.append(T(ty, start, end, None))
            else:
                t = T(ty, start, end, cur.field_name)
                parent.kids.append(t)
                if cur.goto_first_child():
                    stack.append(t)
                    ends.append(start)
                    marks.append(len(net))
                    continue
                if ty != "pass_statement" and ty != "pass" and end > start:
                    net.append((start, self.leaf(t)))
            while not cur.goto_next_sibling():
                cur.goto_parent()
                done, last, mark = stack.pop(), ends.pop(), marks.pop()
                if done.end > last:
                    self.gap(done, last, done.end)
                if done.type in ("array", "array_pattern"):
                    done.kids = [k for k in done.kids if k.type != ","]
                elif done.type == "subscript" and len(done.all("subscript")) > 1:
                    done.kids = [k for k in done.kids if k.type != ","]
                elif done.type in ("string", "concatenated_string"):
                    v = self.constant(done)
                    net[mark:] = [(done.start, v)] if v is not None else self.string_tokens(done, net[mark:])
                if not stack:
                    return

    def string_tokens(self, t: T, tokens: list[tuple[int, str]]) -> list[tuple[int, str]]:
        """Tokens of a string with interpolations."""
        return tokens

    def gap(self, parent: T, a: int, b: int) -> None:
        """Text that no child covers. Tree-sitter leaves some inside f-strings, and it is part of the value."""
        if parent.type in self.VERBATIM or self.src[a:b].strip(self.BLANK):
            t = T("text", a, b, None)
            parent.kids.append(t)
            self.net.append((a, self.text(t)))

    def leaf(self, t: T) -> str:
        s = self.text(t)
        if t.type == "string_start":  # the quote style is formatting, the prefix is not
            return "".join(sorted(s.lower().rstrip("'\"").replace("u", "")))
        if t.type == "string_end":
            return ""
        if t.type == "jsx_text":  # line breaks and indentation are dropped, spaces within a line are not
            lines = s.split("\n")
            last = len(lines) - 1
            lines = [x if i == last else x.rstrip() for i, x in enumerate(x if i == 0 else x.lstrip() for i, x in enumerate(lines))]
            return " ".join(x for x in lines if x)
        return s.lower() if t.type in ("integer", "float", "number") else s

    def constant(self, t: T) -> str | None:
        """Comparable form of a literal string, joining adjacent parts; None if it has interpolations."""
        if t.type == "string":
            s = self.string(t)
            return None if s is None else "s" + repr(s)
        parts = [self.string(k) if k.type == "string" and not _BYTES.match(self.text(k)) else None for k in t.kids]
        return None if not parts or None in parts else "s" + repr("".join(p for p in parts if p is not None))

    def token_digests(self) -> dict[str, str]:
        """Digest of the tokens each symbol owns, "" for the rest of the file and
        IMPORTS for its import and export statements. Comments, parentheses,
        trailing commas, quotes and semicolons do not count; everything else does."""
        out: dict[str, list[str]] = defaultdict(list)
        spans = sorted(self.spans, key=lambda s: (s[0], -s[1], s[2] is None))
        active: list[tuple[int, str | None]] = []
        i, net = 0, self.net
        for k, (pos, text) in enumerate(net):
            while i < len(spans) and spans[i][0] <= pos:
                active.append((spans[i][1], spans[i][2]))
                i += 1
            while active and active[-1][0] <= pos:
                active.pop()
            if text in ("(", ")", "") or text == "," and k + 1 < len(net) and net[k + 1][1] in (")", "]", "}"):
                continue
            owner = active[-1][1] if active else ""
            if owner is not None:
                out[owner].append(text)
        return {q: digest(*(sorted(v) if q in self.unordered else v)) for q, v in out.items()}

    def text(self, t: T) -> str:
        return self.src[t.start : t.end].decode("utf-8", "replace")

    def line(self, t: T) -> int:
        return bisect_right(self.newlines, t.start - 1) + 1 if t.start else 1

    def end_line(self, t: T) -> int:
        return bisect_right(self.newlines, max(t.end - 2, 0)) + 1

    def string(self, t: T) -> str | None:
        """Value of a string literal without interpolation, else None."""
        raise NotImplementedError

    def canon(self, t: T, out: list[str], field: str | None = None) -> int:
        """Append formatting-independent tokens for t; returns the number of branch points.

        Field names are part of the output, because ``for (a;;)`` and ``for (;a;)`` have equal children.
        """
        ty = t.type
        if t.skip or ty == "pass_statement":
            return 0
        n = 1 if ty in self.BRANCH else 0
        field = field or t.field
        kids = t.kids
        head = f"{field}:" if field else ""
        if ty in ("string", "concatenated_string"):
            s = self.constant(t)
            if s is not None:
                out.append(head + s)
                return n
        if not kids:
            if ty == "jsx_text":
                s = self.leaf(t)
                if s:
                    out.append(s)
            elif ty != "string_end":
                out.append(head + ("<hole>" if ty == "hole" else self.leaf(t)))
            return n
        if len(kids) == 1:
            only = kids[0].type
            if ty in self.UNWRAP or ty == "argument_list" and only == "generator_expression" or ty == "required_parameter" and only == "identifier":
                return n + self.canon(kids[0], out, field)
        if ty == "arrow_function" and kids[0].field == "parameter":  # x => y is (x) => y
            out += [f"({head}{ty}", "(parameters:formal_parameters"]
            n += self.canon(kids[0], out, "pattern")
            out.append(")")
            kids = kids[1:]
        else:
            out.append("(" + head + self.ALIAS.get(ty, ty))
        for k in kids:
            n += self.canon(k, out)
        out.append(")")
        return n

    def hash(self, *ts: T | None) -> str:
        out: list[str] = []
        for t in ts:
            if t is not None:
                self.canon(t, out)
            out.append("|")
        return digest(*out)


def sketch(tokens: list[str], k: int = 48) -> list[int]:
    """Bottom-k hashes of token trigrams: enough to estimate how similar two bodies are."""
    words = [t for t in tokens if t != ")"]
    if len(words) < 3:
        return []
    grams = {zlib.crc32("\x1f".join(words[i : i + 3]).encode("utf-8", "replace")) for i in range(len(words) - 2)}
    return sorted(grams)[:k]


def similarity(a: list[int], b: list[int], k: int = 48) -> float:
    if not a or not b:
        return 0.0
    sa, sb = set(a), set(b)
    union = sorted(sa | sb)[:k]
    return sum(1 for x in union if x in sa and x in sb) / len(union)
