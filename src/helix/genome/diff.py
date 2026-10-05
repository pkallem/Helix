"""Semantic comparison of two snapshots.

``breaking`` is True or False only where the interface alone decides it. A changed default, value,
type or body may or may not matter to a caller, so those are None.

No silent change. A changed file always leaves an entry. The analyzers describe a change by comparing
canonical trees; ``Differ.net`` then compares the plain token streams, which are built without that
canonical form, and reports whatever differs there and was not described ("not classified").
"""

from __future__ import annotations

import re
from collections import defaultdict
from difflib import SequenceMatcher
from itertools import combinations
from typing import Callable

from ..core.models import ChangeKind, EdgeKind, Node, NodeKind, Param, SemanticDiff, Signature, Snapshot, SymbolChange
from .analyzers.base import Facts, similarity

FactsOf = Callable[[Snapshot, str], Facts | None]
CODE = (NodeKind.FUNCTION, NodeKind.CLASS, NodeKind.METHOD, NodeKind.VARIABLE, NodeKind.TYPE, NodeKind.DB_MODEL, NodeKind.TEST)
THRESHOLD = 0.62
# Snapshot.errors that mean "symbols may be missing from this file", unlike a mere encoding problem
UNREADABLE = ("syntax error", "not analysed", "analyzer ", "content is not")
VALUES = (NodeKind.VARIABLE, NodeKind.CONFIG_KEY, NodeKind.PACKAGE, NodeKind.BUILD_TARGET)


def render_signature(n: Node) -> str:
    s = n.signature or Signature()
    parts, star = [], False
    for i, p in enumerate(s.params):
        if p.kind == "vararg":
            star = True
        if p.kind == "keyword" and not star:
            parts.append("*")
            star = True
        text = {"vararg": "*", "kwarg": "**"}.get(p.kind, "") + p.name
        if p.annotation:
            text += f": {p.annotation}"
        if p.default is not None:
            text += f" = {p.default}"
        parts.append(text)
        if p.kind == "positional_only" and (i + 1 == len(s.params) or s.params[i + 1].kind != "positional_only"):
            parts.append("/")
    ret = f" -> {s.returns}" if s.returns else ""
    if s.raises:
        ret += f" raises {', '.join(sorted(s.raises))}"
    return f"{'async ' if s.is_async else ''}{n.name}({', '.join(parts)}){ret}"


def render(n: Node) -> str:
    if n.signature is not None and n.kind != NodeKind.ENDPOINT:
        return render_signature(n)
    if n.fields:
        return "{" + ", ".join(f"{k}: {v}" if v else k for k, v in n.fields.items()) + "}"
    if n.value is not None:
        return n.value
    return n.attrs.get("expr") or n.name


def _own(sig: Signature, n: Node) -> list[Param]:
    ps = sig.params
    if n.language == "python" and n.kind in (NodeKind.METHOD, NodeKind.TEST) and "." in n.qualname and not n.attrs.get("staticmethod"):
        return ps[1:] if ps and ps[0].kind in ("positional", "positional_only") else ps
    return ps


def bind(ps: list[Param], count: int, names: tuple[str, ...]) -> dict | None:
    """Python's argument binding: argument (index or keyword) -> parameter, or None if the call fails."""
    pos = [p for p in ps if p.kind in ("positional", "positional_only")]
    out: dict = {}
    for i in range(count):
        if i < len(pos):
            out[i] = pos[i].name
        elif any(p.kind == "vararg" for p in ps):
            out[i] = "*"
        else:
            return None
    by_name = {p.name for p in ps if p.kind in ("positional", "keyword")}
    for k in names:
        if k in by_name:
            if k in out.values():
                return None
            out[k] = k
        elif any(p.kind == "kwarg" for p in ps):
            out[k] = "**"
        else:
            return None
    return out if all(p.name in out.values() for p in ps if p.required and p.kind not in ("vararg", "kwarg")) else None


def misbound(pa: list[Param], pb: list[Param]) -> tuple[bool | None, str] | None:
    """Try calls that the old signature accepts on the new one. The rules in compare_signatures name the
    usual cases; this is the check behind the claim that nothing breaks."""
    pos_a = [p for p in pa if p.kind in ("positional", "positional_only")]
    only = {i for i, (p, q) in enumerate(zip(pos_a, [p for p in pb if p.kind in ("positional", "positional_only")]))
            if p.kind == "positional_only"}  # fmt: skip
    need = [p.name for p in pa if p.required and p.kind in ("positional", "keyword")]
    free = list(dict.fromkeys(p.name for p in [*pa, *pb] if p.kind not in ("vararg", "kwarg")))[:10] + ["\0other"]
    changed = None
    for count in range(len(pos_a) + 3):
        given = {p.name for p in pos_a[:count]}
        base = tuple(n for n in need if n not in given)
        for size in range(3):
            for extra in combinations([n for n in free if n not in base], size):
                old = bind(pa, count, base + extra)
                if old is None:
                    continue
                new = bind(pb, count, base + extra)
                call = ", ".join(["_"] * count + [f"{n}=_" for n in base + extra if n[0] != "\0"])
                if new is None:
                    return True, f"the call f({call}) is no longer accepted"
                diff = [k for k in old if old[k] != new[k] and k not in only]
                if diff and changed is None:
                    where = f"argument {diff[0] + 1}" if isinstance(diff[0], int) else f"keyword {diff[0]}"
                    changed = None, f"in a call f({call}), {where} now binds to {new[diff[0]]}"
    return changed


def compare_signatures(a: Node, b: Node) -> tuple[bool | None, str]:
    """(breaking, reasons). The strongest verdict wins: True, then None, then False."""
    sa, sb = a.signature or Signature(), b.signature or Signature()
    pa, pb = _own(sa, a), _own(sb, b)
    hard: list[str] = []
    soft: list[str] = []
    fine: list[str] = []
    old, new = {p.name: p for p in pa}, {p.name: p for p in pb}
    pos_a = [p for p in pa if p.kind in ("positional", "positional_only")]
    pos_b = [p for p in pb if p.kind in ("positional", "positional_only")]
    if a.language in ("javascript", "typescript"):  # arguments bind by position only, names are free
        if len(pos_a) > len(pos_b) and not any(p.kind == "vararg" for p in pb):
            gone = [p.name for p in pos_a if p.name not in new] or [p.name for p in pos_a[len(pos_b) :]]
            hard.append("removed parameter " + ", ".join(gone))
        shared = [p.name for p in pos_a if p.name in new], [p.name for p in pos_b if p.name in old]
        if shared[0] != shared[1]:
            hard.append("positional order changed")
        for i, p in enumerate(pos_b):
            q = pos_a[i] if i < len(pos_a) else None
            if q is None:
                # JavaScript drops surplus arguments, so list.map(f) may already pass one that p now receives
                (hard if p.required else soft).append(f"{'required' if p.required else 'optional'} parameter {p.name} added")
            elif p.name != q.name and (p.name[:1] in "{[" or q.name[:1] in "{["):
                soft.append(f"destructured parameter changed from {q.name} to {p.name}")
            elif p.name not in old and q.name in new:
                hard.append(f"parameter {p.name} inserted before {q.name}")
            elif p.required and not q.required:
                hard.append(f"parameter {p.name} became required")
            elif p.name != q.name and q.name not in new:
                (fine if p.annotation == q.annotation else soft).append(f"parameter {q.name} renamed to {p.name}")
        old = {q.name if q.name in new else p.name: q for q, p in zip(pos_a, pos_b)}
    else:
        for i, p in enumerate(pa):
            if p.name in new:
                continue
            if p.kind == "positional_only" and i < len(pos_b) and pos_b[i].kind == "positional_only":
                fine.append(f"positional-only parameter {p.name} renamed")
            else:
                hard.append(f"removed parameter {p.name}")
        for p in pb:
            if p.name not in old and not (p.kind == "positional_only" and p in pos_b and pos_b.index(p) < len(pos_a)):
                (hard if p.required else fine).append(f"{'required' if p.required else 'optional'} parameter {p.name} added")
        names_a = [p.name for p in pos_a]
        names_b = [p.name for p in pos_b]
        kept = [n for n in names_a if n in names_b]
        if kept != [n for n in names_b if n in names_a]:
            hard.append("positional order changed")
        elif any(names_a.index(n) != names_b.index(n) for n in kept) and not any(h.startswith("removed") for h in hard):
            hard.append("positional order changed: a parameter was inserted before existing ones")
        for name, p in new.items():
            q = old.get(name)
            if q is None or q.kind == p.kind:
                continue
            if (q.kind, p.kind) not in (("positional_only", "positional"), ("keyword", "positional")):
                hard.append(f"parameter {name} became {p.kind.replace('_', '-')}")
            else:
                fine.append(f"parameter {name} accepts more call forms")
        for name, p in new.items():
            q = old.get(name)
            if q is not None and p.required and not q.required and p.kind not in ("vararg", "kwarg"):
                hard.append(f"parameter {name} became required")
    for name, p in new.items():
        q = old.get(name)
        if q is None:
            continue
        if q.default is not None and p.default is not None and q.default != p.default:
            soft.append(f"default of {name} changed from {q.default} to {p.default}")
        elif q.required and not p.required:
            fine.append(f"parameter {name} became optional")
        if q.annotation != p.annotation:
            soft.append(f"type of {name} changed from {q.annotation} to {p.annotation}")
    if sa.returns != sb.returns:
        soft.append(f"return type changed from {sa.returns} to {sb.returns}")
    if sa.is_async != sb.is_async:
        hard.append("became async" if sb.is_async else "is no longer async")
    if bool(a.attrs.get("hidden")) != bool(b.attrs.get("hidden")):
        (hard if b.attrs.get("hidden") else fine).append("became private" if b.attrs.get("hidden") else "is no longer private")
    for flag in ("property", "staticmethod", "classmethod", "contextmanager"):
        if bool(a.attrs.get(flag)) != bool(b.attrs.get(flag)):
            hard.append(f"{'became' if b.attrs.get(flag) else 'is no longer'} a {flag}")
    if not hard and a.language not in ("javascript", "typescript") and (worse := misbound(pa, pb)):
        (hard if worse[0] else soft).append(worse[1])
    if hard:
        return True, "; ".join(hard + soft)
    if soft:
        return None, "; ".join(soft + fine)
    return (False, "; ".join(fine)) if fine else (None, "interface details changed")


def compare_raises(a: Node, b: Node) -> str:
    """Direct raise statements only. An exception passed through from a callee is not visible here."""
    ra, rb = (set((n.signature or Signature()).raises) for n in (a, b))
    said = (("now raises", rb - ra), ("no longer raises", ra - rb))
    return " and ".join(f"{verb} {', '.join(sorted(names))}" for verb, names in said if names)


def compare_fields(a: Node, b: Node) -> tuple[bool | None, str]:
    fa = {k.rstrip("?"): (v, k.endswith("?")) for k, v in a.fields.items()}
    fb = {k.rstrip("?"): (v, k.endswith("?")) for k, v in b.fields.items()}
    hard = [f"removed {k}" for k in fa if k not in fb]
    soft: list[str] = []
    fine: list[str] = []
    da, db = a.attrs.get("defaults", {}), b.attrs.get("defaults", {})
    by_position = b.attrs.get("dataclass") and not any("kw_only=True" in d for d in b.attrs.get("decorators", []))
    constructs = b.attrs.get("dataclass") or b.attrs.get("pydantic")
    if a.attrs.get("bases", []) != b.attrs.get("bases", []):
        soft.append(f"bases changed from {a.attrs.get('bases', [])} to {b.attrs.get('bases', [])}")
    for k, (t, opt) in fb.items():
        if k not in fa:
            if constructs and k not in db:
                hard.append(f"required field {k} added")
            elif b.attrs.get("form") in ("interface", "alias") and not opt:
                hard.append(f"required member {k} added")
            elif b.kind == NodeKind.DB_MODEL and "not null" in t.lower() and "default" not in t.lower():
                hard.append(f"NOT NULL column {k} added without a default")
            elif b.attrs.get("enum"):
                soft.append(f"added {k}, which code that handles every member does not know")
            else:
                fine.append(f"added {k}")
            continue
        t0, opt0 = fa[k]
        if t0 != t:
            soft.append(f"{k} changed from {t0 or 'untyped'} to {t or 'untyped'}")
        if opt != opt0:
            soft.append(f"{k} became {'optional' if opt else 'required'}")
        if da.get(k) != db.get(k):
            if k in da and k not in db and constructs:
                hard.append(f"field {k} lost its default")
            elif k in da and k in db:
                soft.append(f"default of {k} changed from {da[k]} to {db[k]}")
            elif constructs:
                fine.append(f"field {k} gained a default")
    if constructs and not hard:
        ka, kb = [k for k in fa if k in fb], [k for k in fb if k in fa]
        if ka != kb and by_position:
            hard.append("field order changed, so positional construction changed")
        elif by_position and list(fb)[: len(fa)] != list(fa):
            hard.append("a field was inserted before existing ones, so positional construction changed")
    if hard:
        return True, "; ".join(hard + soft)
    if soft:
        return None, "; ".join(soft + fine)
    return (False, "; ".join(fine)) if fine else (None, "declaration details changed")


class Differ:
    def __init__(self, base: Snapshot, head: Snapshot, facts: FactsOf):
        self.base, self.head, self.facts_of = base, head, facts
        self.out: list[SymbolChange] = []
        self.known: dict[tuple[bool, str], Facts | None] = {}
        self.table: dict[tuple[bool, str], dict[str, dict]] = {}
        self.pairs: dict[str, str] = {}  # id in base -> id in head, for whatever was renamed or moved
        self._users: dict[bool, dict[str, set[str]]] = {}

    # ---------------------------------------------------------------- the two sides

    def facts(self, head: bool, path: str) -> Facts | None:
        key = (head, path)
        if key not in self.known:
            f = self.known[key] = self.facts_of(self.head if head else self.base, path)
            self.table[key] = {s["qualname"]: s for s in f.symbols} if f else {}
        return self.known[key]

    def symbol(self, head: bool, n: Node) -> dict:
        self.facts(head, n.path)
        return self.table[head, n.path].get(n.qualname, {})

    def users(self, head: bool) -> dict[str, set[str]]:
        """Symbol -> what refers to it."""
        if head not in self._users:
            out = self._users[head] = defaultdict(set)
            for e in (self.head if head else self.base).edges:
                if e.kind != EdgeKind.CONTAINS:
                    out[e.dst].add(e.src)
        return self._users[head]

    def inherited(self, head: bool, n: Node) -> str | None:
        """The member of a base class that n overrides."""
        snap = self.head if head else self.base
        if n.kind != NodeKind.METHOD or n.name in ("__init__", "constructor"):
            return None
        if not hasattr(self, "_bases"):
            self._bases = {}
        if head not in self._bases:
            table = self._bases[head] = defaultdict(list)
            for e in snap.edges:
                if e.kind == EdgeKind.INHERITS:
                    table[e.src].append(e.dst)
        todo, seen = [n.id.rpartition(".")[0]], set()
        while todo:
            for b in self._bases[head].get(todo.pop(0), []):
                if b not in seen:
                    seen.add(b)
                    todo.append(b)
                    if f"{b}.{n.name}" in snap.nodes:
                        return f"{b}.{n.name}"
        return None

    def unreadable(self, head: bool, path: str) -> str:
        why = (self.head if head else self.base).errors.get(path, "")
        return why if why.startswith(UNREADABLE) else ""

    def run(self) -> SemanticDiff:
        a, b = self.base.nodes, self.head.nodes
        hidden = (NodeKind.DIRECTORY,)
        removed = {i: n for i, n in a.items() if i not in b and n.kind not in hidden}
        added = {i: n for i, n in b.items() if i not in a and n.kind not in hidden}
        # Code that the parser could not see is not code that was deleted.
        lost: dict[str, list[str]] = defaultdict(list)
        for i, n in list(removed.items()):
            if n.path in b and i != n.path and n.kind in CODE and self.unreadable(True, n.path):
                lost[n.path].append(n.qualname)
                del removed[i]
        pairs = self.match(removed, added)
        self.pairs = {old: new for old, new, _ in pairs}
        for old, new, conf in pairs:
            self.moved(removed.pop(old), added.pop(new), conf)
        for n in removed.values():
            breaking, detail = self.removal_breaks(n), ""
            if below := self.inherited(False, n):
                breaking, detail = None, f"calls now reach {below}, if that still exists"
            self.add(ChangeKind.REMOVED, n, None, breaking, before=render(n), detail=detail)
        for path, names in lost.items():
            more = f" and {len(names) - 12} more" if len(names) > 12 else ""
            self.add(ChangeKind.BODY, a[path], b[path], None, conf=0.5,
                     detail=f"{self.unreadable(True, path)}; not found in what could be read, which does not mean "
                            f"deleted: {', '.join(sorted(names)[:12])}{more}")  # fmt: skip
        for n in added.values():
            breaking, detail = False, ""
            if below := self.inherited(True, n):
                breaking, detail = None, f"overrides {below}, so calls on this class now run other code"
            elif n.path in a and self.unreadable(False, n.path):
                breaking, detail = None, f"may have existed before: {self.unreadable(False, n.path)} in the base version"
            if n.kind == NodeKind.CONFIG_KEY and n.attrs.get("required"):
                breaking, detail = None, "read without a default, so it must be set at run time"
            self.add(ChangeKind.ADDED, n, None, breaking, after=render(n), detail=detail)
        for i, n in a.items():
            if i in b and n.kind not in hidden:
                self.compare(n, b[i], 1.0)
        for path in sorted(p for p, n in a.items() if n.kind == NodeKind.FILE):
            other = self.pairs.get(path, path)
            if other in b and self.base.file_hashes.get(path) != self.head.file_hashes.get(other):
                self.names(path, other)
                self.net(path, other)
        rank = {True: 0, None: 1, False: 2}
        self.out.sort(key=lambda c: (rank[c.breaking], c.symbol_id, c.kind.value))
        ha, hb = self.base.file_hashes, self.head.file_hashes
        files = sorted(p for p in {*ha, *hb} if ha.get(p) != hb.get(p))
        return SemanticDiff(base=self.base.ref, head=self.head.ref, changes=self.out, files=files)

    def add(self, kind: ChangeKind, n: Node, new: Node | None, breaking: bool | None, before=None, after=None, detail="", conf=1.0) -> None:
        self.out.append(SymbolChange(kind=kind, symbol_id=n.id, new_symbol_id=new.id if new is not None and new.id != n.id else None,
                                     node_kind=n.kind, before=before, after=after, breaking=breaking, detail=detail, confidence=round(conf, 3)))  # fmt: skip

    @staticmethod
    def removal_breaks(n: Node) -> bool | None:
        if n.kind in (NodeKind.TEST, NodeKind.CONFIG_KEY):
            return False
        if n.kind in (NodeKind.FILE, NodeKind.PACKAGE, NodeKind.BUILD_TARGET):
            return None
        return True if n.is_public else None  # a private symbol may still be used inside the repository

    # ---------------------------------------------------------------- imports, exports, leftovers

    def note(self, a: Node, b: Node, why: str) -> None:
        """A behaviour change of an existing symbol whose own text may be unchanged."""
        kind = ChangeKind.VALUE if a.kind in VALUES else ChangeKind.BODY
        for c in self.out:
            if c.symbol_id == a.id and c.kind == kind:
                c.detail = "; ".join(x for x in (c.detail, why) if x)
                return
        self.add(kind, a, b, None, detail=why)

    def names(self, pa: str, pb: str) -> None:
        """Compare what names mean in a file: re-pointed imports, lost re-exports."""
        a, b = self.base.nodes[pa], self.head.nodes[pb]
        old, new = a.attrs.get("bindings", {}), b.attrs.get("bindings", {})
        fa, fb = self.facts(False, pa), self.facts(True, pb)
        if fa is None or fb is None or self.unreadable(True, pb):
            return
        same = lambda xs, ys: [self.pairs.get(x, x) for x in xs] == ys  # noqa: E731
        show = lambda xs: " or ".join(x.lstrip("?") for x in xs)  # noqa: E731
        for key in sorted({*old, *new}):
            scope, _, name = key.rpartition("|")
            was, now = old.get(key), new.get(key)
            if was and now and same(was, now):
                continue
            if scope == "export":
                self.export(a, b, name, was, now)
                continue
            if not name:  # loaded for its side effects
                continue
            if was and now:
                why = f"{name} now refers to {show(now)} instead of {show(was)}"
                self.note(a, b, why)
            else:
                # Losing or gaining an import only matters to code that kept using the name.
                why = f"{name} is {'no longer imported from ' + show(was) if was else 'now imported from ' + show(now)}"
            for q in sorted(self.uses(fa, scope, name) & self.uses(fb, scope, name)) if name != "*" else ():
                x, y = self.base.nodes.get(f"{pa}::{q}"), self.head.nodes.get(f"{pb}::{q}")
                if x is not None and y is not None:
                    self.note(x, y, why)
            if name == "*":
                self.note(a, b, why.replace("* is", "everything is", 1))
            elif was and not now and not scope and fa.language == "python":
                self.lost_import(a, b, name, was)
            elif not was or not now:
                here = fb if now else fa
                came_from_here = now and any(self.pairs.get(f"{pa}::{name}") == x for x in now)
                if not self.uses(here, scope, name) and not scope and not came_from_here:
                    self.note(a, b, why)
        if fa.language == "python":
            sa, sb = ({"|".join((i["m"], str(i["l"]))) for i in f.imports if not i["a"]} for f in (fa, fb))
            for gone, verb in ((sa - sb, "no longer loads"), (sb - sa, "now loads")):
                if gone:
                    self.note(a, b, f"{verb} {', '.join(sorted(x.split('|')[0] for x in gone))}")
        else:
            sa, sb = ({i["m"] for i in f.imports if i["n"] is None and not i["a"]} for f in (fa, fb))
            for gone, verb in ((sa - sb, "no longer loads"), (sb - sa, "now loads")):
                if gone:
                    self.note(a, b, f"{verb} {', '.join(sorted(gone))}")

    @staticmethod
    def uses(f: Facts, scope: str, name: str) -> set[str]:
        """Symbols of a file ("" for module level) that refer to an imported name."""
        out = set()
        shadows = {i["s"] for i in f.imports if i["a"] == name and i["s"] != scope}
        for src, _, chain, _, _, look in f.refs:
            if chain[0] != name and not (chain[0][0] == ":" and re.search(rf"(?<![\w.]){re.escape(name)}(?!\w)", chain[0])):
                continue
            s = look
            while s and s != scope and s not in shadows and name not in f.locals.get(s, {}):
                s = s.rpartition(".")[0]
            if s == scope:
                out.add(src)
        return out

    def export(self, a: Node, b: Node, name: str, was: list[str] | None, now: list[str] | None) -> None:
        label = {"*": "everything", "=": "the module value"}.get(name, name)
        if was and now:
            self.add(ChangeKind.SIGNATURE, a, b, None, was[0], now[0], f"export {label} now refers to {now[0]} instead of {was[0]}")
        elif was:
            if all(x in self.base.nodes and "::" in x and self.pairs.get(x, x) not in self.head.nodes for x in was):
                return  # the symbol itself is gone, which is reported
            self.add(ChangeKind.SIGNATURE, a, b, True, was[0], None, f"no longer exports {label}")
        elif now and all(x in self.base.nodes for x in now):
            self.add(ChangeKind.SIGNATURE, a, b, False, None, now[0], f"now also exports {label}")

    def lost_import(self, a: Node, b: Node, name: str, was: list[str]) -> None:
        """In Python an import is also a name that others can import from here."""
        if any(f"{a.id}::{name}" == i or f"{b.id}::{name}" == i for i in (*self.base.nodes, *self.head.nodes) if i.endswith("::" + name)):
            return  # defined here now
        if not hasattr(self, "_through"):
            self._through = defaultdict(set)
            for e in self.base.edges:
                if e.kind == EdgeKind.IMPORTS:
                    for n in e.attrs.get("names", []):
                        self._through[e.dst, n].add(e.src)
        users = sorted(self._through.get((a.id, name), ()))
        fa = self.facts(False, a.id)
        public = fa is not None and (any(e["n"] == name for e in fa.exports) or any(i["a"] == name == i["n"] and a.name == "__init__.py" for i in fa.imports))
        if users or public:
            who = f", which {users[0]} imports from here" if users else ""
            self.add(ChangeKind.SIGNATURE, a, b, True if users or public else None, was[0], None, f"no longer provides {name}{who}")

    def net(self, pa: str, pb: str) -> None:
        """Whatever changed and has no entry yet."""
        a, b = self.base.nodes[pa], self.head.nodes[pb]
        told = {i for c in self.out for i in (c.symbol_id, c.new_symbol_id) if i}
        fa, fb = self.facts(False, pa), self.facts(True, pb)
        ta, tb = (f.data.get("tokens") if f else None for f in (fa, fb))
        if ta and tb:
            for q, s in self.table[False, pa].items():
                x = f"{pa}::{q}"
                y = self.pairs.get(x, f"{pb}::{q}")
                if x in told or y in told or x not in self.base.nodes or y not in self.head.nodes:
                    continue
                if s.get("tokens") != self.symbol(True, self.head.nodes[y]).get("tokens"):
                    self.note(self.base.nodes[x], self.head.nodes[y], "changed in a way that was not classified")
                    told.add(x)
            was, now = self.order(fa, self.table[False, pa]), self.order(fb, self.table[True, pb])
            for q, x in sorted(k for k in was.keys() & now.keys() if was[k][0] != now[k][0] and was[k][1] == now[k][1]):
                one, two = (self.base.nodes[f"{pa}::{q}"], self.head.nodes[f"{pb}::{q}"]) if q else (a, b)
                self.note(one, two, f"module-level code that sets or uses {x} now runs in another order")
                told |= {one.id, two.id}
            if ta[0] != tb[0] and pa not in told:
                self.note(a, b, "module-level code changed in a way that was not classified")
                told.add(pa)
            if ta[1] != tb[1] and not any(i == pa or i.startswith((pa + "::", pb + "::")) for i in told):
                self.note(a, b, "import or export statements changed")
        elif not any(i in (pa, pb) or i.startswith((pa + "::", pb + "::")) for i in told) and (fa is None or fb is None):
            self.note(a, b, "content changed; it could not be compared")

    @staticmethod
    def order(f: Facts, table: dict[str, dict]) -> dict[tuple[str, str], tuple[int, int]]:
        """For code that runs while the module loads: (symbol, name it uses) -> how many definitions of the name
        and statements using it come before, and how many there are. Functions may stand in any order,
        "Y = X + 1" and "X = 3" may not."""
        effects: dict[str, list[int]] = {q: list(s.get("at") or [s["start_line"]]) for q, s in table.items()}
        uses = []
        for src, _, chain, line, _, look in f.refs:
            if look and (look not in table or table[look]["kind"] != "class"):
                continue
            name = f"{look}.{chain[0]}" if look and f"{look}.{chain[0]}" in table else chain[0]
            if not src:
                effects.setdefault(name, []).append(line)
            if name != src and (not src or src in table):
                uses.append((src, name, line))
        out: dict[tuple[str, str], tuple[int, int]] = {}
        for src, name, line in uses:
            at = [x for x in effects.get(name, ())]
            before, total = out.get((src, name), (0, 0))
            out[src, name] = before + sum(x < line for x in at), total + len(at)
        return out

    # ---------------------------------------------------------------- same identity

    def compare(self, a: Node, b: Node, conf: float) -> None:
        if a.kind != b.kind and {a.kind, b.kind} - {NodeKind.CLASS, NodeKind.DB_MODEL}:
            self.add(ChangeKind.SIGNATURE, a, b, None, render(a), render(b), f"{a.kind.value} became {b.kind.value}", conf)
            return
        if a.kind == NodeKind.FILE:
            if a.body_hash != b.body_hash:
                self.add(ChangeKind.BODY, a, b, None, detail="module-level code changed" if b.language else "content changed", conf=conf)
            return
        if a.kind in (NodeKind.FUNCTION, NodeKind.METHOD):
            if a.sig_hash != b.sig_hash:
                breaking, why = compare_signatures(a, b)
                self.add(ChangeKind.SIGNATURE, a, b, breaking, render(a), render(b), why, conf)
            self.visibility(a, b, conf)
        elif a.kind == NodeKind.ENDPOINT:
            if a.sig_hash != b.sig_hash:
                breaking, why = (None, "handler interface changed")
                if a.signature and b.signature:
                    breaking, why = compare_signatures(a, b)
                    why = "handler: " + why
                if a.attrs.get("response_model") != b.attrs.get("response_model"):
                    breaking, why = None, f"response model changed from {a.attrs.get('response_model')} to {b.attrs.get('response_model')}"
                self.add(ChangeKind.SIGNATURE, a, b, breaking if breaking is not False else None, detail=why, conf=conf)
            return
        elif a.kind in (NodeKind.CLASS, NodeKind.TYPE, NodeKind.DB_MODEL):
            if a.sig_hash != b.sig_hash or a.fields != b.fields:
                if a.kind == NodeKind.TYPE and not a.fields and not b.fields:
                    self.add(ChangeKind.VALUE, a, b, None, a.value, b.value, "type definition changed", conf)
                else:
                    breaking, why = compare_fields(a, b)
                    if breaking is False and b.attrs.get("dataclass") and any(
                            self.base.nodes[u].attrs.get("dataclass") for u in self.users(False).get(a.id, ()) if u in self.base.nodes):  # fmt: skip
                        breaking, why = None, why + "; a dataclass built on this one may take its arguments in another order now"
                    self.add(ChangeKind.FIELDS, a, b, breaking, render(a), render(b), why, conf)
            self.visibility(a, b, conf)
        elif a.kind == NodeKind.VARIABLE:
            self.visibility(a, b, conf)
            if a.sig_hash != b.sig_hash:
                self.add(ChangeKind.SIGNATURE, a, b, None, a.attrs.get("annotation"), b.attrs.get("annotation"), "annotation changed", conf)
        # Raising is behaviour, so it is part of body_hash and not of sig_hash. Whether a caller copes with
        # a new exception cannot be decided from the interface: breaking stays None.
        raised = compare_raises(a, b)
        if a.body_hash != b.body_hash or raised:
            if a.kind in VALUES:
                self.add(ChangeKind.VALUE, a, b, None, render(a), render(b), conf=conf)
            else:
                cx = f"complexity {a.complexity} -> {b.complexity}" if a.complexity != b.complexity else ""
                before, after = (render(a), render(b)) if raised else (None, None)
                self.add(ChangeKind.BODY, a, b, None, before, after, "; ".join(x for x in (raised, cx) if x), conf)

    def visibility(self, a: Node, b: Node, conf: float) -> None:
        """The export keyword. Python's convention is in the name, so there it cannot change alone."""
        if a.is_public == b.is_public or a.name != b.name or a.language not in ("typescript", "javascript") or b.attrs.get("hidden") or a.attrs.get("hidden"):
            return
        if "." in a.qualname:  # follows its class
            return
        said = "is no longer exported" if a.is_public else "is now exported"
        self.add(ChangeKind.SIGNATURE, a, b, a.is_public, detail=said, conf=conf)

    # ---------------------------------------------------------------- renames and moves

    def sketch(self, head: bool, n: Node) -> list[int]:
        return self.symbol(head, n).get("sketch", [])

    def score(self, a: Node, b: Node) -> float:
        if a.kind in (NodeKind.CLASS, NodeKind.DB_MODEL) and a.fields and a.fields == b.fields:
            body = 1.0
        elif a.kind == NodeKind.VARIABLE:
            body = 1.0 if a.body_hash == b.body_hash else 0.0
        else:
            body = 1.0 if a.body_hash == b.body_hash else similarity(self.sketch(False, a), self.sketch(True, b))
        if a.sig_hash == b.sig_hash:
            sig = 1.0
        else:
            na, nb = ({p.name for p in (n.signature or Signature()).params} | {f.rstrip("?") for f in n.fields} for n in (a, b))
            sig = len(na & nb) / len(na | nb) if na | nb else 0.5
        s = 0.7 * body + 0.3 * sig
        size = len(self.sketch(False, a))
        if a.name == b.name:
            return min(1.0, s + 0.1) if body >= 0.4 or sig == 1.0 and body >= 0.25 else s * 0.6
        if size < 8:
            # "= 30", "pass" and "return True" are equal by accident. What counts is whether the places that
            # used the old name use the new one, or else that the names are close.
            moved = {self.pairs.get(u, u) for u in self.users(False).get(a.id, ())} & self.users(True).get(b.id, set())
            if moved - {a.path, b.path} or moved and a.path == b.path and a.kind != NodeKind.VARIABLE:
                return s * 0.85
            if a.kind == b.kind == NodeKind.CLASS:
                ma, mb = ({i.rpartition(".")[2] for i in s.nodes if i.startswith(n.id + ".")} for s, n in ((self.base, a), (self.head, b)))
                if ma and ma == mb and any(not m.startswith("__") for m in ma):
                    return s * 0.85
            x, y = sorted((a.name.lower(), b.name.lower()), key=len)
            alike = 0.8 if len(x) >= 4 and x in y else SequenceMatcher(None, x, y, autojunk=False).ratio()
            return min(s, 0.65) * (1.0 if a.path == b.path else 0.9) if alike >= 0.75 else min(s, 0.5)
        if size < 16 and a.body_hash != b.body_hash:  # short and not even equal
            s *= 0.75
        return s

    def match(self, removed: dict[str, Node], added: dict[str, Node]) -> list[tuple[str, str, float]]:
        pairs: dict[str, tuple[str, float]] = {}
        taken: set[str] = set()

        def take(x: str, y: str, conf: float) -> None:
            pairs[x] = (y, conf)
            taken.add(y)

        # Files first: identical blobs, then the share of symbols they have in common.
        fa = [n for n in removed.values() if n.kind == NodeKind.FILE]
        fb = [n for n in added.values() if n.kind == NodeKind.FILE]
        by_blob = defaultdict(list)
        for n in fb:
            by_blob[self.head.file_hashes.get(n.id)].append(n)
        for n in fa:
            same = [m for m in by_blob.get(self.base.file_hashes.get(n.id), []) if m.id not in taken]
            if same:
                best = max(same, key=lambda m: (m.name == n.name, m.id))
                take(n.id, best.id, 1.0 if len(same) == 1 else 0.8)
        syms_a, syms_b = defaultdict(dict), defaultdict(dict)
        for src, dst in ((removed, syms_a), (added, syms_b)):
            for n in src.values():
                if n.kind in CODE:
                    dst[n.path][n.qualname] = n
        cands = []
        for x in fa:
            for y in fb:
                sa, sb = syms_a.get(x.id, {}), syms_b.get(y.id, {})
                if x.id in pairs or y.id in taken or not sa or not sb:
                    continue
                same = sum(1.0 if sa[q].body_hash == sb[q].body_hash else 0.6 for q in sa.keys() & sb.keys())
                share = same / max(len(sa), len(sb))
                if share >= 0.5:
                    cands.append((share, x.id, y.id))
        for share, x, y in sorted(cands, reverse=True):
            if x not in pairs and y not in taken:
                take(x, y, min(0.95, share))
        for x, (y, conf) in list(pairs.items()):
            for q, n in syms_a.get(x, {}).items():
                m = syms_b.get(y, {}).get(q)
                if m is not None and m.kind == n.kind:
                    take(n.id, m.id, conf)

        # Outer symbols before inner ones, so members follow the class they belong to.
        depth = lambda n: n.qualname.count(".") if n.language != "" else 0  # noqa: E731
        for level in range(0, 6):
            left = [n for n in removed.values() if n.kind in CODE and n.id not in pairs and depth(n) == level]
            right = [n for n in added.values() if n.kind in CODE and n.id not in taken and depth(n) == level]
            if not left or not right or len(left) * len(right) > 250_000:
                continue
            cands = []
            for x in left:
                px = f"{x.path}::{x.qualname.rpartition('.')[0]}"
                for y in right:
                    if x.kind != y.kind or x.name.startswith("__") and x.name != y.name:
                        continue
                    if level:  # a member stays with its class, or with the class that replaced it
                        py = f"{y.path}::{y.qualname.rpartition('.')[0]}"
                        if (pairs[px][0] if px in pairs else px) != py and not (x.name == y.name and x.body_hash == y.body_hash and len(self.sketch(False, x)) >= 6):
                            continue
                        if px in pairs and x.name == y.name:
                            cands.append((max(pairs[px][1] * 0.98, 0.9 * self.score(x, y)), x.id, y.id))
                            continue
                    s = self.score(x, y)
                    if s >= THRESHOLD:
                        cands.append((s, x.id, y.id))
            cands.sort(key=lambda c: (-c[0], c[1], c[2]))
            rivals = defaultdict(list)
            for s, x, y in cands:
                rivals[x].append(s)
                rivals[y].append(s)
            for s, x, y in cands:
                if x in pairs or y in taken:
                    continue
                # an almost equally good alternative makes this pairing a coin toss
                close = max(sum(1 for r in rivals[k] if r > s - 0.05) for k in (x, y))
                take(x, y, s if close == 1 else s * 0.7)
        return [(x, y, c) for x, (y, c) in pairs.items()]

    def moved(self, a: Node, b: Node, conf: float) -> None:
        same_file = a.path == b.path
        renamed = a.name != b.name if a.kind != NodeKind.FILE else a.path.rpartition("/")[0] == b.path.rpartition("/")[0]
        parent_a, parent_b = a.qualname.rpartition(".")[0], b.qualname.rpartition(".")[0]
        kind = ChangeKind.RENAMED if renamed or same_file else ChangeKind.MOVED
        notes = []
        if a.kind != NodeKind.FILE:
            if not renamed and parent_a != parent_b:
                notes.append(f"{parent_a or 'module'} became {parent_b or 'module'}")
            if renamed and not same_file:
                notes.append(f"also moved to {b.path}")
        breaking = self.removal_breaks(a)
        if breaking and self.still_available(a, b):
            breaking = False
            notes.append("the old location still exports it")
        self.add(kind, a, b, breaking, a.id, b.id, "; ".join(notes), conf)
        self.compare(a, b, conf)

    def still_available(self, a: Node, b: Node) -> bool:
        if a.name != b.name or a.path == b.path or "." in a.qualname:
            return False
        key = ("export|" if a.language in ("typescript", "javascript") else "|") + a.name
        return self.head.nodes[a.path].attrs.get("bindings", {}).get(key) == [b.id] if a.path in self.head.nodes else False
