"""Join per-file facts into one graph.

Certainty rule. Evaluating an expression yields a list of candidate values and a flag. Exactly one
candidate with nothing unknown along the way gives a RESOLVER edge. Several candidates, a name-only
match or a possible override give HEURISTIC edges below 0.6.

Incremental rule. The edges of one file are computed as a *cell*: a pure function of the file and of
the questions it asked about the rest of the repository (what a module path resolves to, what a file
exposes, which methods have a name). The questions and their answers are recorded. In a later
snapshot a cell is reused only if every question still has the same answer, so added, deleted,
renamed and shadowing modules need no special treatment.

For a cell to be pure, evaluation order must not matter, and recursion is where it would: the value
of ``a`` seen while evaluating ``b`` may be cut short because ``b`` is in progress. Results that
depended on such a cut are therefore kept for the current cell only and never shared (``cached``).
"""

from __future__ import annotations

import builtins
import collections.abc
import json
import posixpath
import re
import sys
import unittest
from collections import OrderedDict, defaultdict
from functools import lru_cache
from typing import Any, Callable

from ..core.models import Edge, EdgeKind, Node, NodeKind, Provenance
from .analyzers.base import Facts, digest
from .analyzers.config import package_id

RESOLVED = 0.95
OPERATOR = 0.55
PARTIAL = 0.4
AMBIGUOUS = 0.5
ROUNDS = 2  # how often argument values are carried from callers into parameters
MAX_PASSED = 16  # more kinds of argument than this say nothing about a parameter
MAX_UNRESOLVED = 40  # listed per symbol; the rest is counted
STDLIB = frozenset(sys.stdlib_module_names)
BUILTINS = frozenset(dir(builtins))
NODE_BUILTINS = frozenset(
    "assert async_hooks buffer child_process cluster console constants crypto dgram dns events fs http http2 https "
    "inspector module net os path perf_hooks process punycode querystring readline repl stream string_decoder "
    "timers tls tty url util v8 vm worker_threads zlib test".split()
)
# import name -> distribution name, where they differ and are common
DISTRIBUTIONS = {
    "yaml": "pyyaml", "sklearn": "scikit-learn", "PIL": "pillow", "cv2": "opencv-python", "bs4": "beautifulsoup4",
    "dateutil": "python-dateutil", "dotenv": "python-dotenv", "jwt": "pyjwt", "attr": "attrs", "git": "gitpython",
    "tree_sitter": "tree-sitter", "psycopg2": "psycopg2", "rest_framework": "djangorestframework",
}  # fmt: skip
# methods of builtin and library objects: a name-only match on these means nothing
COMMON = frozenset(
    "get set add pop update items keys values append extend insert remove clear copy index count sort reverse join split "
    "strip lstrip rstrip replace format encode decode lower upper title startswith endswith find read write close open "
    "seek flush readline readlines run start stop send recv next map filter reduce forEach push shift slice splice "
    "concat then catch finally toString call apply bind has delete size entries includes indexOf some every keys exists "
    "mkdir match search sub group groups test exec parse stringify log info debug warning warn error exception critical "
    "main setUp tearDown execute commit rollback fetchone fetchall cursor connect all first filter_by query save json text "
    "sum mean min max any dot reshape astype tolist item shape name path status data result wait submit put post patch "
    "discard union intersection difference isdigit isalpha fromkeys setdefault popitem resolve reject render "
    "assert_called_once assert_called_once_with toBe toEqual on off emit once use listen".split()
)
CLASS_SETUP = ("setUp", "tearDown", "setUpClass", "tearDownClass", "asyncSetUp", "asyncTearDown", "setup_method", "teardown_method",
               "setup_class", "teardown_class")  # fmt: skip
MODULE_SETUP = ("setUpModule", "tearDownModule", "setup_module", "teardown_module", "setup_function", "teardown_function")
JS_EXT = (".ts", ".tsx", ".d.ts", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts")
SEQ = frozenset(
    "list List Sequence MutableSequence Iterable Iterator AsyncIterator AsyncIterable Generator AsyncGenerator set Set "
    "frozenset FrozenSet deque Collection tuple Tuple Array ReadonlyArray ReadonlySet QuerySet AbstractSet".split()
)
FIELD_MAKERS = re.compile(r"(^|\.)(field|Field|ib|attrib|Column|mapped_column|relationship)\(\)$")  # describe a value, are not it
TEST_DIR = re.compile(r"(^|/)(tests?|__tests__|fixtures|testdata)/")
MAPS = frozenset("dict Dict Mapping MutableMapping defaultdict DefaultDict OrderedDict Map ReadonlyMap Record WeakMap".split())
TRANSPARENT = frozenset(
    "Optional Annotated Awaitable Coroutine Promise PromiseLike Readonly Partial Required Final ClassVar NonNullable "
    "Mapped ContextManager AbstractContextManager AsyncContextManager".split()
)
NONE_TYPES = frozenset(("None", "null", "undefined", "NoneType", "void", ""))
HTTP_ANY = "ANY"

GUESS = ("guess",)  # among the questions behind a value: it rests on arguments seen at calls
SEEN, SEEN_BEFORE = ("observed", False), ("observed", True)  # likewise: on types seen in a run, before a change
Value = tuple  # (kind, ...) with kind: mod ns cls inst func var field prop cont contm ext gen
Result = tuple[list, bool]
NOTHING: Result = ([], False)
MAX_NESTING = 1500  # evaluation steps in progress; beyond it the rest is evaluated first, see cached()
MAX_DETOURS = 40  # how often in a row

# Limits. Values form a set that grows by union, and a set over its limit becomes one marker that swallows
# whatever is added later. So the outcome does not depend on the order in which the parts were added.
MANY: Value = ("many",)  # more things of this repository than can be told apart: unknown
MANY_EXT: Value = ("ext", "?")  # several things from outside, no longer told apart
MAX_VALUES = 64
MAX_EXT = 16
MAX_CUT = 100_000  # results per file that rest on a cut recursion, see cell()
LIMIT = ("limit",)  # among the questions behind a value: a limit was reached


# Members that well-known outside base classes have, so that a mixin next to one of them stays resolvable.
KNOWN_BASES: dict[str, frozenset] = {n: frozenset(dir(t)) for n, t in vars(builtins).items() if isinstance(t, type)}
KNOWN_BASES |= {"abc.ABC": frozenset(), "unittest.TestCase": frozenset(dir(unittest.TestCase)), "enum.Enum": frozenset(("name", "value")),
                "typing.NamedTuple": frozenset(("_replace", "_asdict", "_fields", "_make", "count", "index"))}  # fmt: skip


# What the methods that collections.abc adds call on the class itself.
_MAPPING = {"get": ("__getitem__",), "__contains__": ("__getitem__",), "keys": ("__iter__", "__len__"), "items": ("__iter__", "__getitem__", "__len__"),
            "values": ("__iter__", "__getitem__", "__len__"), "__eq__": ("__iter__", "__getitem__", "__len__"), "__ne__": ("__iter__", "__getitem__", "__len__")}  # fmt: skip
_CHANGES = {"pop": ("__getitem__", "__delitem__"), "popitem": ("__iter__", "__getitem__", "__delitem__"), "clear": ("__iter__", "__getitem__", "__delitem__"),
            "update": ("__setitem__",), "setdefault": ("__getitem__", "__setitem__")}  # fmt: skip
_SET = {**{f"__{x}__": ("__contains__", "__iter__", "__len__") for x in "le lt gt ge eq ne and or sub xor rand ror rsub rxor".split()},
        "isdisjoint": ("__contains__",)}  # fmt: skip
_SEQUENCE = {"__iter__": ("__getitem__",), "__contains__": ("__iter__", "__getitem__"), "__reversed__": ("__len__", "__getitem__"),
             "index": ("__getitem__",), "count": ("__iter__", "__getitem__")}  # fmt: skip
MIXINS = {"Mapping": _MAPPING, "MutableMapping": _MAPPING | _CHANGES, "Set": _SET, "Sequence": _SEQUENCE, "MutableSequence": _SEQUENCE,
          "MutableSet": _SET | {"remove": ("__contains__", "discard"), "pop": ("__iter__", "discard"), "clear": ("__iter__", "discard"),
                                "__ior__": ("add",), "__isub__": ("discard",), "__iand__": ("discard",)}}  # fmt: skip
KNOWN_BASES |= {m + n: frozenset(dir(getattr(collections.abc, n))) for m in ("collections.abc.", "typing.") for n in MIXINS}
FALLBACK = {"__contains__": ("__iter__", "__getitem__"), "__iter__": ("__getitem__",), "__reversed__": ("__len__", "__getitem__"), "__str__": ("__repr__",),
            "__format__": ("__str__",), "__ne__": ("__eq__",), "<bool>": ("__bool__", "__len__")}  # fmt: skip


def merge(out: list, vals: list) -> bool:
    """Add values not yet present. ("inst", id) is exactly that class, ("inst", id, "+") may be a subclass;
    ("func", id, "o") was found only as a possible override. Returns whether a limit applies to the result."""
    if len(vals) == 1 and not out:
        out.append(vals[0])
        return vals[0] == MANY or vals[0] == MANY_EXT
    for v in vals:
        if v in out:
            continue
        if v[0] in ("cls", "inst", "func", "prop"):
            kind, sid = v[0], v[1]
            for i, x in enumerate(out):
                if x[0] == kind and x[1] == sid:
                    if len(v) != len(x) and (len(v) > 2) == (kind in ("cls", "inst")):
                        out[i] = v
                    break
            else:
                out.append(v)
        else:
            out.append(v)
    if len(out) <= MAX_EXT and MANY not in out and MANY_EXT not in out:
        return False
    ext = [i for i, v in enumerate(out) if v[0] == "ext"]
    if MANY in out or len(out) - len(ext) > MAX_VALUES:
        out[:] = [MANY]
    elif len(ext) > MAX_EXT or MANY_EXT in out:
        out[:] = [MANY_EXT if v[0] == "ext" else v for i, v in enumerate(out) if v[0] != "ext" or i == ext[0]]
    else:
        return False
    return True


def one(vals: list) -> bool:
    """Exactly one candidate."""
    return len(vals) == 1 and vals[0] != MANY and vals[0] != MANY_EXT


def pool(into: dict, vals: list) -> None:
    """merge() without a limit, for long lists."""
    for v in vals:
        key = v[:2] if v[0] in ("cls", "inst", "func", "prop") else v
        old = into.get(key)
        if old is None or len(v) != len(old) and (len(v) > 2) == (v[0] in ("cls", "inst")):
            into[key] = v


class TooDeep(Exception):
    """Carries the evaluation to do first."""


class TooMuch(Exception):
    pass


def split_top(text: str, sep: str) -> list[str]:
    out, depth, cur = [], 0, ""
    for ch in text:
        if ch in "([{<":
            depth += 1
        elif ch in ")]}>":
            depth -= 1
        if ch == sep and depth == 0:
            out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    out.append(cur.strip())
    return out


@lru_cache(maxsize=100_000)
def is_test_path(path: str) -> bool:
    base = path.rsplit("/", 1)[-1]
    if base.endswith(".py"):
        return base.startswith("test_") or base.endswith("_test.py") or base in ("tests.py", "conftest.py")
    return bool(re.search(r"\.(test|spec|cy|e2e)\.[cm]?[jt]sx?$", base)) or ("__tests__/" in path and base.endswith(JS_EXT))


OBSERVED_ATTRS = ("typing_only", "property", "abstractmethod", "settings", "env_prefix", "form", "bases", "fixture", "generator", "router", "nested", "autouse",
                  "alternatives", "dataclass", "decorators", "defaults", "instance_attrs", "staticmethod", "classmethod")


class FileIndex:
    """What can be derived from one file alone: its nodes, lookup tables and exposed interface."""

    def __init__(self, path: str, f: Facts | None, sha: str, extra: dict):
        self.path, self.facts, self.test = path, f, is_test_path(path)
        self.nodes: dict[str, Node] = {}
        self.contains: list[Edge] = []
        self.syms: dict[str, dict] = {s["qualname"]: s for s in f.symbols} if f else {}
        self.imports: dict[tuple[str, str], list[dict]] = {}  # (scope, alias) -> imports
        self.stars: list[dict] = []
        self.exports: dict[str, list[dict]] = {}
        self.members: dict[str, dict[str, str]] = {}  # class id -> member -> symbol id
        self.prefixes: set[str] = set()  # TypeScript namespaces
        self.names: list[tuple[str, str]] = []  # (name, id) offered to name-only matching
        self.inherits: dict[str, list] = {}  # class id -> [(chain, scope)]
        self.injected: list[str] = []  # tests and fixtures, whose parameters pytest fills in
        attrs = dict(extra)
        if self.test:
            attrs["test"] = True
        self.nodes[path] = Node(
            id=path, kind=NodeKind.FILE, name=path.rsplit("/", 1)[-1], path=path, language=f.language if f else "",
            start_line=1, end_line=attrs.pop("lines", 0), body_hash=(f.body_hash if f else sha[:16]), attrs=attrs,
        )  # fmt: skip
        self.contain(posixpath.dirname(path) or ".", path, 1)
        self.family = ""
        self.interface = ""
        if f:
            self.family = "js" if f.language in ("typescript", "javascript") else f.language
            self.read(f)
            self.interface = self.fingerprint(f)

    def contain(self, src: str, dst: str, line: int) -> None:
        self.contains.append(Edge(src=src, dst=dst, kind=EdgeKind.CONTAINS, evidence=f"{self.path}:{line}"))

    def read(self, f: Facts) -> None:
        path, table = self.path, self.syms
        for q, s in table.items():
            nid, kind = f"{path}::{q}", s["kind"]
            head, _, last = q.rpartition(".")
            if self.test and f.language == "python" and s["name"].startswith("test") and not s["attrs"].get("nested"):
                owner = table.get(head)
                if kind == "function" or kind == "method" and owner and (
                    owner["name"].startswith("Test") or any("TestCase" in b for b in owner["attrs"].get("bases", []))):  # fmt: skip
                    kind = "test"
            data = {k: v for k, v in s.items() if k not in ("sketch", "tokens", "at")}
            data.update(kind=kind, attrs=dict(s["attrs"]), is_public=s["is_public"] and kind != "test")
            self.nodes[nid] = Node(id=nid, path=path, language=f.language, **data)
            parent = head
            while parent and parent not in table:
                parent = parent.rpartition(".")[0]
            self.contain(f"{path}::{parent}" if parent else path, nid, s["start_line"])
            if kind == "test" or s["attrs"].get("fixture") or self.test and kind == "method" and s["name"].startswith("test"):
                self.injected.append(q)
            if s["kind"] == "test":
                continue
            if head in table and table[head]["kind"] in ("class", "type", "db_model"):
                if not (s["attrs"].get("typing_only") and table[head]["attrs"].get("bases")):  # a base class has the real one
                    self.members.setdefault(f"{path}::{head}", {})[last] = nid
            if head and "." not in head and head not in table:
                self.prefixes.add(head)
            if not self.test and s["kind"] in ("function", "method", "class", "db_model") and not s["attrs"].get("nested"):
                self.names.append((s["name"], nid))
        for i in f.imports:
            if i["n"] == "*":
                self.stars.append(i)
            elif i["a"]:
                self.imports.setdefault((i["s"], i["a"]), []).append(i)
        for e in f.exports:
            self.exports.setdefault(e["n"], []).append(e)
        for r in f.refs:
            if r[1] == "inherit":
                self.inherits.setdefault(f"{path}::{r[0]}", []).append((r[2], r[5]))
        # Attributes assigned from outside: "obj.x = v", and "module.f = v", which replaces f for everyone.
        self.written: set[str] = set()
        self.patched: set[str] = set()
        aliases = {i["a"] for i in f.imports}
        for r in f.refs if not self.test else []:
            if r[4] == "write" and r[2][-1][0] == ".":
                (self.patched if r[2][0] in aliases else self.written).add(r[2][-1][1:])
        self.late = {q for q, s in self.syms.items() if "." not in q and any(i["ln"] > s["start_line"] and not i["s"] for i in self.stars)}
        self.dynamic = any(r[2][:1] in (["globals"], ["setattr"], ["exec"]) for r in f.refs)

    def fingerprint(self, f: Facts) -> str:
        """Digest of everything another file's evaluation can observe here.

        Line numbers and most of a function body are invisible from outside. The exception is a local
        name that an unannotated return value or attribute goes through, so those are followed.
        """
        parents = f.data.get("parents", {})
        seen: dict[str, Any] = {}
        todo = [(s, ch) for s, chains in f.returns.items() for ch in chains]
        todo += [(e[0], e[1]) for attrs in f.attr_types.values() for entries in attrs.values() for e in entries]
        todo += [(q.rpartition(".")[0], ch) for q, chains in f.locals.get("=", {}).items() for ch in chains]
        todo += [(q.rpartition(".")[0], ch) for q, chains in f.data.get("wrapped", {}).items() for ch in chains]
        todo += [(q, [":" + s["signature"]["returns"]]) for q, s in self.syms.items() if (s["signature"] or {}).get("returns")]
        while todo:
            scope, chain = todo.pop()
            if not chain:
                continue
            if chain[0][0] == "@" and (group := f.data.get("several", {}).get(chain[0].partition(":")[2])) is not None:
                if chain[0] not in seen:
                    seen[chain[0]] = group
                    todo += [(group[0], ch) for ch in group[1]]
                continue
            for name in re.findall(r"[A-Za-z_$][\w$]*", chain[0]) if chain[0][0] == ":" else chain[:1]:
                s = scope
                while s:
                    known = f.locals.get(s, {}).get(name)
                    if known is not None and f"{s}|{name}" not in seen:
                        seen[f"{s}|{name}"] = known
                        todo += [(s, ch) for ch in known]
                    if s in parents:
                        seen[s] = parents[s]
                    s = parents[s] if s in parents else s.rpartition(".")[0]
        syms = {
            q: [self.nodes[f"{self.path}::{q}"].kind.value, (s["signature"] or {}).get("returns"),
                [(p["name"], p["kind"]) for p in (s["signature"] or {}).get("params", [])], sorted(s["fields"].items()),
                s["value"] if s["attrs"].get("form") == "alias" else None, [s["attrs"].get(a) for a in OBSERVED_ATTRS]]
            for q, s in self.syms.items()
        }  # fmt: skip
        strip = lambda items: [{k: v for k, v in i.items() if k != "ln"} for i in items]  # noqa: E731
        return digest(json.dumps([f.language, bool(f.error), self.dynamic, sorted(self.late), f.data.get("replaced"), f.data.get("wrapped"), f.data.get("metaclass"), sorted(f.data.get("other_names", [])), f.data.get("made"), f.data.get("given"), syms, strip(f.imports), strip(f.exports),
                                  self.inherits, seen, f.locals.get("="), f.attr_types, f.returns], sort_keys=True))  # fmt: skip


class LinkState:
    """Results kept between snapshots, all keyed by content. Bounded, in memory only."""

    def __init__(self, limit: int = 30_000):
        self.limit = limit
        self.files: OrderedDict[tuple, FileIndex] = OrderedDict()
        self.cells: OrderedDict[tuple, list[tuple[dict, Any]]] = OrderedDict()  # key -> [(answers, value)], newest first

    def trim(self) -> None:
        for d in (self.files, self.cells):
            while len(d) > self.limit:
                d.popitem(last=False)


class Linker:
    def __init__(self, files: dict[str, Facts], blobs: dict[str, str], extra: dict[str, dict], keys: dict[str, str] | None = None,
                 state: LinkState | None = None, runtime=None):  # fmt: skip
        """files: analysed files. blobs: every file in the tree. extra: per-path file attributes.
        keys: content key of each file's facts, needed to reuse anything from ``state``."""
        self.blobs = blobs
        self.runtime = runtime  # RuntimeLinks: types seen in test runs
        self.why = ""  # what the edges being made rest on
        self.state = state if state is not None and keys is not None else LinkState(len(blobs) * 4 + 10)
        self.keys = keys if keys is not None else {p: str(i) for i, p in enumerate(blobs)}
        self.nodes: dict[str, Node] = {}
        self.out: dict[tuple[str, str, EdgeKind], list] = {}  # edges of the cell being computed
        self.index: dict[str, FileIndex] = {}
        for path, sha in blobs.items():
            key = (path, self.keys.get(path, sha))
            fi = self.state.files.get(key)
            if fi is None:
                fi = self.state.files[key] = FileIndex(path, files.get(path), sha, extra.get(path, {}))
            else:
                self.state.files.move_to_end(key)
            self.index[path] = fi
        self.files = {p: fi.facts for p, fi in self.index.items() if fi.facts is not None}
        self.base_table: dict[str, list[str]] | None = None  # None until every class was looked at
        self._orders: dict[str, tuple[str, ...]] = {}
        self.premature = False
        self.round = 0  # 0 while nothing is known about arguments; see flow()
        self.passed: list[dict[tuple[str, str], tuple]] = [{}]  # by round: (function, parameter) -> values
        self.subclasses: dict[str, set[str]] = defaultdict(set)
        self.by_name: dict[tuple[str, str], list[str]] = defaultdict(list)
        # evaluation: shared and per-cell results with the questions behind them, and what is in progress
        self.memo: dict[tuple, tuple[Any, set]] = {}
        self.local: dict[tuple, tuple[Any, set]] = {}
        self.busy: set = set()
        self.asked: set = set()
        self.was_cut = False
        self.budget = MAX_CUT
        self.alone: int | None = None  # steps left, while a file is evaluated without the shared results
        self.detours = 0
        self.limited: set[str] = set()  # files where a limit was reached
        self.answers: dict[tuple, Any] = {}
        self.relinked = 0
        self.dirs: set[str] = {""}
        for p in blobs:
            d = posixpath.dirname(p)
            while d not in self.dirs:
                self.dirs.add(d)
                d = posixpath.dirname(d)
        self.src_roots = sorted(d for d in self.dirs if d.rsplit("/", 1)[-1] in ("src", "lib", "python"))
        self.js_packages: dict[str, tuple[str, dict]] = {}
        self.tsconfigs: dict[str, dict] = {}

    def run(self) -> tuple[dict[str, Node], list[Edge]]:
        limit = sys.getrecursionlimit()
        sys.setrecursionlimit(max(limit, MAX_NESTING * 15))
        try:
            return self.link()
        finally:
            sys.setrecursionlimit(limit)

    def link(self) -> tuple[dict[str, Node], list[Edge]]:
        edges: list[Edge] = []
        for d in sorted(self.dirs):
            nid = d or "."
            self.nodes[nid] = Node(id=nid, kind=NodeKind.DIRECTORY, name=d.rsplit("/", 1)[-1] or ".", path=d)
            if d:
                edges.append(Edge(src=posixpath.dirname(d) or ".", dst=d, kind=EdgeKind.CONTAINS, evidence=d))
        for fi in self.index.values():
            self.nodes.update(fi.nodes)
            edges += fi.contains
        self.build_tables()
        edges += self.config_nodes()
        table: dict[str, list[str]] = {}
        for path, fi in self.index.items():
            if fi.inherits:
                for cid, bases in self.cell("bases", path, self.file_bases).items():
                    table[cid] = bases
                    for b in bases:
                        if "::" in b:
                            self.subclasses[b].add(cid)
        if self.premature:  # results found without the full table must not be reused with it
            self.memo.clear()
        self.base_table = table
        for _ in range(ROUNDS):
            self.next_round()
        for path in self.files:
            found, missing, extra_nodes, bindings, unresolved = self.cell("link", path, self.link_file)
            edges += found
            for n in extra_nodes:
                if n.id not in self.nodes:
                    self.nodes[n.id] = n.model_copy()
            if missing or bindings:
                file = self.nodes[path]
                more = {**({"unresolved_imports": missing} if missing else {}), **({"bindings": bindings} if bindings else {})}
                self.nodes[path] = file.model_copy(update={"attrs": {**file.attrs, **more}})
            for sid, calls in unresolved.items():
                n = self.nodes[sid]
                more = {"unresolved_calls": calls[:MAX_UNRESOLVED]}
                if len(calls) > MAX_UNRESOLVED:
                    more["unresolved_calls_omitted"] = len(calls) - MAX_UNRESOLVED
                self.nodes[sid] = n.model_copy(update={"attrs": {**n.attrs, **more}})
        edges += self.link_endpoints()
        self.state.trim()
        # Path order, then discovery order within a file: deterministic without sorting every edge.
        return self.nodes, edges

    # ------------------------------------------------------------------ cells and questions

    def cell(self, kind: str, path: str, compute: Callable[[str], Any]) -> Any:
        key = (kind, path, self.keys.get(path, self.blobs[path]))
        known = self.state.cells.setdefault(key, [])
        self.state.cells.move_to_end(key)
        for i, (answers, value) in enumerate(known):
            if self.holds(answers):
                if LIMIT in answers:
                    self.limited.add(path)
                if i:
                    known.insert(0, known.pop(i))
                return value
        self.relinked += 1
        shared = self.memo
        try:
            self.local, self.asked, self.was_cut, self.out = {}, set(), False, {}
            self.budget = MAX_CUT
            value = compute(path)
        except TooMuch:
            # What another file has evaluated before must not decide where this one stops. So start over on its own.
            self.asked.add(LIMIT)
            self.memo, self.local, self.busy, self.was_cut, self.out = {}, {}, set(), False, {}
            self.alone = MAX_CUT
            value = compute(path)
        finally:
            self.memo, self.alone = shared, None
        if LIMIT in self.asked:
            self.limited.add(path)
        known.insert(0, ({q: self.answer(q) for q in self.asked}, value))
        del known[4:]  # a few variants, because branches alternate
        return value

    def holds(self, answers: dict) -> bool:
        known = self.answers
        for q, a in answers.items():
            if (known[q] if q in known else self.answer(q)) != a:
                return False
        return True

    def answer(self, q: tuple) -> Any:
        if q in self.answers:
            return self.answers[q]
        kind = q[0]
        if kind == "file":
            fi = self.index.get(q[1])
            a = fi.interface if fi is not None else None
        elif kind == "mod":
            a = (self.js_module if q[4] == "js" else self.py_module)(q[1], q[2], q[3])
        elif kind == "at":
            a = self.py_at(q[1], [q[2]])
        elif kind == "offers":
            fi = self.index.get(q[1])
            if fi is None or fi.facts is None:
                a = False
            elif fi.exports:
                a = q[2] in fi.exports
            else:
                a = not q[2].startswith("_") and (q[2] in fi.syms or ("", q[2]) in fi.imports or bool(fi.stars))
        elif kind == "node":
            a = q[1] in self.nodes
        elif kind == "table":  # (are its columns known, the columns), or None
            n = self.nodes.get("table:" + q[1])
            a = None if n is None else (n.attrs.get("source") != "orm" and not n.attrs.get("ambiguous_schema"), tuple(sorted(n.fields)))
        elif kind == "named":
            a = self.by_name.get((q[1], q[2]), [])
            a = tuple((i, self.nodes[i].kind, bool(self.nodes[i].attrs.get("property"))) for i in a) if len(a) <= 12 else len(a)
        elif kind == "args":  # what the callers pass, as known in that round
            a = self.passed[q[1]].get((q[2], q[3]), ())
        elif kind == "seen":
            a = self.seen(q[1], q[2])
        elif kind in ("guess", "observed", "limit"):
            a = True
        elif kind == "holders":  # subclasses that assign this attribute
            a = tuple(c for c in sorted(self.descendants(q[1])) if q[2] in self.files[c.split("::")[0]].attr_types.get(c.split("::", 1)[1], {})) if self.known_class(q[1]) else ()
        elif kind == "below":
            a = self.below(q[1], q[2]) if self.known_class(q[1]) else ()
        elif kind == "after":
            a = self.after(q[1], q[2]) if self.known_class(q[1]) else ()
        elif kind == "order":
            a = self.linear(q[1]) if self.known_class(q[1]) else None
        elif kind == "extended":
            a = bool(self.subclasses.get(q[1]))
        elif kind == "written":
            a = any(q[1] in fi.written for fi in self.index.values() if fi.facts is not None)
        elif kind == "patched":
            a = any(q[1] in fi.patched for fi in self.index.values() if fi.facts is not None)
        elif kind == "setup":
            a = self.setup(q[1], q[2])
        elif kind == "fixtures":
            a = self.fixtures(q[1], q[2])
        elif kind == "django":
            a = tuple(p for p, fi in self.index.items() if p.endswith("settings.py") and q[1] in fi.syms)
        else:
            raise KeyError(kind)
        self.answers[q] = a
        return a

    def seen(self, owner: str, name: str) -> tuple[tuple, bool]:
        """Values that a run saw a function return (name "") or an attribute hold, and whether the code changed since."""
        if self.runtime is None or not self.runtime.types:
            return (), False

        def state(fid: str) -> str | None:
            fi = self.index.get(fid.split("::")[0])
            s = fi.syms.get(fid.partition("::")[2]) if fi is not None else None
            return digest(s["sig_hash"], s["body_hash"]) if s is not None else None

        fresh: list = []
        old: list = []
        for x in [owner, *(sorted(self.descendants(owner)) if name else [])]:
            vals, before = self.runtime.held((x, name), state)
            self.merge(old if before else fresh, [v for v in vals if self.known_class(v[1]) and self.is_class(*v[1].split("::", 1))])
        return tuple((fresh or old)[:MAX_PASSED]), not fresh and bool(old)

    def observed(self, owner: str, name: str, static: Result) -> Result:
        """Fill in what a run saw, where the code alone says nothing.

        This can still make a value less certain than the code alone does. So the engine links without observed
        types first, and takes from the second pass only edges that the first one does not have."""
        if self.base_table is None or static[0] and not self.hollow(static[0]):
            return static
        vals, before = self.ask("seen", owner, name)
        if not vals:
            return static
        self.asked.add(SEEN_BEFORE if before else SEEN)
        return [*static[0], *vals], False

    def known_class(self, cid: str) -> bool:
        path, _, qual = cid.partition("::")
        return path in self.index and qual in self.index[path].syms

    def ask(self, *q) -> Any:
        self.asked.add(q)
        return self.answer(q)

    def file(self, path: str) -> FileIndex | None:
        """Look into an analysed file. Every read of another file's facts goes through here."""
        self.asked.add(("file", path))
        fi = self.index.get(path)
        return fi if fi is not None and fi.facts is not None else None

    def merge(self, out: list, vals: list) -> None:
        if merge(out, vals):
            self.asked.add(LIMIT)
            if out[0] == MANY:
                self.asked.add(GUESS)  # what else is behind it no longer matters: it is not known

    def cached(self, key: tuple, compute: Callable[[], Any], cut: Any = NOTHING) -> Any:
        hit = self.memo.get(key)
        if hit is None:
            hit = self.local.get(key)
            if hit is not None:
                self.was_cut = True
        if hit is not None:
            self.asked |= hit[1]
            return hit[0]
        if key in self.busy:
            self.was_cut = True
            return cut
        if self.alone is not None:
            self.alone -= 1
            if self.alone < 0:
                self.was_cut = True
                return cut
        if len(self.busy) > MAX_NESTING:
            if self.detours >= MAX_DETOURS:
                self.asked.add(LIMIT)
                self.was_cut = True
                return cut
            raise TooDeep(key, compute, cut)
        outermost = not self.busy
        while True:
            asked, was_cut = self.asked, self.was_cut
            self.asked, self.was_cut = set(), False
            self.busy.add(key)
            try:
                res = compute()
                mine, my_cut = self.asked, self.was_cut
                break
            except TooDeep as e:
                if not outermost:
                    raise
                deep = e
            except TooMuch:  # whether it comes to this depends on all that was asked on the way
                asked |= self.asked
                raise
            finally:
                self.busy.discard(key)
                self.asked, self.was_cut = asked, was_cut
            self.detours += 1  # with nothing else in progress; its result is there when this one is tried again
            try:
                self.cached(*deep.args)
            finally:
                self.detours -= 1
                self.asked, self.was_cut = asked, was_cut
        if my_cut:
            self.budget -= 1
            if self.budget < 0 and self.alone is None:
                asked |= mine
                raise TooMuch
        (self.local if my_cut else self.memo)[key] = (res, mine)
        asked |= mine
        self.was_cut = was_cut or my_cut
        return res

    # ------------------------------------------------------------------ arguments

    def next_round(self) -> None:
        """Collect what every call passes to the functions of this repository.

        An untyped parameter then stands for the values it was seen to receive. These are never certain:
        there can be callers that were not found. A value passed on to a further function needs one round
        more. Each round reads only the table of the round before, so the order of the files is irrelevant."""
        table: dict[tuple[str, str], dict] = {}
        kind = f"flow{self.round}"
        for path in sorted(self.files):
            if self.index[path].family == "python":
                for key, vals in self.cell(kind, path, self.flow).items():
                    pool(table.setdefault(key, {}), vals)
        self.round += 1
        self.passed.append({k: self.telling(list(v.values())) for k, v in table.items()})
        self.memo = {k: v for k, v in self.memo.items() if GUESS not in v[1]}

    @staticmethod
    def telling(vals: list) -> tuple:
        """If a function receives too many different things, what the program itself passes counts before what tests do."""
        if len(vals) > MAX_PASSED:
            place = lambda v: v[2] if v[0] == "group" else v[3] if v[0] == "cont" else v[1].split("::")[0]  # noqa: E731
            vals = [v for v in vals if not is_test_path(p := place(v)) and not TEST_DIR.search(p)]
        return tuple(sorted(vals, key=repr)) if len(vals) <= MAX_PASSED else ()

    def flow(self, path: str) -> dict[tuple[str, str], list]:
        out: dict[tuple[str, str], dict] = {}
        for _, kind, chain, _, extra, look in self.index[path].facts.refs:
            if kind != "call" or len(extra) < 6:
                continue
            pos, named = extra[5]
            values: dict[int | str, list] = {}
            for i, ch in [*enumerate(pos), *named.items()]:
                if ch is not None:
                    vals = [x for v in self.eval(path, look, tuple(ch))[0] for x in self.expand(v)[0]]
                    if vals := [v for v in vals if v[0] in ("inst", "cls", "func", "cont", "group")]:
                        values[i] = vals
            if not values:
                continue
            for fid, skip in self.callees(path, look, tuple(chain)):
                if skip < 0:  # a class whose __init__ is generated from its fields
                    fields = self.init_fields(fid)
                    for i, vals in values.items():
                        name = fields.get(i) if isinstance(i, str) else list(fields.values())[i] if i < len(fields) else None
                        if name is not None:
                            pool(out.setdefault((fid, name), {}), [v[:2] if v[0] == "func" else v for v in vals])
                    continue
                params = (self.index[fid.split("::")[0]].syms[fid.split("::", 1)[1]].get("signature") or {}).get("params", [])[skip:]
                names = [p["name"] for p in params if p["kind"] in ("positional", "positional_only")]
                for i, vals in values.items():
                    name = i if isinstance(i, str) else names[i] if i < len(names) else None
                    if name is not None and any(p["name"] == name for p in params):
                        pool(out.setdefault((fid, name), {}), [v[:2] if v[0] == "func" else v for v in vals])
        return {k: list(v.values()) for k, v in out.items()}

    def init_fields(self, cid: str) -> dict[str, str]:
        """Parameter name -> field, for dataclasses and attrs classes, base classes first. attrs drops leading underscores."""
        out: dict[str, str] = {}
        for c in reversed(self.order(cid)):
            if "::" in c:
                self.file(c.split("::")[0])
                n = self.nodes[c]
                strip = not any("dataclass" in d for d in n.attrs.get("decorators", []))
                for f in n.fields if n.attrs.get("dataclass") else ():
                    if f not in n.attrs.get("instance_attrs", []) and "init=False" not in n.attrs.get("defaults", {}).get(f, "").replace(" ", ""):
                        out[f.lstrip("_") if strip else f] = f
        return out

    def callees(self, path: str, look: str, chain: tuple) -> list[tuple[str, int]]:
        """Functions that a call may run, each with the number of leading parameters already filled in."""
        out: dict[str, int] = {}
        for v in self.eval(path, look, chain)[0]:
            for x in self.expand(v)[0] if v[0] in ("var", "field", "prop") else [v]:
                if x[0] == "cls":
                    x = next((m for c in ("__init__", "__new__") for m in self.class_member(x[1], c, "inst", len(x) == 2)[0]), x)
                    if x[0] == "cls" and self.nodes[x[1]].attrs.get("dataclass"):
                        out[x[1]] = -1
                elif x[0] == "inst":
                    x = next(iter(self.class_member(x[1], "__call__", "inst", len(x) == 2)[0]), x)
                if x[0] != "func":
                    continue
                self.file(x[1].split("::")[0])
                n = self.nodes[x[1]]
                skip = 1
                if n.kind != NodeKind.METHOD or n.attrs.get("staticmethod"):
                    skip = 0
                elif not n.attrs.get("classmethod") and v[0] == "func" and len(chain) > 1:  # Class.method(obj, ...)
                    owner = self.eval(path, look, chain[:-1])[0]
                    skip = int(not (owner and all(o[0] == "cls" for o in owner)))
                out.setdefault(x[1], skip)
        return list(out.items())[:MAX_PASSED]

    def guessed(self, path: str, scope: str, chain: tuple) -> bool:
        """Does the value of this expression rest on the callers that were found?"""
        key = ("eval", path, scope, chain)
        hit = self.memo.get(key) or self.local.get(key)
        return hit is not None and GUESS in hit[1]

    def rests(self, path: str, scope: str, chain: tuple) -> str:
        """Is the value of this expression, or of its owner, known from a run only?"""
        if self.runtime is None:
            return ""
        asked: set = set()
        for i in range(1, len(chain) + 1):
            hit = self.memo.get(key := ("eval", path, scope, chain[:i])) or self.local.get(key)
            asked |= hit[1] & {SEEN, SEEN_BEFORE} if hit is not None else set()
        return "type observed before a change" if SEEN_BEFORE in asked else "type observed in a run" if SEEN in asked else ""

    def leans(self, v: Value) -> bool:
        """The same question about what a variable or attribute holds."""
        before, self.asked = self.asked, set()
        self.expand(v)
        hit = GUESS in self.asked
        self.asked |= before
        return hit

    # ------------------------------------------------------------------ graph building

    def edge(self, src: str, dst: str, kind: EdgeKind, prov: Provenance, conf: float, path: str, line: int, attrs: dict | None = None) -> None:
        if src == dst:
            return
        key = (src, dst, kind)
        old = self.out.get(key)
        call = attrs.pop("call", None) if attrs else None
        if old is None and self.why and prov == Provenance.HEURISTIC:
            why = (attrs or {}).get("why", "")
            attrs = {**(attrs or {}), "why": f"{why}; {self.why}" if why == "possible override" else why or self.why}
        if old is None:
            old = self.out[key] = [prov, conf, f"{path}:{line}", {"lines": [line], **(attrs or {})}]
            if call:
                old[3]["calls"] = [call]
            return
        if conf > old[1]:
            old[0], old[1], old[2] = prov, conf, f"{path}:{line}"
        a = old[3]
        if line not in a["lines"] and len(a["lines"]) < 50:
            a["lines"].append(line)
        if call and len(a.setdefault("calls", [])) < 50 and call not in a["calls"]:
            a["calls"].append(call)
        for k, v in (attrs or {}).items():
            if k in ("members", "names"):
                a[k] = sorted({*a.get(k, []), *v})
            elif k == "columns":
                a[k] = (a.get(k, []) + [c for c in v if c not in a.get(k, [])])[:200]
            elif k == "required":
                a[k] = a.get(k, False) or v
            else:
                a.setdefault(k, v)

    def finish(self) -> list[Edge]:
        out, self.out = self.out, {}
        return [Edge(src=s, dst=d, kind=k, provenance=v[0], confidence=v[1], evidence=v[2], attrs=v[3]) for (s, d, k), v in out.items()]

    def link_file(self, path: str) -> tuple[list[Edge], list, list[Node], dict[str, list[str]], dict[str, list[dict]]]:
        f = self.index[path].facts
        self.missing: list = []
        self.unresolved: dict[str, list[dict]] = {}  # symbol -> calls whose target is not known
        self.found: dict[str, Node] = {}  # packages and settings this file refers to
        self.link_declared(path, f)
        self.link_imports(path, f)
        self.link_refs(path, f)
        self.link_tests(path)
        return self.finish(), self.missing, list(self.found.values()), self.bindings(path, f), self.unresolved

    def bindings(self, path: str, f: Facts) -> dict[str, list[str]]:
        """What each import makes a name mean ("scope|name") and what each export provides ("export|name").

        diff.py compares these: an import that names another module changes every user of the name,
        and none of their text."""
        out: dict[str, list[str]] = {}

        def put(key: str, vals: list, otherwise: str) -> None:
            seen = [str(v[1]) for v in vals if v[0] in ("mod", "ext", "cls", "func", "var")] or ["?" + otherwise]
            out[key] = [*out.get(key, []), *(x for x in seen if x not in out.get(key, []))]

        for i in f.imports:
            raw = "." * i["l"] + i["m"] + (f":{i['n']}" if i["n"] else "")
            if i["n"] == "*":
                put(f"{i['s']}|*", self.module(path, i["m"], i["l"])[0], raw)
            elif i["a"]:
                put(f"{i['s']}|{i['a']}", self.import_value(path, i)[0], raw)
            else:
                put(f"{i['s']}|", [], raw)
        if self.index[path].family == "js":
            for e in f.exports:
                vals = self.module(path, e["m"], 0)[0] if e["m"] and e["n"] == "*" else self.exported(path, e["n"])[0]
                put(f"export|{e['n']}", vals, f"{e['m'] or ''}:{e['o']}")
        return out

    def build_tables(self) -> None:
        for path, fi in self.index.items():
            f = fi.facts
            if f is None:
                continue
            for name, nid in fi.names:
                self.by_name[(fi.family, name)].append(nid)
            if "package" in f.data and f.data["package"].get("name"):
                self.js_packages[f.data["package"]["name"]] = (posixpath.dirname(path), f.data["package"])
            if "tsconfig" in f.data and posixpath.basename(path) in ("tsconfig.json", "jsconfig.json", "tsconfig.base.json"):
                self.tsconfigs.setdefault(posixpath.dirname(path), f.data["tsconfig"])

    def file_bases(self, path: str) -> dict[str, list[str]]:
        return {cid: self.class_bases(cid)[0] for cid in sorted(self.index[path].inherits)}

    def fixtures(self, path: str, qual: str) -> dict[str, str]:
        """pytest injects fixtures by parameter name: nearest class, module, then conftest upwards."""
        places = [path]
        d = posixpath.dirname(path)
        while True:
            c = posixpath.join(d, "conftest.py")
            if c in self.index and c != path:
                places.append(c)
            if not d:
                break
            d = posixpath.dirname(d)
        found = {}
        # A recorded question may be about a file or symbol that this snapshot no longer has.
        sym = self.index[path].syms.get(qual) if path in self.index else None
        for p in ((sym or {}).get("signature") or {}).get("params", []):
            name = p["name"]
            for sp, fq in [(path, f"{qual.rpartition('.')[0]}.{name}")] + [(x, name) for x in places]:
                t = self.index[sp].syms.get(fq)
                if t is not None and t["attrs"].get("fixture") and (sp, fq) != (path, qual):
                    found[name] = f"{sp}::{fq}"
                    break
        return found

    def setup(self, path: str, qual: str) -> tuple[tuple[str, str], ...]:
        """What the test framework runs around a test without being told in the test: (id, how)."""
        fi = self.index.get(path)
        sym = fi.syms.get(qual) if fi is not None else None
        if fi is None or sym is None or fi.family != "python":
            return ()
        out: dict[str, str] = {}
        cid = f"{path}::{qual.rpartition('.')[0]}" if "." in qual else ""
        order = [c for c in self.linear(cid) if "::" in c] if cid and self.known_class(cid) else []
        for name in CLASS_SETUP if order else ():
            if sid := self.pick(tuple(order), name)[0]:
                out[sid] = "setup"
        for c in sorted(self.descendants(cid)) if order else ():  # a subclass runs the inherited test with its own setup
            for name in CLASS_SETUP:
                if sid := self.pick(tuple(x for x in self.linear(c) if "::" in x), name)[0]:
                    out.setdefault(sid, "setup of a subclass")
        for name in MODULE_SETUP:
            if name in fi.syms:
                out[f"{path}::{name}"] = "setup"
        places = [path]
        d = posixpath.dirname(path)
        while True:
            c = posixpath.join(d, "conftest.py")
            if c in self.index and c != path:
                places.append(c)
            if not d:
                break
            d = posixpath.dirname(d)
        for p in places:
            for q, s in self.index[p].syms.items():
                if s["attrs"].get("autouse") and (p, q) != (path, qual) and ("." not in q or f"{p}::{q.rpartition('.')[0]}" in order):
                    out.setdefault(f"{p}::{q}", "autouse")
        names = [n for s in (sym, fi.syms.get("pytestmark"), *(self.nodes[c] for c in order)) if s is not None
                 for n in (s["attrs"] if isinstance(s, dict) else s.attrs).get("usefixtures", [])]  # fmt: skip
        for n in names:
            for p in places:
                s = self.index[p].syms.get(n)
                if s is not None and s["attrs"].get("fixture"):
                    out.setdefault(f"{p}::{n}", "fixture")
                    break
        return tuple(out.items())

    # ------------------------------------------------------------------ modules

    def module(self, path: str, module: str, level: int) -> Result:
        return self.ask("mod", posixpath.dirname(path), module, level, self.index[path].family)

    def py_at(self, root: str, parts: list[str]) -> str | None:
        base = posixpath.join(root, *parts) if parts else root
        for c in (f"{base}/__init__.py" if base else "__init__.py", f"{base}.py", f"{base}.pyi", f"{base}/__init__.pyi"):
            if c in self.files:
                return c
        return f"dir:{base}" if base in self.dirs and base else None

    def py_module(self, here: str, module: str, level: int) -> Result:
        parts = module.split(".") if module else []
        if level:
            d = here
            for _ in range(level - 1):
                if not d:
                    return NOTHING
                d = posixpath.dirname(d)
            hit = self.py_at(d, parts) or (f"dir:{d}" if not parts else None)
            return ([("mod", hit)], True) if hit else NOTHING
        # Directories that can be on sys.path for this file: its ancestors that are not packages, and
        # source roots. Nested src roots elsewhere in a monorepo count, but a second match is ambiguous.
        roots, d = [], here
        while True:
            if f"{d}/__init__.py" not in self.blobs and not (d == "" and "__init__.py" in self.blobs and here != ""):
                roots.append(d)
            if not d:
                break
            d = posixpath.dirname(d)
        near = [h for r in dict.fromkeys([*roots, *self.src_roots]) if (h := self.py_at(r, parts))]
        hits = [h for h in dict.fromkeys(near) if not h.startswith("dir:")]
        if parts[0] in STDLIB and hits:
            hits = [h for h in hits if posixpath.dirname(h).startswith(here)]  # only a sibling can shadow the stdlib
        if hits:
            return [("mod", h) for h in hits], len(hits) == 1
        if parts[0] in STDLIB:
            return [("ext", module)], True
        dirs = [h for h in dict.fromkeys(near) if len(h) > 4 and self.has_python(h[4:])]
        if dirs:
            return [("mod", dirs[0])], len(dirs) == 1
        # the first part is ours but the rest is gone: report it as missing, not as external
        for r in dict.fromkeys([*roots, *self.src_roots]):
            top = self.py_at(r, parts[:1])
            if len(parts) > 1 and top and not top.startswith("dir:"):
                return NOTHING
        return [("ext", module)], True

    def has_python(self, d: str) -> bool:
        if not hasattr(self, "_pydirs"):
            self._pydirs = set()
            for p, f in self.files.items():
                if f.language == "python":
                    q = posixpath.dirname(p)
                    while q and q not in self._pydirs:
                        self._pydirs.add(q)
                        q = posixpath.dirname(q)
        return d in self._pydirs

    def js_at(self, base: str) -> str | None:
        if base.startswith("../") or base == "..":
            return None
        if base in self.files:
            return base
        stem = re.sub(r"\.(js|jsx|mjs|cjs)$", "", base)  # TypeScript sources import the emitted name
        for b in dict.fromkeys((base, stem)):
            for e in JS_EXT:
                if b + e in self.files:
                    return b + e
        for e in JS_EXT:
            if f"{base}/index{e}" in self.files:
                return f"{base}/index{e}"
        return base if base in self.blobs else None

    def js_module(self, here: str, module: str, level: int) -> Result:
        module = module.split("?")[0]
        if module.startswith("."):
            hit = self.js_at(posixpath.normpath(posixpath.join(here, module)).removeprefix("./"))
            return ([("mod", hit)], True) if hit else NOTHING
        d = here
        while True:
            cfg = self.tsconfigs.get(d)
            if cfg:
                base = posixpath.normpath(posixpath.join(d, cfg.get("baseUrl") or "."))
                base = "" if base == "." else base
                for pat, targets in sorted(cfg["paths"].items(), key=lambda kv: -len(kv[0])):
                    pre, star, post = pat.partition("*")
                    if module == pat or star and module.startswith(pre) and module.endswith(post):
                        mid = module[len(pre) : len(module) - len(post)] if star else ""
                        for t in targets if isinstance(targets, list) else []:
                            if hit := self.js_at(posixpath.normpath(posixpath.join(base, str(t).replace("*", mid))).removeprefix("./")):
                                return [("mod", hit)], True
                if cfg.get("baseUrl") and (hit := self.js_at(posixpath.normpath(posixpath.join(base, module)).removeprefix("./"))):
                    return [("mod", hit)], True
            if not d:
                break
            d = posixpath.dirname(d)
        name = "/".join(module.split("/")[: 2 if module.startswith("@") else 1])
        if name in self.js_packages:  # workspace package: prefer sources over build output
            root, meta = self.js_packages[name]
            rest = module[len(name) :].strip("/")
            tries = [f"{rest}", f"src/{rest}"] if rest else [meta.get("source"), meta.get("types"), meta.get("module"), meta.get("main"), "src/index", "index", "src/main"]
            for t in tries:
                if t and (hit := self.js_at(posixpath.normpath(posixpath.join(root, t)).removeprefix("./"))):
                    return [("mod", hit)], True
        return [("ext", module)], True

    # ------------------------------------------------------------------ names

    def sym_value(self, sid: str) -> Value:
        kind = self.nodes[sid].kind
        if kind in (NodeKind.CLASS, NodeKind.TYPE, NodeKind.DB_MODEL):
            return ("cls", sid)
        return ("var", sid) if kind == NodeKind.VARIABLE else ("func", sid)

    def defined(self, sid: str) -> list[Value]:
        """What a definition gives. A name defined as a class in one branch and a function in another can be either."""
        v, n = self.sym_value(sid), self.nodes[sid]
        others = {a["kind"] for a in n.attrs.get("alternatives", ())}
        return [v, ("func", sid)] if v[0] == "cls" and "function" in others else [v]

    def import_value(self, path: str, imp: dict) -> Result:
        mods, cert = self.module(path, imp["m"], imp["l"])
        name = imp["n"]
        if name is None:
            return mods, cert
        out: list = []
        for m in mods:
            if m[0] == "ext":
                out.append(("ext", f"{m[1]}.{name}" if name not in ("=", "default") else m[1]))
                continue
            if name == "=":
                vals, c = self.exported(m[1], "=")
                vals = vals or [m]
            else:
                vals, c = self.mod_member(m[1], name)
                if not vals and name == "default":
                    vals, c = self.exported(m[1], "=")
                    fi = self.file(m[1])
                    vals = vals or ([m] if fi is not None and fi.facts.language == "javascript" else [])
            cert = cert and (c or vals == [m])
            out += vals
        return out, cert and one(out)

    def exported(self, mod: str, name: str) -> Result:
        """What a JavaScript module provides under an export name."""
        return self.cached(("export", mod, name), lambda: self._exported(mod, name))

    def _exported(self, mod: str, name: str) -> Result:
        fi = self.file(mod)
        if fi is None:
            return NOTHING
        out: list = []
        cert = True
        for e in fi.exports.get(name, []):
            if e["m"] is None:
                vals, c = self.module_name(mod, e["o"])
            else:
                mods, c = self.module(mod, e["m"], 0)
                if e["o"] == "*":
                    vals = mods
                else:
                    vals = []
                    for m in mods:
                        v, c2 = ([("ext", f"{m[1]}.{e['o']}")], True) if m[0] == "ext" else self.mod_member(m[1], e["o"])
                        vals, c = vals + v, c and c2
            self.merge(out, vals)
            cert = cert and c
        if not out and name not in ("=", "default"):
            for e in fi.exports.get("*", []):
                mods, c = self.module(mod, e["m"] or "", 0)
                for m in mods:
                    v, c2 = NOTHING if m[0] == "ext" else self.exported(m[1], name)
                    self.merge(out, v)
                    cert = cert and c and (c2 or not v)
        return out, cert and one(out)

    def mod_member(self, mod: str, name: str) -> Result:
        if mod.startswith("dir:"):
            hit = self.ask("at", mod[4:], name)
            return ([("mod", hit)], True) if hit else NOTHING
        fi = self.file(mod)
        if fi is None:
            return NOTHING
        if fi.family == "js":
            return self.exported(mod, name)
        vals, cert = self.module_name(mod, name)
        if not vals and mod.endswith(("/__init__.py", "/__init__.pyi")):
            hit = self.ask("at", posixpath.dirname(mod), name)
            if hit:
                return [("mod", hit)], True
        if vals and cert and self.ask("patched", name):  # "module.name = other" somewhere in the program
            cert = False
        return vals, cert

    def module_name(self, path: str, name: str) -> Result:
        """A name in a file's top-level scope."""
        return self.cached(("name", path, name), lambda: self._module_name(path, name))

    def _module_name(self, path: str, name: str) -> Result:
        fi = self.file(path)
        if fi is None:
            return NOTHING
        out: list = []
        cert = True
        s = fi.syms.get(name)
        if s is not None and s["kind"] != "test":
            out += self.defined(f"{path}::{name}")
            cert = one(out) and not s["attrs"].get("alternatives")
            for ch in fi.facts.data.get("replaced", {}).get(name, []):  # def f(): ... then f = g
                self.merge(out, self.alternatives(path, "", [ch])[0])
                cert = False
        for imp in fi.imports.get(("", name), []):
            vals, c = self.import_value(path, imp)
            # "from .x import f" inside x's own package may name itself; an external twin is a fallback import
            self.merge(out, vals)
            cert = cert and c
        if any(v[0] != "ext" for v in out) and any(v[0] == "ext" for v in out):
            out, cert = [v for v in out if v[0] != "ext"], False
        if not out or name in fi.late:
            shadowed = bool(out)
            for imp in reversed(fi.stars):  # the last star import wins
                mods, c = self.module(path, imp["m"], imp["l"])
                for m in mods:
                    # Asking only "do you offer this name" keeps a caller independent of the other
                    # names in each star-imported module.
                    if m[0] == "mod" and self.ask("offers", m[1], name):
                        v, c2 = self.module_name(m[1], name)
                        if v:
                            self.merge(out, v)
                            cert = cert and c and c2 and not shadowed
                if out and not shadowed:
                    break
        if not out and name in fi.prefixes:
            out = [("ns", path, name)]
        return out, cert and one(out)

    def is_class(self, path: str, qual: str) -> bool:
        s = self.index[path].syms.get(qual)
        return s is not None and s["kind"] in ("class", "type", "db_model")

    def lookup(self, path: str, scope: str, name: str) -> tuple[list, bool, bool]:
        """Lexical lookup. The third item is True when the name is bound locally to something unknown."""
        fi = self.index[path]
        f, table = fi.facts, fi.syms
        parents = f.data.get("parents", {})
        s, first = scope, True
        while s:
            if self.is_class(path, s):
                if first and f"{s}.{name}" in table:
                    return self.defined(f"{path}::{s}.{name}"), not table[f"{s}.{name}"]["attrs"].get("alternatives"), False
            else:
                q = f"{s}.{name}"
                if q in table and table[q]["kind"] != "test":
                    vals = self.defined(f"{path}::{q}")
                    other = [ch for ch in f.locals.get(s, {}).get(name, []) if ch != [name]]  # def in one branch, "name = x" in another
                    if other:
                        vals = list(vals)
                        self.merge(vals, self.alternatives(path, s, other)[0])
                    return vals, not other and not table[q]["attrs"].get("alternatives"), False
                fx = self.ask("fixtures", path, s).get(name) if s in fi.injected else None
                if fx:
                    vals, c = self.op(("func", fx), "()")
                    vals, c = self.steps(vals, c, ("<enter>",))
                    return vals, c, not vals
                imps = fi.imports.get((s, name))
                if imps:
                    vals, c = self.import_value(path, imps[-1])
                    return vals, c, not vals
                loc = f.locals.get(s, {}).get(name)
                if loc is not None:
                    vals, c = self.alternatives(path, s, loc)
                    if loc and loc[0] and loc[0][0][:1] == ":" and self.hollow(vals):  # Callable[...]: the type does not say which
                        vals, c = [*vals, *self.base(path, s, f"@p:{name}")[0]], False
                    return vals, c, not vals
            first = False
            s = parents[s] if s in parents else s.rpartition(".")[0]
        vals, c = self.module_name(path, name)
        return vals, c, False

    def hollow(self, vals: list) -> bool:
        """Nothing known, or only that it is a container, a Callable or something that satisfies a Protocol."""
        return all(v[0] == "many" or v[0] == "cont" and not self.type_value(*v[2:])[0] or v[0] == "ext" and v[1].endswith("Callable()")
                   or v[0] == "inst" and self.is_protocol(v[1]) for v in vals)

    def settle(self, declared: Result, others: list) -> Result:
        """A declared type holds for values that cannot be typed, not against one that is something else."""
        vals, cert = declared
        ids = {v[1] for v in vals}
        strange = [v for v in others if v[0] in ("inst", "cls", "func") and v[1] not in ids]
        if not strange:
            return vals, cert
        out = list(vals)
        self.merge(out, strange)
        return out, False

    def alternatives(self, path: str, scope: str, chains: list) -> Result:
        out: list = []
        cert = True
        declared = [ch for ch in chains if ch and ch[0][:1] == ":"]
        if declared and len(declared) < len(chains):
            others = [v for ch in chains if ch and ch not in declared for v in self.alternatives(path, scope, [ch])[0]]
            return self.settle(self.alternatives(path, scope, declared), others)
        for ch in chains:
            if ch is None:
                cert = False
            elif ch[0] == "#none":
                continue
            elif ch[0] == "#":
                out.append(("ext", "builtins"))
            else:
                vals, c = self.eval(path, scope, tuple(ch))
                cert = cert and c
                self.merge(out, vals)
                if out and out[0] == MANY:
                    break
        return out, cert and one(out)

    # ------------------------------------------------------------------ expression values

    def eval(self, path: str, scope: str, chain: tuple) -> Result:
        return self.cached(("eval", path, scope, chain), lambda: self._eval(path, scope, chain))

    def _eval(self, path: str, scope: str, chain: tuple) -> Result:
        self.file(path)
        if len(chain) > 1:
            vals, cert = self.eval(path, scope, chain[:-1])
            return self.steps(vals, cert, chain[-1:])
        return self.base(path, scope, chain[0])

    def base(self, path: str, scope: str, b: str) -> Result:
        if b[0] == ":":
            return self.type_value(b[1:], path, scope)
        if b[:3] == "@p:":
            given = self.files[path].data.get("given", {}).get(f"{scope}|{b[3:]}", [])
            out = list(self.alternatives(path, scope.rpartition(".")[0], given)[0]) if given else []
            if self.base_table is not None:
                self.asked.add(GUESS)
                self.merge(out, list(self.ask("args", self.round, f"{path}::{scope}", b[3:])))
            return out, False
        if b[:5] in ("@seq:", "@map:", "@alt:", "@box:", "@all:"):
            kind, _, name = b[1:].partition(":")
            if kind != "alt":
                return [("group", kind, path, name)], True
            where, chains = self.files[path].data["several"][name]
            return self.alternatives(path, where, chains)
        if b in ("@self", "@cls", "@super"):
            s = scope
            parents = self.files[path].data.get("parents", {})
            while s and not self.is_class(path, s):
                s = parents[s] if s in parents else s.rpartition(".")[0]
            if not s:
                return NOTHING
            cid = f"{path}::{s}"
            if b == "@super":
                if self.base_table is not None:
                    return [("sup", cid)], True
                ids = [i for i in self.class_bases(cid)[0] if "::" in i]
                return [("inst", i, "+") for i in ids], False
            return [("inst" if b == "@self" else "cls", cid, "+")], True
        if b.startswith("@req:"):
            imps = self.index[path].imports.get(("", b))
            return self.import_value(path, imps[0]) if imps else NOTHING
        if b[0] in "?#":
            return NOTHING
        vals, c, _ = self.lookup(path, scope, b)
        return vals, c

    def steps(self, vals: list, cert: bool, ops: tuple) -> Result:
        for op in ops:
            out: list = []
            misses = 0
            for v in vals:
                r, c = self.op(v, op)
                if not r:
                    misses += 1
                cert = cert and c
                self.merge(out, r)
                if out and out[0] == MANY:  # nothing can change that
                    break
            vals, cert = out, cert and one(out) and not misses
        return vals, cert

    def expand(self, v: Value) -> Result:
        """The value held by a variable, attribute or property."""
        if v[0] == "var":
            path, qual = v[1].split("::", 1)
            chains = self.files[path].locals.get("=", {}).get(qual)
            head, _, name = qual.rpartition(".")
            if head and name in self.files[path].attr_types.get(head, {}):  # a class attribute that methods assign to
                vals, cert = self.expand(("field", f"{path}::{head}", name))
                if chains is None:
                    return vals, cert
                first, c = self.alternatives(path, head, chains)
                out = [v for v in first if not (v[0] == "ext" and FIELD_MAKERS.search(v[1]))]
                self.merge(out, vals)
                return out, cert and c and one(out)
            if chains is None:
                return NOTHING
            return self.alternatives(path, head, chains)
        if v[0] == "field":
            return self.observed(v[1], v[2], self.field(v))
        if v[0] == "prop":
            return self.op(("func", v[1]), "()")
        return [v], one([v])

    def held(self, v: Value) -> Result:
        """The same, following names that stand for other names or attributes: mpf = context.mpf"""
        out: list = []
        todo, seen, cert = [v], {v}, True
        while todo:
            vals, c = self.expand(todo.pop(0))
            cert = cert and c
            for x in vals:
                if x[0] not in ("var", "field", "prop"):
                    self.merge(out, [x])
                elif x not in seen and len(seen) < 20:
                    seen.add(x)
                    todo.append(x)
        return out, cert and one(out)

    def field(self, v: Value) -> Result:
        path, qual = v[1].split("::", 1)
        entries = self.files[path].attr_types.get(qual, {}).get(v[2], [])
        if len(v) < 5 and self.nodes[f"{path}::{qual}"].attrs.get("dataclass"):  # filled in by the generated __init__
            vals, cert = self.expand((*v[:3], "o", "declared"))
            if self.hollow(vals) and self.base_table is not None:
                self.asked.add(GUESS)
                vals, cert = [*vals, *self.ask("args", self.round, v[1], v[2])], False
            return vals, cert
        if entries and entries[0][1] and entries[0][1][0][:1] == ":":
            first = self.alternatives(path, entries[0][0], [entries[0][1]])
            if len(entries) == 1:
                return first
            return self.settle(first, [x for s, ch in entries[1:] if ch and ch[0] != "#none" for x in self.alternatives(path, s, [ch])[0]])
        out: list = []
        cert = bool(entries)
        for scope, ch in entries:
            vals, c = self.alternatives(path, scope, [ch])
            if ch and ch[0] == "#none":
                continue
            cert = cert and c
            self.merge(out, vals)
        if out and cert and self.ask("written", v[2]):  # "obj.attr = other" outside the class
            cert = False
        return out, cert and one(out)

    def returns(self, fid: str) -> Result:
        return self.observed(fid, "", self.returned(fid))

    def returned(self, fid: str) -> Result:
        path, qual = fid.split("::", 1)
        s = self.index[path].syms[qual]
        sig = s.get("signature") or {}
        if sig.get("returns"):
            declared = self.type_value(sig["returns"], path, qual)
            if declared[0] or declared[1] or s["attrs"].get("generator") or not s["attrs"].get("definitions", 1) == 1:
                return declared
            return self.alternatives(path, qual, self.files[path].returns.get(qual, []))[0], False  # "-> T" says nothing by itself
        if s["attrs"].get("generator"):
            return [("gen", fid)], True
        return self.alternatives(path, qual, self.files[path].returns.get(qual, []))

    def op(self, v: Value, op: str) -> Result:
        if v == MANY_EXT:
            return [v], False
        if v[0] == "ext":
            if v[1].startswith("builtins") and (op[0] in "[<" or op == "()" and v[1][9:] in ("pop", "popleft", "get", "setdefault", "popitem", "copy", "values", "items")):
                return NOTHING  # a container holds anything
            return [("ext", v[1] + op)] if len(v[1]) < 200 else [], True
        if v[0] == "many":
            return [v], False
        return self.cached(("op", v, op), lambda: self._op(v, op))  # self.x = self.x.next recurses

    def _op(self, v: Value, op: str) -> Result:
        k = v[0]
        if k in ("var", "field", "prop") or k == "func" and op in ("[]", "<iter>"):
            if k == "func":
                return NOTHING
            vals, cert = self.expand(v)
            return self.steps(vals, cert, (op,))
        if op == "<copy>":
            return ([v], True) if k in ("group", "cont", "gen") else NOTHING
        if k == "group" and v[1] == "box":  # what "with pytest.raises(E) as x" gives
            self.file(v[2])
            return self.alternatives(v[2], *self.files[v[2]].data["several"][v[3]]) if op in (".value", ".exception") else ([v] if op == "<enter>" else [], True)
        if op[:2] == "<#":
            if k == "group" and v[1] == "seq":
                self.file(v[2])
                where, chains = self.files[v[2]].data["several"][v[3]]
                i = int(op[2:-1])
                return self.alternatives(v[2], where, chains[i : i + 1])[0], False
            return self.op(v, "<iter>")[0], False
        if k == "group":  # a list, tuple, set or dictionary written out in the code
            if op == "[]" or op[:2] == "<#" or op == "<iter>" and v[1] != "map":
                self.file(v[2])
                where, chains = self.files[v[2]].data["several"][v[3]]
                return self.alternatives(v[2], where, chains)[0], False  # entries can be added and replaced
            return ([("groupm", v, op[1:])], True) if op[0] == "." else NOTHING
        if k == "groupm":
            if op == "()" and v[1][1] == "map":
                if v[2] in ("get", "pop", "setdefault"):
                    return self.op(v[1], "[]")
                if v[2] == "values":
                    return [("group", "all", *v[1][2:])], True
            if op == "()" and v[2] == "copy":
                return [v[1]], True
            return self.op(v[1], "<iter>") if op == "()" and v[2] in ("pop", "popleft") else NOTHING
        if op in ("<sub>", "<sub?>"):  # a subclass made at run time, which has no symbol of its own
            return ([("cls", v[1], "made")], op == "<sub>") if k == "cls" else NOTHING
        if op == ".__class__" and k in ("inst", "cls"):
            return ([("cls", *v[1:])], True) if k == "inst" else NOTHING
        if op[0] == ".":
            name = op[1:]
            if k == "mod":
                return self.mod_member(v[1], name)
            if k == "ns":
                sid = f"{v[1]}::{v[2]}.{name}"
                return ([self.sym_value(sid)], True) if sid in self.nodes else NOTHING
            if k in ("cls", "inst"):
                r = self.class_member(v[1], name, k, len(v) == 2)
                if not r[0] and (g := self.getattr_of(v, name)):
                    return self.steps(g, False, ("()",))
                return r
            if k == "sup":
                ids = self.ask("after", v[1], name)
                found = [self.method_value(s) for s in ids if s != "?"]
                return found, len(ids) == 1 and bool(found)
            if k == "cont":
                return [("contm", v, name)], True
            if k == "func":  # an attribute of what a decorator made of the function
                out: list = []
                for x in self.wrapped(v[1]):
                    if x[0] == "inst":
                        self.merge(out, self.class_member(x[1], name, "inst", len(x) == 2)[0])
                return out, False
            return NOTHING
        if op == "()":
            if k == "cls":
                return [("inst", *v[1:])], True
            if k == "func":
                return self.returns(v[1])
            if k == "inst":
                return self.steps(*self.class_member(v[1], "__call__", "inst", len(v) == 2), ("()",))
            if k == "contm":
                cont, name = v[1], v[2]
                if name in ("get", "pop", "at", "setdefault", "popleft", "first"):
                    return self.type_value(*cont[2:])
                if name in ("values", "copy", "filter", "all", "order_by"):
                    return [("cont", "seq", *cont[2:])], True
            return NOTHING
        if op == "<enter>":
            if k == "gen":
                path, qual = v[1].split("::", 1)
                return self.alternatives(path, qual, self.files[path].returns.get(qual, []))
            if k == "inst":
                r = self.class_member(v[1], "__enter__", "inst", len(v) == 2)
                r = r if r[0] else self.class_member(v[1], "__aenter__", "inst", len(v) == 2)
                return self.steps(*r, ("()",)) if r[0] else ([v], True)
            return self.type_value(*v[2:]) if k == "cont" else ([v], True)
        if k == "cont" and (op == "[]" or v[1] == "seq"):
            return self.type_value(*v[2:])
        if k == "gen" and op == "<iter>":
            return self.op(v, "<enter>")
        if k == "inst":
            r = self.class_member(v[1], "__getitem__" if op == "[]" else "__iter__", "inst", len(v) == 2)
            r = self.steps(*r, ("()",))
            return r if op == "[]" else self.steps(*r, ("<iter>",)) if r[0] and r[0][0][0] in ("cont", "gen") else NOTHING
        return NOTHING

    def class_bases(self, cid: str) -> tuple[list[str], bool]:
        """Base classes, in order. A base outside the repository is "ext:name", one that cannot be told is "?"."""
        return self.cached(("bases", cid), lambda: self._class_bases(cid), (["?"], False))

    def _class_bases(self, cid: str) -> tuple[list[str], bool]:
        path = cid.split("::", 1)[0]
        self.file(path)
        ids: list[str] = []
        for chain, scope in self.index[path].inherits.get(cid, []):
            if chain == ["object"] or chain[-1] in (".Generic", ".Protocol") or chain in (["Generic"], ["Protocol"]):
                continue
            vals, cert = self.eval(path, scope, tuple(chain))
            for v in vals:  # class Unit(registry.Unit), where registry.Unit = SomeUnit
                if v[0] in ("var", "field"):
                    held, c = self.held(v)
                    vals, cert = [*(x for x in vals if x != v), *held], cert and c
            hit = list(dict.fromkeys(v[1] for v in vals if v[0] == "cls" and v[1] != cid))
            if not hit:
                ext = [v[1] for v in vals if v[0] == "ext"]
                name = ext[0] if ext and cert else chain[0] if len(chain) == 1 and chain[0] in BUILTINS else ""
                hit = [f"ext:{name}"] if name else ["?"]
            elif not cert:
                hit = ["?", *hit]
            ids += [h for h in hit if h == "?" or h not in ids]
        return ids, "?" not in ids

    def linear(self, cid: str) -> tuple[str, ...]:
        """Method resolution order (C3) over the base table. "?" first after the class if it cannot be linearised."""
        known = self._orders.get(cid)
        if known is not None:
            return known
        bases = self.base_table.get(cid, [])
        above, todo = [], list(bases)
        while todo:
            b = todo.pop(0)
            if b not in above:
                above.append(b)
                todo += self.base_table.get(b, [])
        # A cycle is an error in the program. Whoever is asked first must not decide what the others see.
        if cid in above or any(self.linear(b)[1:2] == ("?cycle",) for b in bases if "::" in b):
            self._orders[cid] = (cid, "?cycle", *(b for b in above if "::" in b and b != cid))
            return self._orders[cid]
        lists = [list(self.linear(b)) if "::" in b else [b] for b in bases] + [list(bases)]
        out = [cid]
        while lists := [x for x in lists if x]:
            head = next((x[0] for x in lists if x[0] == "?" or not any(x[0] in y[1:] for y in lists)), None)
            if head is None:  # Python would refuse this class; follow the bases in depth
                out[1:] = ["?", *dict.fromkeys(b for x in lists for b in x if b != "?" and b not in out)]
                break
            out.append(head)
            if head == "?":
                x = next(x for x in lists if x[0] == "?")
                x.pop(0)
                lists = [y[1:] if y is not x and y[:1] == ["?"] else y for y in lists]
            else:
                lists = [y[1:] if y[0] == head else y for y in lists]
        self._orders[cid] = tuple(out)
        return self._orders[cid]

    def order(self, cid: str) -> tuple[str, ...]:
        if self.base_table is not None:
            return self.ask("order", cid)
        # While the base table is being built only plain nesting is needed: "class X(module.Outer.Inner)".
        self.premature = True
        out, todo = [cid], [cid]
        while todo:
            for b in self.class_bases(todo.pop(0))[0]:
                if b not in out:
                    out.append(b)
                    if "::" in b:
                        todo.append(b)
        return tuple(out)

    @staticmethod
    def outside(base: str, name: str) -> bool:
        """Could a base class from outside the repository provide this member?"""
        known = KNOWN_BASES.get(base[4:].split("[")[0])
        return known is None or name in known

    def pick(self, order: tuple[str, ...], name: str) -> tuple[str | None, bool]:
        """First class in the order with a method of this name, and whether nothing unknown comes before it."""
        sure = True
        for c in order:
            if "::" not in c:
                sure = sure and c[0] != "?" and not self.outside(c, name)
            elif sid := self.member(c, name):
                return sid, sure
        return None, sure

    def below(self, cid: str, name: str) -> tuple[str, ...]:
        """What subclasses run instead of the method that cid itself would run."""
        own = self.pick(self.linear(cid), name)[0]
        found = (self.pick(self.linear(c), name)[0] for c in sorted(self.descendants(cid)))
        return tuple(dict.fromkeys(s for s in found if s and s != own))

    def after(self, cid: str, name: str) -> tuple[str, ...]:
        """Targets of super().name in cid. A subclass with several bases can insert another class."""
        out = {}
        for c in (cid, *sorted(self.descendants(cid))):
            order = self.linear(c)
            sid, sure = self.pick(order[order.index(cid) + 1 :], name) if cid in order else (None, False)
            if sid:
                out.setdefault(sid, None)
            if not sure:
                out.setdefault("?", None)
        return tuple(out)

    def member(self, cid: str, name: str) -> str | None:
        return self.index[cid.split("::", 1)[0]].members.get(cid, {}).get(name)

    def method_value(self, sid: str, override: bool = False) -> Value:
        v = ("prop", sid) if self.nodes[sid].attrs.get("property") else self.sym_value(sid)
        return (*v, "o") if override and v[0] in ("func", "prop") else v

    def held_below(self, cid: str, name: str, exact: bool) -> list[Value]:
        """The attribute as subclasses assign it, for an object that may belong to one of them."""
        if exact or self.base_table is None:
            return []
        return [("field", c, name, "o") for c in self.ask("holders", cid, name)[:MAX_PASSED]]

    def getattr_of(self, v: Value, name: str) -> list[Value]:
        """The __getattr__ that is asked for an attribute which the class does not have."""
        if v[0] != "inst" or name[:2] == "__" or self.base_table is None or self.class_member(v[1], name, "inst", len(v) == 2)[0]:
            return []
        return [x for x in self.class_member(v[1], "__getattr__", "inst", len(v) == 2)[0] if x[0] == "func"]

    def is_protocol(self, cid: str) -> bool:
        n = self.nodes.get(cid)
        return n is not None and any(b.split("[")[0].split(".")[-1] == "Protocol" for b in n.attrs.get("bases", []))

    def class_member(self, cid: str, name: str, as_: str, exact: bool = True, seen: frozenset = frozenset()) -> Result:
        """Method or attribute as the class resolves it. With ``exact`` False the object may belong to a
        subclass, so overrides below are candidates too."""
        sure = True
        found: list = []
        for c in self.order(cid):
            if "::" not in c:
                sure = sure and c[0] != "?" and not self.outside(c, name)
                continue
            path, qual = c.split("::", 1)
            self.file(path)
            node = self.nodes[c]
            fields = self.files[path].attr_types.get(qual, {})
            sid = self.member(c, name)
            if sid is not None:
                found = [self.method_value(sid)]
                if as_ == "inst" and found[0][0] == "func" and any(
                        name in self.files[k.split("::", 1)[0]].attr_types.get(k.split("::", 1)[1], {}) for k in self.order(cid) if "::" in k):  # fmt: skip
                    found.append(("field", c, name))  # self.go = ... hides the method of that name
                    sure = False
                break
            if name in node.fields or name + "?" in node.fields or name in fields:
                others = self.held_below(cid, name, exact)
                return [("field", c, name), *others], sure and not others
            if node.attrs.get("form") == "alias" and node.value and c not in seen:
                vals, known = self.type_value(node.value, path, qual.rpartition(".")[0])
                for v in vals:
                    if v[0] == "inst" and v[1] not in seen:
                        r, c2 = self.class_member(v[1], name, as_, exact, seen | {c})
                        if r:
                            return r, sure and known and c2
        if not found:
            return self.held_below(cid, name, exact), False
        if not exact and found[0][0] in ("func", "prop") and self.base_table is not None:
            own = self.nodes[found[0][1]]
            others = self.ask("below", cid, name)
            if others:
                self.merge(found, [self.method_value(s, True) for s in others[:12]])
                sure = False
            if own.attrs.get("abstractmethod") or self.is_protocol(own.id.rpartition(".")[0]):
                sure = False  # this body is a declaration; something else runs
        return found, sure

    def type_value(self, text: str, path: str, scope: str) -> Result:
        if len(text) > 300:
            return NOTHING
        return self.cached(("type", path, scope, text), lambda: self._type_value(text.strip().strip("\"'").strip(), path, scope))

    def _type_value(self, text: str, path: str, scope: str) -> Result:
        alts = [a for a in split_top(text, "|") if a not in NONE_TYPES]
        if len(alts) != 1:
            out: list = []
            for a in alts:
                self.merge(out, self.type_value(a, path, scope)[0])
            return out, False
        text = alts[0]
        if text.endswith("[]"):
            return [("cont", "seq", text[:-2], path, scope)], True
        m = re.fullmatch(r"([A-Za-z_$][\w.$]*)\s*(?:[\[<](.*)[\]>])?", text, re.S)
        if not m:
            return NOTHING
        name, args = m.group(1), split_top(m.group(2), ",") if m.group(2) else []
        short = name.split(".")[-1]
        if short in ("Union",):
            return self._type_value(" | ".join(args), path, scope)
        if args and short in TRANSPARENT:
            return self.type_value(args[-1] if short == "Coroutine" else args[0], path, scope)
        if short in MAPS and args:
            return [("cont", "map", args[-1], path, scope)], True
        if short in SEQ and args:
            if short in ("tuple", "Tuple") and len(args) > 1 and args[1] != "...":
                return NOTHING
            return [("cont", "seq", args[0], path, scope)], True
        if short == "Self" or text == "this":
            return self.base(path, scope, "@self")
        parts = name.split(".")
        # a class body is not an enclosing scope for its methods, but its own annotations see it
        vals, cert = self.eval(path, scope, (parts[0], *("." + p for p in parts[1:])))
        if short in ("type", "Type") and args:
            vals, cert = self.type_value(args[0], path, scope)
            return [("cls", v[1], "+") for v in vals if v[0] == "inst"], cert
        out = []
        for v in vals:
            if v[0] == "cls":
                n = self.nodes[v[1]]
                if n.attrs.get("form") == "alias" and n.value and not n.fields:
                    r, c = self.type_value(n.value, n.path, n.qualname.rpartition(".")[0])
                    self.merge(out, r or [("inst", v[1], "+")])
                    cert = cert and (c or not r)
                else:
                    self.merge(out, [("inst", v[1], "+")])
            elif v[0] == "ext":
                self.merge(out, self.op(v, "()")[0])
        return out, cert and one(out)

    # ------------------------------------------------------------------ edges

    def src(self, path: str, scope: str) -> str:
        """Graph node that owns a scope: the symbol, or the file for module-level code."""
        while scope and scope not in self.index[path].syms:
            scope = "" if scope[0] in "\0<" else scope.rpartition(".")[0]
        return f"{path}::{scope}" if scope else path

    def link_imports(self, path: str, f: Facts) -> None:
        fam = self.index[path].family
        exports = self.index[path].exports
        for i in [*f.imports, *({"m": e["m"], "l": 0, "n": None if e["o"] == "*" else e["o"], "ln": e["ln"], "x": True}
                                for e in f.exports if e["m"])]:  # fmt: skip
            mods, cert = self.module(path, i["m"], i["l"])
            ln = i["ln"]
            if not mods:
                self.missing.append([("." * i["l"]) + i["m"], i["n"], ln])
            conf, prov = (RESOLVED, Provenance.RESOLVER) if cert else (AMBIGUOUS, Provenance.HEURISTIC)
            for m in mods:
                if m[0] == "ext":
                    self.external(path, m[1], fam, ln)
                    continue
                if not m[1].startswith("dir:"):
                    self.edge(path, m[1], EdgeKind.IMPORTS, prov, conf, path, ln, {"names": [i["n"]]} if i["n"] else None)
                if i["n"] in (None, "*", "="):
                    continue
                vals, c = self.mod_member(m[1], i["n"])
                if not vals and i["n"] == "default":
                    vals, c = self.exported(m[1], "=")
                for v in vals:
                    if v[0] == "mod" and not v[1].startswith("dir:"):
                        self.edge(path, v[1], EdgeKind.IMPORTS, prov, conf, path, ln)
                    elif v[0] in ("cls", "func", "var"):
                        ok = c and cert
                        self.edge(path, v[1], EdgeKind.IMPORTS, Provenance.RESOLVER if ok else Provenance.HEURISTIC,
                                  RESOLVED if ok else AMBIGUOUS, path, ln, {"names": [i["n"]]})  # fmt: skip
                        reexport = i.get("x") or path.endswith("__init__.py") or i.get("a") in exports
                        if reexport and v[1].split("::")[0] != path:
                            self.edge(path, v[1], EdgeKind.EXPORTS, Provenance.RESOLVER if ok else Provenance.HEURISTIC,
                                      RESOLVED if ok else AMBIGUOUS, path, ln)  # fmt: skip
                if not vals and fam == "python":
                    self.link_lazy(self.src(path, i.get("s", "")), [m[1]], path, ln)
                if not vals and cert and self.closed_module(m[1], i["n"]):
                    self.missing.append([("." * i["l"]) + i["m"], i["n"], ln])
        for e in f.exports:
            if e["m"] is None:
                for v in self.module_name(path, e["o"])[0]:
                    if v[0] in ("cls", "func", "var"):
                        own = v[1].startswith(path + "::")
                        self.edge(path, v[1], EdgeKind.EXPORTS, Provenance.AST if own else Provenance.RESOLVER,
                                  1.0 if own else RESOLVED, path, e["ln"])  # fmt: skip

    def closed_module(self, mod: str, name: str) -> bool:
        """True if static reading shows that the module does not provide the name."""
        fi = self.file(mod)
        if fi is None or fi.facts.error or "__getattr__" in fi.syms:
            return False
        f = fi.facts
        if fi.family == "js":
            return bool(f.exports) and not any(e["n"] == "*" for e in f.exports) and f.language == "typescript"
        # names bound by a module-level for or with, or through "global", are listed but are not symbols
        return not fi.dynamic and not fi.stars and name not in f.data.get("other_names", [])

    def external(self, path: str, module: str, fam: str, line: int) -> None:
        if fam == "js":
            top = "/".join(module.split("/")[: 2 if module.startswith("@") else 1])
            if module.startswith("node:") or top in NODE_BUILTINS or not re.fullmatch(r"@?[\w./-]+", top):
                return
        else:
            top = module.split(".")[0]
            if top in STDLIB or not top:
                return
            top = DISTRIBUTIONS.get(top, top)
        pid = package_id(top)
        self.found.setdefault(pid, Node(id=pid, kind=NodeKind.PACKAGE, name=top))
        self.edge(path, pid, EdgeKind.IMPORTS, Provenance.AST, 1.0, path, line)

    def link_refs(self, path: str, f: Facts) -> None:
        for scope, kind, chain, line, extra, look in f.refs:
            src = self.src(path, scope)
            if kind == "sql":
                self.link_sql(path, src, line, extra)
                continue
            if self.runtime is not None:
                self.eval(path, look, ch := tuple(chain[:-1] if kind == "implicit" else chain))
                self.why = self.rests(path, look, ch)
            if kind == "implicit":
                self.link_implicit(path, src, tuple(chain), line, look)
                continue
            self.link_ref(path, src, kind, tuple(chain), line, extra, look)
        self.why = ""
        for q in self.index[path].injected:
            for fid in self.ask("fixtures", path, q).values():
                ln = self.index[path].syms[q]["start_line"]
                self.edge(f"{path}::{q}", fid, EdgeKind.CALLS, Provenance.RESOLVER, RESOLVED, path, ln, {"via": "fixture"})
        for q in self.index[path].injected:
            if not self.index[path].syms[q]["attrs"].get("fixture"):
                for sid, how in self.ask("setup", path, q):
                    sure = how != "setup of a subclass"
                    self.edge(f"{path}::{q}", sid, EdgeKind.CALLS, Provenance.RESOLVER if sure else Provenance.HEURISTIC,
                              RESOLVED if sure else AMBIGUOUS, path, self.index[path].syms[q]["start_line"], {"via": how})  # fmt: skip

    def link_sql(self, path: str, src: str, line: int, q: dict) -> None:
        """Tables and columns named in SQL text. Certain only where the whole statement is known and one CREATE TABLE
        in the repository says what the table has."""
        info = {t: self.ask("table", t) for t in {*q["tables"], *(t for c in q["columns"] for t in c[0])}}
        partial = q["partial"]
        found: dict[str, list[dict]] = {t: [] for t in q["tables"] if info[t]}

        def put(table: str, col: str, how: str, ln: int, sure: bool, conf: float = AMBIGUOUS, why: str = "", missing: bool = False) -> None:
            if partial:
                sure, conf, why = False, min(conf, PARTIAL), why or "part of the statement is built at run time"
            r = {"column": col, "line": ln, "how": how, "provenance": (Provenance.RESOLVER if sure else Provenance.HEURISTIC).value,
                 "confidence": RESOLVED if sure else conf}  # fmt: skip
            if why:
                r["why"] = why
            if missing:
                r["missing"] = True
            if table in found and r not in found[table]:
                found[table].append(r)

        for cands, col, how, ln, mode, quoted in q["columns"]:
            tables = [t for t in cands if info[t]]
            if not tables:
                continue
            first = info[cands[0]]
            if mode == "one" or mode == "inner" and first and first[0] and col in first[1]:
                if not first:
                    continue
                if col == "*":
                    put(cands[0], "*", how, ln, False, why="every column, by position or by name")
                elif not first[0]:
                    put(cands[0], col, how, ln, False, why="the table's columns are not known")
                elif col in first[1]:
                    put(cands[0], col, how, ln, True)
                elif not quoted:  # MySQL writes strings in double quotes
                    put(cands[0], col, how, ln, False, why="the table has no such column", missing=True)
                continue
            among = f"unqualified, could belong to {', '.join(cands)}"
            has = [t for t in tables if info[t][0] and col in info[t][1]]
            unknown = [t for t in tables if not info[t][0]]
            for t in has:
                put(t, col, how, ln, False, AMBIGUOUS if len(has) == 1 else 0.3, among)
            for t in unknown:
                put(t, col, how, ln, False, 0.3, among)
            if not has and not unknown and len(tables) == len(cands) and mode == "inner" and not quoted:
                for t in tables:
                    put(t, col, how, ln, False, 0.3, "no table in this statement has such a column", missing=True)
            elif not has and not unknown and len(tables) == len(cands) and not quoted:
                for t in tables:
                    put(t, col, how, ln, False, 0.3, among + "; none of them has it", missing=True)
        for t, cols in found.items():
            # A sentence can look like a statement. A column that the table really has settles it.
            sure = info[t][0] and not partial and any(c["provenance"] == Provenance.RESOLVER.value or c["column"] == "*" for c in cols)
            attrs: dict[str, Any] = {"via": "sql_text", "columns": cols}
            if partial:
                attrs["partial"] = True
            if q["tables"][t][1]:
                attrs["write"] = True
            self.edge(src, "table:" + t, EdgeKind.USES_MODEL, Provenance.RESOLVER if sure else Provenance.HEURISTIC, RESOLVED if sure else AMBIGUOUS,
                      path, q["tables"][t][0], attrs)  # fmt: skip

    def link_implicit(self, path: str, src: str, chain: tuple, line: int, look: str) -> None:
        """a + b runs a.__add__ if a is one of ours. Which side answers is decided at run time."""
        name = chain[-1][1:]
        if name == "<set>":  # obj.x = value runs __set__ of the descriptor x
            if len(chain) > 2:
                self.link_descriptor(src, chain[:-1], "__set__", path, line, look)
            return
        for v in self.eval(path, look, chain[:-1])[0]:
            for o in self.held(v)[0] if v[0] in ("var", "field", "prop") else [v]:
                if o[0] != "inst":
                    continue
                found = []
                for n in (name, *FALLBACK.get(name, ())):
                    found = [y for x in self.class_member(o[1], n, "inst", len(o) == 2)[0]
                             for y in (self.held(x)[0] if x[0] in ("var", "field") else [x]) if y[0] == "func"]  # __rmul__ = __mul__
                    if found:
                        break
                    if self.link_mixin(src, o, n, path, line):
                        break
                for x in found:
                    self.edge(src, x[1], EdgeKind.CALLS, Provenance.HEURISTIC, OPERATOR, path, line, {"via": "operator"})

    def link_descriptor(self, src: str, chain: tuple, method: str, path: str, line: int, look: str) -> None:
        for v in self.eval(path, look, chain[:-1])[0]:
            for o in self.held(v)[0] if v[0] in ("var", "field", "prop") else [v]:
                if method == "__set__" and o[0] == "inst":  # a property has a setter
                    for x in self.class_member(o[1], chain[-1][1:], "inst", len(o) == 2)[0]:
                        if x[0] == "prop":
                            self.edge(src, x[1], EdgeKind.CALLS, Provenance.HEURISTIC, OPERATOR, path, line, {"via": "property"})
                for c in self.order(o[1]) if o[0] in ("inst", "cls") else ():
                    fi = self.file(c.split("::")[0]) if "::" in c else None
                    if fi is None or chain[-1][1:] not in fi.facts.data.get("made", {}).get(c.split("::", 1)[1], ()):
                        continue
                    where, qual = c.split("::", 1)
                    for x in self.alternatives(where, qual, self.files[where].locals.get("=", {}).get(f"{qual}{chain[-1]}", []))[0]:
                        for m in self.class_member(x[1], method, "inst", len(x) == 2)[0] if x[0] == "inst" else ():
                            if m[0] == "func":
                                self.edge(src, m[1], EdgeKind.CALLS, Provenance.HEURISTIC, OPERATOR, path, line, {"via": "descriptor"})
                    break

    def link_mixin(self, src: str, o: Value, name: str, path: str, line: int) -> bool:
        """A method that collections.abc provides: it runs the methods it is built on."""
        for c in self.order(o[1]):
            used = MIXINS.get(c.rpartition(".")[2], {}).get(name) if c.startswith(("ext:collections.abc.", "ext:typing.")) else None
            for n in used or ():
                for x in self.class_member(o[1], n, "inst", len(o) == 2)[0]:
                    if x[0] == "func":
                        self.edge(src, x[1], EdgeKind.CALLS, Provenance.HEURISTIC, OPERATOR, path, line, {"via": "library method"})
            if used:
                return True
        return False

    def give_up(self, src: str, line: int, chain: tuple, why: str) -> None:
        """Note a call without an edge, unless nothing in the repository has that name."""
        name = chain[-1].lstrip(".")
        if chain[-1][0] == "." and not self.ask("named", self.index[src.split("::")[0]].family, name):
            return
        text = "".join("..." if c[0] == "?" else c.lstrip("@") if i == 0 else c for i, c in enumerate(chain))[:120]
        entry = {"line": line, "call": text, "name": name if re.fullmatch(r"[\w$]+", name) else "", "why": why}
        known = self.unresolved.setdefault(src, [])
        if entry not in known:
            known.append(entry)

    def link_ref(self, path: str, src: str, kind: str, chain: tuple, line: int, extra, look: str) -> None:
        # Attributes on the way to the target are uses too. Anything up to the last call was recorded with that call.
        start = max((i + 1 for i, op in enumerate(chain[:-1]) if op[0] in "([<"), default=1)
        for i in range(start, len(chain)):
            vals, cert = self.eval(path, look, chain[:i])
            for v in vals:
                if v[0] in ("var", "field", "prop"):
                    self.use_edge(src, v, "ref", cert, path, line, None)
        asks = False
        for i in range(start, len(chain)):
            if chain[i][0] == "." and extra != "write":
                for v in self.eval(path, look, chain[:i])[0]:
                    for o in self.held(v)[0] if v[0] in ("var", "field", "prop") else [v]:
                        for g in self.getattr_of(o, chain[i][1:]):
                            self.edge(src, g[1], EdgeKind.CALLS, Provenance.HEURISTIC, OPERATOR, path, line, {"via": "__getattr__"})
                            asks = i == len(chain) - 1
        if len(chain) > 1 and chain[-1][0] == ".":
            self.link_descriptor(src, chain, "__set__" if extra == "write" else "__get__", path, line, look)
        vals, cert = self.eval(path, look, chain)
        if kind == "call" and not cert and vals and all(v[0] in ("ext", "many") for v in vals):
            vals = []  # one possibility is outside the repository, the others are not known
            if len(chain) > 1 and chain[-1][0] == ".":
                if why := self.by_name_only(src, chain[-1][1:], True, path, line, extra):
                    self.give_up(src, line, chain, why)
                return
        if vals:
            own = [v for v in vals if not (v[0] == "field" and len(v) > 3)]
            if len(own) == 1 < len(vals) and len(chain) > 1 and own[0][0] == "field" and kind != "call":  # declared here, and also set by subclasses
                owner, cert = self.eval(path, look, chain[:-1])
                cert = cert and len(owner) == 1
            for v in vals:
                self.use_edge(src, v, kind, cert and not (v[0] == "field" and len(v) > 3), path, line, extra)
            if kind == "call" and (asks or self.guessed(path, look, chain) or any(v[0] in ("var", "field") and self.leans(v) for v in vals)):
                if len(chain) > 1 and chain[-1][0] == ".":
                    self.by_name_only(src, chain[-1][1:], True, path, line, extra)
                self.give_up(src, line, chain, "receiver known only from the callers that were found")
            elif kind == "call" and any(v[0] == "func" and self.is_protocol(v[1].rpartition(".")[0]) for v in vals):
                self.give_up(src, line, chain, "any class that fits the Protocol can be meant")
            if kind == "call" and all(v[0] in ("var", "field") and self.hollow(self.held(v)[0]) for v in vals):
                self.give_up(src, line, chain, "called through a value")
            return
        if kind in ("type", "inherit"):
            return
        if len(chain) > 1 and chain[-1][0] == ".":
            owner, known = self.eval(path, look, chain[:-1])
            name = chain[-1][1:]
            self.link_lazy(src, [o[1] for o in owner if o[0] == "mod"], path, line)
            owner = [x for o in owner for x in (self.held(o)[0] if o[0] in ("var", "field", "prop") else [o])]
            for o in owner:
                if o[0] == "inst" and kind == "call":
                    self.link_mixin(src, o, name, path, line)
                if o[0] == "inst":  # defined only below the static type
                    for sid in self.ask("below", o[1], name):
                        self.edge(src, sid, EdgeKind.CALLS if kind == "call" else EdgeKind.REFERENCES, Provenance.HEURISTIC, AMBIGUOUS,
                                  path, line, {"why": "defined in a subclass"})  # fmt: skip
            if kind != "call":
                return
            if owner:
                if not known or self.guessed(path, look, chain[:-1]) or any(o[0] == "inst" and self.is_protocol(o[1]) for o in owner):
                    self.give_up(src, line, chain, "receiver known only in part")
                elif any(o[0] in ("inst", "cls") for o in owner) and not any(self.ask("below", o[1], name) for o in owner if o[0] == "inst"):
                    self.give_up(src, line, chain, "not found on the class in this repository")
                return
            if why := self.by_name_only(src, name, True, path, line, extra):
                self.give_up(src, line, chain, why)
        elif len(chain) == 1 and kind == "call" and chain[0] not in BUILTINS and chain[0][0] not in "?#@":
            if self.lookup(path, look, chain[0])[2]:
                self.give_up(src, line, chain, "called through a value")
            elif why := self.by_name_only(src, chain[0], False, path, line, extra):
                self.give_up(src, line, ("." + chain[0],), why)
        elif kind == "call" and chain[0] == "getattr" and len(chain) > 1:
            self.give_up(src, line, chain, "attribute chosen at run time")
        elif kind == "call" and chain[-1] == "[]" and not any(v[0] == "ext" for v in self.eval(path, look, chain[:-1])[0]):
            self.give_up(src, line, chain, "called through a value")

    def link_lazy(self, src: str, mods: list[str], path: str, line: int) -> None:
        """A name that a module does not have is asked from its __getattr__."""
        for m in mods:
            fi = self.file(m) if not m.startswith("dir:") else None
            if fi is not None and "__getattr__" in fi.syms:
                self.edge(src, f"{m}::__getattr__", EdgeKind.CALLS, Provenance.HEURISTIC, OPERATOR, path, line, {"via": "module __getattr__"})

    def descendants(self, cid: str) -> set[str]:
        out: set[str] = set()
        todo = [cid]
        while todo:
            for s in self.subclasses.get(todo.pop(), ()):
                if s not in out:
                    out.add(s)
                    todo.append(s)
        return out

    def by_name_only(self, src: str, name: str, attr: bool, path: str, line: int, extra) -> str:
        """Link to the few symbols with this name. Otherwise return the reason for not linking."""
        if name in COMMON or len(name) < 3 or name.startswith("__"):
            return "receiver unknown, and the name is too common to match by"
        named = self.ask("named", self.index[path].family, name)
        if isinstance(named, int):  # too many to mean anything
            return f"receiver unknown, {named} candidates"
        cands = [(i, prop) for i, k, prop in named if i != src and (attr or k != NodeKind.METHOD)]
        if 0 < len(cands) <= 3:
            for c, prop in cands:
                if (src, c, EdgeKind.CALLS) in self.out:
                    continue  # already linked for a better reason
                self.edge(src, c, EdgeKind.CALLS, Provenance.HEURISTIC, (0.45, 0.3, 0.2)[len(cands) - 1], path, line,
                          {"why": f"name match, {len(cands)} candidate(s)", **({"via": "property"} if prop else self.shape(line, extra))})  # fmt: skip
        return f"receiver unknown, {len(cands)} candidates" if len(cands) > 3 else ""

    @staticmethod
    def shape(line: int, extra) -> dict:
        if not isinstance(extra, list):
            return {}
        out = {"line": line, "args": extra[0], "kwargs": extra[1], "star": bool(extra[2])}
        if len(extra) > 3 and extra[3]:
            out[extra[3]] = True  # jsx or decorator
        if len(extra) > 4 and extra[4]:
            result, members, via, awaited = extra[4]
            out["result"] = result
            out.update({k: v for k, v in (("result_members", members), ("result_via", via), ("awaited", awaited)) if v})
        return {"call": out}

    def use_edge(self, src: str, v: Value, kind: str, cert: bool, path: str, line: int, extra) -> None:
        prov, conf = (Provenance.RESOLVER, RESOLVED) if cert else (Provenance.HEURISTIC, AMBIGUOUS)
        k = v[0]
        attrs = {"write": True} if extra == "write" else {}

        def put(dst: str, ek: EdgeKind, a: dict | None = None) -> None:
            self.edge(src, dst, ek, prov, conf, path, line, {**attrs, **(a or {})})

        if k in ("cls", "func", "var"):
            dst = v[1]
            if len(v) > 2 and k == "func":
                attrs["why"] = "possible override"
            made = k == "cls" and v[2:] == ("made",)
            if made:
                attrs["why"] = "a subclass made at run time"
            elif len(v) > 2 and k == "cls" and kind == "call" and (self.ask("extended", dst) or self.is_protocol(dst)):  # cls(...) may build a subclass
                prov, conf, cert = Provenance.HEURISTIC, AMBIGUOUS, False
            is_model = k == "cls" and self.nodes[dst].kind == NodeKind.DB_MODEL
            if is_model and kind != "inherit":
                put(dst, EdgeKind.USES_MODEL)
            if kind == "inherit":
                put(dst, EdgeKind.INHERITS)
            elif kind == "type":
                put(dst, EdgeKind.USES_TYPE)
            elif kind == "call" and k != "var":
                if made:
                    self.edge(src, dst, EdgeKind.CALLS, Provenance.HEURISTIC, AMBIGUOUS, path, line, {**attrs, **self.shape(line, extra)})
                else:
                    put(dst, EdgeKind.CALLS, self.shape(line, extra))
                if k == "cls":
                    for x in self.metaclass(dst):
                        for m in self.class_member(x[1], "__call__", "inst", len(x) == 2)[0]:
                            if m[0] == "func":
                                self.edge(src, m[1], EdgeKind.CALLS, Provenance.HEURISTIC, OPERATOR, path, line, {"via": "metaclass"})
                    for ctor in ("__init__", "__new__", "constructor", "__post_init__"):
                        r, c = self.class_member(dst, ctor, "inst", len(v) == 2)
                        for x in r:
                            if x[0] == "func":
                                self.edge(src, x[1], EdgeKind.CALLS, prov if c else Provenance.HEURISTIC, conf if c else AMBIGUOUS, path, line,
                                          {"via": "constructor", **self.shape(line, extra)})  # fmt: skip
            elif not is_model or kind == "call":
                put(dst, EdgeKind.REFERENCES)
            if k == "var" and kind == "call":
                vals, c = self.held(v)
                for x in vals:
                    if x[0] in ("cls", "func", "inst"):
                        self.use_edge(src, x, "call", cert and c, path, line, extra)
            if k == "func" and kind == "call":
                self.link_wrapper(src, dst, path, line, extra)
        elif k == "prop":
            put(v[1], EdgeKind.CALLS, {"via": "property", **({"why": "possible override"} if len(v) > 2 else {})})
            if kind == "call":  # obj.prop(...) calls what the property returns
                vals, c = self.held(v)
                for x in vals:
                    if x[0] in ("cls", "func", "inst"):
                        self.use_edge(src, x, "call", cert and c, path, line, extra)
        elif k == "field":
            put(v[1], EdgeKind.REFERENCES, {"members": [v[2]]})
            node = self.nodes[v[1]]
            if node.attrs.get("settings"):
                put("config:" + (node.attrs.get("env_prefix", "") + v[2]).upper(), EdgeKind.READS_CONFIG, {"via": "settings"})
            if kind == "call":
                for x in self.held(v)[0]:
                    if x[0] in ("cls", "func", "inst"):
                        self.use_edge(src, x, "call", False, path, line, extra)
        elif k == "inst" and kind == "call":
            r, c = self.class_member(v[1], "__call__", "inst", len(v) == 2)
            for x in r:
                self.use_edge(src, x, "call", cert and c, path, line, extra)
        elif k == "sup" and kind == "call":  # super(...) in a JavaScript constructor
            ids = self.ask("after", v[1], "constructor")
            for s in ids:
                if s != "?":
                    self.edge(src, s, EdgeKind.CALLS, prov if len(ids) == 1 else Provenance.HEURISTIC, conf if len(ids) == 1 else AMBIGUOUS, path, line,
                              {"via": "constructor", **self.shape(line, extra)})  # fmt: skip
        elif k == "mod" and not v[1].startswith("dir:") and v[1] != path and kind == "ref":
            put(v[1], EdgeKind.REFERENCES)
        elif k == "ext" and (m := re.fullmatch(r"django\.conf\.settings\.([A-Z][A-Z0-9_]*)", v[1])):
            cid = "config:" + m.group(1)
            self.found.setdefault(cid, Node(id=cid, kind=NodeKind.CONFIG_KEY, name=m.group(1)))
            put(cid, EdgeKind.READS_CONFIG, {"via": "django"})
            for p in self.ask("django", m.group(1))[:3]:
                self.edge(src, f"{p}::{m.group(1)}", EdgeKind.REFERENCES, Provenance.HEURISTIC, AMBIGUOUS, path, line)

    def metaclass(self, cid: str) -> list[Value]:
        for c in self.order(cid):
            path, _, qual = c.partition("::")
            fi = self.file(path) if qual else None
            if fi is not None and (ch := fi.facts.data.get("metaclass", {}).get(qual)):
                return [v for v in self.eval(path, qual.rpartition(".")[0], tuple(ch))[0] if v[0] == "cls"]
        return []

    def link_wrapper(self, src: str, fid: str, path: str, line: int, extra) -> None:
        """Calling a decorated function runs what the decorator returned. Usually that calls the function."""
        for x in self.wrapped(fid):
            if x[0] == "func" and x[1] != fid:
                self.edge(src, x[1], EdgeKind.CALLS, Provenance.HEURISTIC, AMBIGUOUS, path, line, {"via": "decorator"})
            elif x[0] == "inst":
                for m in self.class_member(x[1], "__call__", "inst", len(x) == 2)[0]:
                    if m[0] == "func":
                        self.edge(src, m[1], EdgeKind.CALLS, Provenance.HEURISTIC, AMBIGUOUS, path, line, {"via": "decorator"})

    def wrapped(self, fid: str) -> list:
        return self.cached(("wrapper", fid), lambda: self.wrapper(fid), [])

    def wrapper(self, fid: str) -> list:
        path, qual = fid.split("::", 1)
        fi = self.file(path)
        out: list = []
        for ch in fi.facts.data.get("wrapped", {}).get(qual, []) if fi is not None else []:
            self.merge(out, self.eval(path, qual.rpartition(".")[0], (*ch, "()"))[0])
        return out

    # ------------------------------------------------------------------ config, tables

    def config_nodes(self) -> list[Edge]:
        """Repository-wide nodes: tables, packages, configuration keys. Cheap, so never cached."""
        self.out = {}
        tables: dict[str, dict] = {}
        early: dict[str, list] = defaultdict(list)  # changes met before the table was created
        spare: dict[str, dict] = {}
        for path, f in self.migration_order():
            aside = bool(TEST_DIR.search(path)) or is_test_path(path)
            if aside and f.language != "sql" or path.endswith(".down.sql"):
                continue
            for op in f.data.get("sql", []):
                self.apply_sql(spare if aside else tables, early, path, op)
        for name, t in spare.items():
            tables.setdefault(name, t)
        for name, t in tables.items():
            self.nodes["table:" + name] = Node(
                id="table:" + name, kind=NodeKind.DB_MODEL, name=name, path=t["path"], qualname=name, language="sql", fields=t["cols"],
                start_line=t["ln"], end_line=t["end"], sig_hash=digest("table", sorted(t["cols"].items())),
                attrs={"table": name, "defined_in": t["files"], **({"ambiguous_schema": True} if t["open"] else {})},
            )  # fmt: skip
        for name, t in tables.items():
            for p in t["files"]:
                self.edge(p, "table:" + name, EdgeKind.CONTAINS if p == t["path"] else EdgeKind.USES_MODEL, Provenance.AST, 1.0, p, t["ln"])
            for r in t["refs"]:
                if "table:" + r in self.nodes:
                    self.edge("table:" + name, "table:" + r, EdgeKind.REFERENCES, Provenance.AST, 1.0, t["path"], t["ln"],
                              {"via": "foreign_key"})  # fmt: skip
        for path, f in self.files.items():
            for g in f.globals:
                n = self.nodes.get(g["id"])
                if n is None:
                    n = self.nodes[g["id"]] = Node(**g)
                if g["kind"] == "package" and g.get("value"):
                    n.value = n.value or g["value"]
                    n.attrs.setdefault("versions", {})[path] = g["value"]
                    n.body_hash = digest(sorted(n.attrs["versions"].items()))
        for path, f in self.files.items():
            for _, dst, _, line, attrs in f.links:
                if dst.startswith("config:"):
                    self.config_node(dst, path, line, attrs)
                elif dst.startswith("table:") and dst not in self.nodes and attrs.get("via") == "orm":
                    t = dst[6:]
                    self.nodes[dst] = Node(id=dst, kind=NodeKind.DB_MODEL, name=t, path=path, qualname=t, start_line=line, end_line=line,
                                           language="sql", attrs={"table": t, "source": "orm"})  # fmt: skip
        return self.finish()

    def link_declared(self, path: str, f: Facts) -> None:
        """Edges the analyzer stated outright, and entry points."""
        for scope, dst, kind, line, attrs in f.links:
            if dst.startswith("::"):
                if dst[2:] not in self.index[path].syms:
                    continue
                dst = path + dst
            elif not self.ask("node", dst):
                continue
            self.edge(self.src(path, scope), dst, EdgeKind(kind), Provenance.AST, 1.0, path, line, dict(attrs))
        for q, target, line in f.data.get("entry_points", []):
            mod, _, attr = target.partition(":")
            mods, cert = self.ask("mod", posixpath.dirname(path), mod, 0, "python")
            vals, cert = self.steps(mods, cert, tuple("." + a for a in attr.split(".")))
            for v in vals:
                if v[0] in ("func", "cls", "var"):
                    self.edge(f"{path}::{q}", v[1], EdgeKind.REFERENCES, Provenance.RESOLVER if cert else Provenance.HEURISTIC,
                              RESOLVED if cert else AMBIGUOUS, path, line)  # fmt: skip

    def config_node(self, cid: str, path: str, line: int, attrs: dict) -> None:
        n = self.nodes.get(cid)
        if n is None:
            n = self.nodes[cid] = Node(id=cid, kind=NodeKind.CONFIG_KEY, name=cid[7:])
        if attrs.get("declares"):
            decl = n.attrs.setdefault("declared_in", [])
            if path not in decl:
                decl.append(path)
        elif "default" in attrs:
            defaults = n.attrs.setdefault("defaults", [])
            if attrs["default"] not in defaults:
                defaults.append(attrs["default"])
            n.value = " | ".join(str(d) for d in sorted(defaults))
            n.body_hash = digest(n.value)
        if attrs.get("required"):
            n.attrs["required"] = True

    def migration_order(self) -> list[tuple[str, Facts]]:
        """Path order, the way numbered migrations run. Alembic files are named at random and form a chain instead."""
        files = [(p, f) for p, f in self.files.items() if f.data.get("sql")]
        down = {r["revision"]: r.get("down_revision") for _, f in files if (r := f.data.get("revision")) and r.get("revision")}

        def depth(rev: str | None) -> int:
            n, seen = 0, set()
            while rev in down and rev not in seen:
                seen.add(rev)
                rev, n = down[rev], n + 1
            return n

        return sorted(files, key=lambda x: (depth((x[1].data.get("revision") or {}).get("revision")), x[0]))

    def apply_sql(self, tables: dict, early: dict, path: str, op: dict) -> None:
        """Replay one schema statement."""
        name = op["t"]
        if op["op"] == "create":
            old = tables.get(name)
            if old is None:
                tables[name] = {"cols": dict(op["cols"]), "path": path, "ln": op["ln"], "end": op["end"], "refs": op["refs"], "files": [path],
                                "open": bool(op.get("open")), "created": dict(op["cols"])}  # fmt: skip
                for p, o in early.pop(name, []):
                    self.apply_sql(tables, early, p, o)
            elif sorted(old["created"]) != sorted(op["cols"]) and sorted(old["cols"]) != sorted(op["cols"]):
                old["open"] = True  # two different definitions: which one applies is not known
            return
        if op["op"] == "droptable":
            tables.pop(name, None)
            return
        t = tables.get(name)
        if t is None:
            early[name].append((path, op))
            return
        if path not in t["files"]:
            t["files"].append(path)
        if op["op"] == "renametable":
            tables[op["to_name"]] = tables.pop(name)
        elif op["op"] == "add":
            t["cols"].setdefault(op["col"], op["def"])
        elif op["op"] == "drop":
            t["cols"].pop(op["col"], None)
        elif op["op"] == "rename":
            m = re.match(r"to\s+[\"`]?(\w+)", op["def"], re.I)
            if m and op["col"] in t["cols"]:
                t["cols"][m.group(1).lower()] = t["cols"].pop(op["col"])
        elif op["col"] in t["cols"]:
            t["cols"][op["col"]] += " -> " + op["def"]

    # ------------------------------------------------------------------ endpoints

    def router_id(self, path: str, scope: str, chain: list) -> str | None:
        vals, _ = self.eval(path, scope if not scope.startswith("\0") else "", tuple(chain))
        for v in vals:
            if v[0] == "var":
                return v[1]
            if v[0] == "mod":  # app.use("/x", require("./routes"))
                for name in ("=", "default"):
                    for x in self.exported(v[1], name)[0]:
                        if x[0] == "var":
                            return x[1]
        return None

    def resolve_http(self, path: str) -> tuple[list, list, list]:
        """Cell with the parts of routing that need name resolution."""
        f = self.index[path].facts
        mounts = [(self.router_id(path, m["s"], m["c"]), self.router_id(path, m["s"], m["r"]), m["p"]) for m in f.mounts]
        endpoints = []
        for e in f.endpoints:
            rid = self.router_id(path, e["s"], e["r"]) if e["r"] else None
            handlers, cert = [self.src(path, e["s"])], True
            if e["h"] is not None:
                vals, cert = self.eval(path, e["s"], tuple(e["h"]))
                handlers = [v[1] for v in vals if v[0] in ("func", "cls")] or handlers
            endpoints.append((rid, handlers, cert))
        requests = []
        for r in f.requests:
            # A test client is bound to an application in this repository. Any other host is an assumption.
            vals = self.eval(path, r["s"], tuple(r["r"]))[0]
            flat = [x for v in vals for x in (self.held(v)[0] if v[0] in ("var", "field", "prop") else [v])]
            requests.append(any(x[0] == "ext" and re.search(r"TestClient|test_client|^supertest|APIClient|django\.test", x[1]) for x in flat))
        return mounts, endpoints, requests

    def link_endpoints(self) -> list[Edge]:
        http = {p: self.cell("http", p, self.resolve_http) for p, f in self.files.items() if f.mounts or f.endpoints or f.requests}
        self.out = {}
        mounts: dict[str, list[tuple[str | None, str]]] = defaultdict(list)
        for m, _, _ in http.values():
            for child, parent, prefix in m:
                if child and "router" in self.nodes[child].attrs and (parent, prefix) not in mounts[child]:
                    mounts[child].append((parent, prefix))

        def prefixes(rid: str | None, depth: int = 0) -> list[str]:
            if rid is None or depth > 6:
                return [""]
            own = self.nodes[rid].attrs.get("router") or ""
            return [a + p + own for parent, p in mounts.get(rid, []) for a in prefixes(parent, depth + 1)] or [own]

        found: list[tuple[str, str, str]] = []  # method, path template, id
        for path, f in self.files.items():
            for e, (rid, handlers, cert) in zip(f.endpoints, http[path][1] if path in http else ()):
                for pre in prefixes(rid):
                    for method in e["m"]:
                        self.endpoint(method, pre + e["p"], path, e["ln"], handlers, cert, e.get("response_model"), found)
            self.next_routes(path, found)
        for path, (_, _, local) in http.items():
            for r, bound in zip(self.files[path].requests, local):
                self.link_request(path, r, found, bound)
        for (s, d, k), v in list(self.out.items()):
            if k == EdgeKind.REQUESTS and self.nodes[s].kind == NodeKind.TEST:
                self.edge(s, d, EdgeKind.TESTS, v[0], v[1], self.nodes[s].path, v[3]["lines"][0])
        return self.finish()

    @staticmethod
    def template(p: str) -> str:
        p = re.sub(r"<(?:\w+:)?(\w+)>", r"{\1}", p)  # Flask
        p = re.sub(r":(\w+)(\([^)]*\))?\??", r"{\1}", p) if "{" not in p else re.sub(r"\{(\w+):\w+\}", r"{\1}", p)
        p = re.sub(r"/{2,}", "/", "/" + p.strip())
        return p.rstrip("/") or "/"

    def endpoint(self, method: str, raw: str, path: str, line: int, handlers: list[str], cert: bool, model: str | None, found: list) -> None:
        tpl = self.template(raw)
        eid = f"endpoint:{method} {tpl}"
        sigs = [self.nodes[h].sig_hash for h in handlers]
        if eid not in self.nodes:
            h = self.nodes[handlers[0]]
            self.nodes[eid] = Node(
                id=eid, kind=NodeKind.ENDPOINT, name=f"{method} {tpl}", path=path, qualname=f"{method} {tpl}", language=self.files[path].language,
                start_line=line, end_line=line, signature=h.signature if h.kind != NodeKind.FILE else None,
                sig_hash=digest("endpoint", method, tpl, sigs, model), attrs={"handler": handlers[0], **({"response_model": model} if model else {})},
            )  # fmt: skip
            found.append((method, tpl, eid))
        for h in handlers:
            self.edge(h, eid, EdgeKind.HANDLES, Provenance.AST if cert else Provenance.HEURISTIC, 1.0 if cert else AMBIGUOUS, path, line)

    def next_routes(self, path: str, found: list) -> None:
        """Next.js app router: the file path is the URL."""
        m = re.search(r"(?:^|/)app/(?:(.*)/)?route\.[jt]sx?$", path)
        if not m:
            return
        segs = [re.sub(r"\[+(?:\.\.\.)?(\w+)\]+", r"{\1}", s) for s in (m.group(1) or "").split("/") if not re.fullmatch(r"\(.*\)|", s)]
        for verb in ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"):
            s = self.index[path].syms.get(verb)
            if s is not None and verb in self.index[path].exports:
                self.endpoint(verb, "/" + "/".join(segs), path, s["start_line"], [f"{path}::{verb}"], True, None, found)

    def link_request(self, path: str, r: dict, found: list, local: bool) -> None:
        url = re.sub(r"^https?://[^/]*", "", r["p"])
        url = re.sub(r"^\{\}(?=/)", "", url).split("?")[0].split("#")[0].rstrip("/") or "/"
        want = url.split("/")
        best: list[str] = []
        top = -1
        for method, tpl, eid in found:
            if method not in (r["m"], HTTP_ANY):
                continue
            have = tpl.split("/")
            if len(have) != len(want):
                continue
            score = 0
            for a, b in zip(have, want):
                if a == b:
                    score += 2
                elif a.startswith("{"):
                    score += 1
                elif "{}" not in b:
                    break
            else:
                if score > top:
                    best, top = [eid], score
                elif score == top:
                    best.append(eid)
        if not best:
            return
        sure = local and len(best) == 1
        for eid in best[:3]:
            self.edge(self.src(path, r["s"]), eid, EdgeKind.REQUESTS, Provenance.RESOLVER if sure else Provenance.HEURISTIC,
                      RESOLVED if sure else 0.55 / len(best[:3]), path, r["ln"], {"url": r["p"]})  # fmt: skip

    # ------------------------------------------------------------------ tests

    def link_tests(self, path: str) -> None:
        skip = (NodeKind.TEST, NodeKind.FILE, NodeKind.DIRECTORY, NodeKind.PACKAGE, NodeKind.CONFIG_KEY)
        kinds = (EdgeKind.CALLS, EdgeKind.REFERENCES, EdgeKind.USES_MODEL)
        if not self.index[path].test:
            return
        for (s, d, k), v in list(self.out.items()):
            if k in kinds and self.nodes[s].kind == NodeKind.TEST and d in self.nodes and self.nodes[d].kind not in skip:
                if not is_test_path(self.nodes[d].path):
                    line = int(v[2].rpartition(":")[2])
                    self.edge(s, d, EdgeKind.TESTS, v[0], v[1], self.nodes[s].path, line)
