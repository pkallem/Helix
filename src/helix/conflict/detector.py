"""Semantic conflicts between two concurrent changes.

Definitions used throughout
---------------------------
Every side of a comparison has a *base* snapshot and, once there is code, a *head* snapshot.

- **Write set**: symbols whose fingerprint differs between base and head, plus declared intentions that
  the head does not show yet (only while the transaction is still being worked on).
- **Read set**: what the side's *own delta* depends on: dependency edges leaving a symbol it changed, or
  edges its base did not have. Untouched code that calls a changed symbol is not a read of this side; it
  belongs to the trunk, and ``detect_against_trunk`` checks it there. Declared reads are added as given.
- **Version mismatch**: writer changed S, and the version of S in the reader's own view differs from the
  writer's. A reader that already holds the writer's version is not in conflict.
- **DETECTED**: the combination is certainly wrong by static reading: a verified, high-confidence edge
  leads to a symbol that is gone, a literal call (constructors included) that binds to the reader's version
  cannot bind to the writer's, a declared assumption is contradicted, or one side deletes what the other
  edits. A removed field that is only read stays SUSPECTED, because the object's type is inferred.
- **SUSPECTED**: everything else, with a risk score from the ranker. It is a reason to run a check, not a
  finding.

Every comparison is three-way: the reader's version against the reader's version *with the writer's edit
applied* (see ``threeway``). What one side added is never taken for something the other side removed.

An additive change (new symbol, optional parameter, extra field) produces nothing unless it breaks a call.
"""

from __future__ import annotations

import ast
import hashlib
import json
import logging
import re
import textwrap
from collections import OrderedDict, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, fields, replace
from typing import Any

from ..core.gitio import GitError
from ..core.models import (
    Assumption,
    AssumptionKind,
    ChangeKind,
    Conflict,
    ConflictKind,
    ConflictStatus,
    Edge,
    EdgeKind,
    ImpactItem,
    Node,
    NodeKind,
    Provenance,
    Signal,
    Snapshot,
    Source,
    SymbolChange,
    Transaction,
    TxState,
)
from ..genome.diff import UNREADABLE
from ..genome.linker import RESOLVED, is_test_path
from . import compat, effects, rebinding, sqltext
from .ranking import Ranker, RuleRanker
from .threeway import apply_delta, commute

log = logging.getLogger(__name__)
TRUNK = "main"  # the id that stands for the trunk in Conflict.tx_a / tx_b

DEPENDENCY = frozenset({
    EdgeKind.IMPORTS, EdgeKind.CALLS, EdgeKind.INHERITS, EdgeKind.REFERENCES, EdgeKind.USES_TYPE,
    EdgeKind.READS_CONFIG, EdgeKind.REQUESTS, EdgeKind.USES_MODEL, EdgeKind.TESTS, EdgeKind.DEPENDS_ON,
})
CONTAINERS = (NodeKind.FILE, NodeKind.DIRECTORY)
GONE = (ChangeKind.REMOVED, ChangeKind.RENAMED, ChangeKind.MOVED)
UNFINISHED = (TxState.REGISTERED, TxState.ACTIVE, TxState.NEEDS_REVISION, TxState.DEFERRED, TxState.ESCALATED)
CERTAIN = 0.95  # edge confidence needed before a break counts as statically certain


@dataclass
class DetectorConfig:
    """One switch per signal family, so an ablation is a configuration."""

    # whole subsystems
    semantic_graph: bool = True  # off: the only signal left is that both sides touch the same file
    contracts: bool = True  # off: a changed interface is just another version, assumptions are not looked at
    # single signals
    read_write: bool = True  # changed behaviour of something the other side uses directly
    transitive: bool = True  # ... or uses through unchanged code
    call_compat: bool = True  # do the actual call sites still work
    removed_symbols: bool = True
    rebinding: bool = True  # a new or removed definition sends existing uses to other code
    values: bool = True  # constants and defaults
    schema_config: bool = True  # tables, models, config keys, packages, build targets
    fields: bool = True  # members of classes and types
    assumptions: bool = True
    shared_dependents: bool = True  # common tests or callers reach both changes
    write_write: bool = True
    edit_effects: bool = True  # judge a changed body by what a caller or another edit can notice of it
    duplicate_keys: bool = True  # both sides add an entry under one number or name
    # Off: guess what a transaction without code will use from the names in its description. On the development
    # cases (dev and dev2) this found no further conflict and flagged two further compatible pairs.
    inferred_reads: bool = False
    intentions: bool = True  # early prediction from declared writes
    co_change: bool = True
    runtime_edges: bool = True
    architecture: bool = True
    # thresholds
    min_risk: float = 0.15  # below this nothing is recorded
    transitive_depth: int = 3
    impact_depth: int = 4

    @classmethod
    def without(cls, *names: str) -> DetectorConfig:
        known = {f.name for f in fields(cls) if f.type in ("bool", bool)}  # switches that are off stay off
        if set(names) - known:
            raise ValueError(f"unknown signals: {sorted(set(names) - known)}")
        return cls(**dict.fromkeys(names, False))


@dataclass
class Finding:
    signal: str
    value: float
    kind: ConflictKind
    text: str
    action: str = ""
    certain: bool = False
    doubted: bool = False  # a break by the rules, but something named in the text speaks against certainty
    caller: str | None = None
    assumption: str | None = None
    tests: list[str] = field(default_factory=list)
    at: str = ""  # path:line of the call this is about
    member: str = ""  # the field of the changed type this is about
    path: list[str] = field(default_factory=list)  # reader symbol, what lies between, changed symbol


@dataclass
class Read:
    """The reader's delta uses ``target``."""

    target: str
    caller: str
    confidence: float
    distance: int = 1
    edge: Edge | None = None  # None for a declared read
    new: bool = True  # False: the caller was edited but this use of target was already there
    inherited: bool = False  # trunk code the reader did not write at all
    guessed: str = ""  # inferred before there is code, and from what
    path: list[str] = field(default_factory=list)


class _Graph:
    """Dependency adjacency of one snapshot. An endpoint depends on its handler."""

    def __init__(self, snap: Snapshot, runtime: bool):
        self.out: dict[str, list[Edge]] = defaultdict(list)
        self.into: dict[str, list[Edge]] = defaultdict(list)
        self.keys: set[tuple[str, str, EdgeKind]] = set()
        for e in snap.edges:
            if e.provenance == Provenance.RUNTIME and not runtime:
                if "static" not in e.attrs:
                    continue
                e = e.model_copy(update={"provenance": Provenance(e.attrs["static"])})
            if e.kind == EdgeKind.HANDLES:
                e = e.model_copy(update={"src": e.dst, "dst": e.src})
            elif e.kind not in DEPENDENCY:
                continue
            self.out[e.src].append(e)
            self.into[e.dst].append(e)
            self.keys.add((e.src, e.dst, e.kind))

    def reach(self, roots: Iterable[str], depth: int, reverse: bool, floor: float = 0.2
              ) -> dict[str, tuple[float, list[str]]]:
        """Best path confidence from any root, roots excluded."""
        adj = self.into if reverse else self.out
        roots = set(roots)
        best: dict[str, tuple[float, list[str]]] = {}
        # Of two equally good paths the first one stays: a symbol goes before the file it is in, then by name.
        frontier = {r: (1.0, [r]) for r in sorted(roots, key=lambda r: ("::" not in r, r))}
        for _ in range(depth):
            nxt: dict[str, tuple[float, list[str]]] = {}
            for node, (conf, path) in frontier.items():
                for e in adj.get(node, ()):
                    other = e.src if reverse else e.dst
                    c = conf * e.confidence
                    if other in roots or c < floor or c <= best.get(other, (0.0,))[0]:
                        continue
                    best[other] = nxt[other] = (c, [*path, other])
            frontier = nxt
        return best


@dataclass(frozen=True)
class Landing:
    """What a use of a removed or renamed symbol finds in the combined code."""

    status: str  # same: the symbol, at its new place. other: something else. gone. unknown: cannot be told
    to: str = ""
    why: str = ""


@dataclass
class Side:
    id: str
    label: str
    base: Snapshot
    head: Snapshot | None
    tx: Transaction | None = None
    changes: dict[str, SymbolChange] = field(default_factory=dict)  # by base id (new id when ADDED)
    intended: dict[str, tuple[ChangeKind | None, float]] = field(default_factory=dict)
    owns_trunk: bool = False  # the reader is the trunk: unchanged callers are its own too
    seen: dict[str, Any] = field(default_factory=dict, repr=False)  # what its edits do, by symbol

    @property
    def view(self) -> Snapshot:
        return self.head or self.base

    @property
    def edited(self) -> set[str]:
        """Ids in ``view`` of code this side wrote."""
        return {c.new_symbol_id or sid for sid, c in self.changes.items() if c.kind != ChangeKind.REMOVED}

    def after(self, sid: str) -> Node | None:
        c = self.changes.get(sid)
        if self.head is None or (c and c.kind == ChangeKind.REMOVED):
            return None
        return self.head.nodes.get((c.new_symbol_id if c else None) or sid)

    def where(self, snap: Snapshot) -> str | None:
        if not snap.ref.startswith("worktree:"):
            return snap.ref
        return self.tx.worktree if self.tx else None


class ConflictDetector:
    def __init__(self, engine, store=None, machine=None, config: DetectorConfig | None = None,
                 ranker: Ranker | None = None, rules: Any | Callable[[], Any] | None = None):
        self.engine, self.store, self.machine = engine, store, machine
        self.config = config or DetectorConfig()
        if not self.config.contracts:
            self.config = replace(self.config, call_compat=False, fields=False, assumptions=False)
        self.ranker = ranker or RuleRanker()
        self._rules = rules
        self._graphs: OrderedDict[tuple, tuple[Snapshot, _Graph]] = OrderedDict()
        self._diffs: OrderedDict[tuple, tuple] = OrderedDict()
        self.notes: list[str] = []  # code that could not be analysed; it was treated as unknown
        self._texts: OrderedDict[str, list[str]] = OrderedDict()  # content of files by object id
        self._held = 0  # characters in _texts
        self._kinds: dict[tuple, tuple[str, bool]] = {}  # class_kind by object id and lines

    # ------------------------------------------------------------------ public API

    def detect(self, a: Transaction, b: Transaction, snaps: dict[str, Snapshot]) -> list[Conflict]:
        """Conflicts between two open transactions, both directions.

        ``snaps[tx.base_commit]`` is the base (computed when missing) and ``snaps[tx.id]`` the current
        state of the transaction. Without the latter only its declared intentions are used.
        ``tx_a`` of a result is the writer whose change causes the problem, ``tx_b`` the reader. For
        symmetric findings (both write a symbol, common test) the order is that of registration.
        """
        if (b.created_at, b.id) < (a.created_at, a.id):
            a, b = b, a
        sa, sb = self._side(a, snaps), self._side(b, snaps)
        groups: dict[tuple[str, str, str], list[Finding]] = defaultdict(list)
        if not self.config.semantic_graph:
            self._file_overlap(sa, sb, groups)
            return self._build(groups, sa, sb)
        self._directional(sa, sb, groups)
        self._directional(sb, sa, groups)
        self._columns(sa, sb, groups)
        self._columns(sb, sa, groups)
        self._members(sa, sb, groups)
        self._members(sb, sa, groups)
        self._symmetric(sa, sb, groups)
        self._co_change(sa, sb, groups)
        return self._build(groups, sa, sb)

    def detect_against_trunk(self, tx: Transaction, old: Snapshot, new: Snapshot,
                             snap: Snapshot | None = None, anchor: Snapshot | None = None) -> list[Conflict]:
        """``tx`` against trunk movement old -> new, and against trunk code ``tx`` did not adapt.

        ``old`` is normally the transaction's base. With old == new it still finds what the transaction
        breaks in code it left alone. ``snap`` is the transaction's state; when omitted it is taken from
        the worktree or head commit. ``anchor`` is the base the transaction started from if it has been
        rebased since: its code may still be written against that version although its tree is current.
        """
        if snap is None and tx.worktree:
            snap = self.engine.snapshot_worktree(tx.worktree, label=tx.id)
        elif snap is None and tx.head_commit:
            snap = self.engine.snapshot(tx.head_commit)
        mine = self._side(tx, {tx.id: snap} if snap else {})
        trunk = Side(TRUNK, "the trunk", old, new, changes=self._changes(old, new), owns_trunk=True)
        groups: dict[tuple[str, str, str], list[Finding]] = defaultdict(list)
        if not self.config.semantic_graph:
            self._file_overlap(trunk, mine, groups)
            return self._build(groups, trunk, mine)
        if trunk.changes:
            self._directional(trunk, mine, groups)
            self._columns(trunk, mine, groups)
            self._members(trunk, mine, groups)
            self._symmetric(trunk, mine, groups)
        self._directional(mine, trunk, groups)
        self._architecture(mine, groups)
        if anchor is not None and anchor.ref != mine.base.ref and mine.head is not None:
            self._unadapted(Side(TRUNK, "the trunk", anchor, new, changes=self._changes(anchor, new)), mine, groups)
        self._co_change(trunk, mine, groups)
        return self._build(groups, trunk, mine)

    # ------------------------------------------------------------------ preparation

    def _side(self, tx: Transaction, snaps: dict[str, Snapshot]) -> Side:
        base = snaps.get(tx.base_commit) or self.engine.snapshot(tx.base_commit)
        head = snaps.get(tx.id)
        side = Side(tx.id, f"'{tx.title}' ({tx.id})", base, head, tx)
        if head is not None:
            side.changes = self._changes(base, head)
            files = {f for f in base.file_hashes.keys() | head.file_hashes.keys()
                     if base.file_hashes.get(f) != head.file_hashes.get(f)}
            if len(files) <= 400:
                self._fetch(base, files)
                self._fetch(head, files)
        if self.config.intentions and (head is None or tx.state in UNFINISHED):
            for w in tx.intended_writes:
                node = base.nodes.get(w.symbol_id)
                if w.symbol_id in side.changes:
                    continue
                if node is not None and node.kind in CONTAINERS:
                    # "I will edit this file" says little about each symbol in it, and nothing once the
                    # edits are visible.
                    if side.changes and any(c.split("::")[0] == node.id for c in side.changes):
                        continue
                    for n in base.nodes.values():
                        if n.path == node.id and n.id != node.id and n.id not in side.changes:
                            side.intended.setdefault(n.id, (w.change, 0.4 * w.confidence))
                else:
                    kind = w.change or (None if node is not None else ChangeKind.ADDED)
                    side.intended[w.symbol_id] = (kind, w.confidence)
        return side

    def _changes(self, base: Snapshot, head: Snapshot) -> dict[str, SymbolChange]:
        if base is head or (base.ref == head.ref and not base.ref.startswith("worktree:")):
            return {}
        key = (id(base), id(head))
        if key not in self._diffs:
            out: dict[str, SymbolChange] = {}
            for c in self.engine.diff(base, head).changes:
                if c.node_kind in CONTAINERS:
                    continue
                # Several changes may describe one symbol; a disappearing id outranks the rest.
                if c.symbol_id not in out or c.kind in GONE:
                    out[c.symbol_id] = c
            self._diffs[key] = (base, head, out)  # holding the snapshots keeps their ids unique
            while len(self._diffs) > 12:
                self._diffs.popitem(last=False)
        return self._diffs[key][2]

    def _graph(self, snap: Snapshot) -> _Graph:
        key = (id(snap), len(snap.edges), self.config.runtime_edges)
        if key not in self._graphs:
            self._graphs[key] = (snap, _Graph(snap, self.config.runtime_edges))
            while len(self._graphs) > 8:
                self._graphs.popitem(last=False)
        return self._graphs[key][1]

    # ------------------------------------------------------------------ what a side reads

    def _reads(self, r: Side, targets: set[str]) -> dict[str, list[Read]]:
        out: dict[str, list[Read]] = defaultdict(list)
        g = self._graph(r.view)
        base = self._graph(r.base).keys
        mine = r.edited | {s for s in r.intended if s in r.view.nodes}
        direct: dict[tuple[str, str], Read] = {}
        for src, edges in g.out.items():
            for e in edges:
                new = (e.src, e.dst, e.kind) not in base
                if not (new or src in mine or (r.owns_trunk and e.dst in targets)):
                    continue
                read = Read(e.dst, src, e.confidence, 1, e, new=new or src not in r.base.nodes,
                            inherited=r.owns_trunk and not new and src not in mine, path=[src, e.dst])
                seen = direct.get((src, e.dst))
                # A call says more than the import or type mention that accompanies it.
                if seen is None or _rank(read) > _rank(seen):
                    direct[src, e.dst] = read
        for read in direct.values():
            out[read.target].append(read)
        if r.tx is not None:
            for d in r.tx.read_set:
                if d.source != Source.INFERRED and d.symbol_id not in out:
                    out[d.symbol_id].append(Read(d.symbol_id, "", d.confidence, path=[d.symbol_id]))
        if self.config.inferred_reads and r.head is None and r.tx is not None:
            for sid, conf, why in likely_reads(r.tx, r.base):
                if sid not in out and sid not in r.intended:
                    out[sid].append(Read(sid, "", conf, path=[sid], guessed=why))
        if self.config.transitive:
            roots = [t for t, rs in out.items() if t in r.view.nodes and any(not x.inherited and not x.guessed for x in rs)]
            far = g.reach(roots, self.config.transitive_depth - 1, reverse=False)
            for sid, (conf, path) in far.items():
                if sid not in out:
                    # the code that uses it rather than the file that imports it, and code rather than tests
                    entry = min((x for x in out[path[0]] if not x.inherited and not x.guessed), default=None, key=lambda x: (
                        x.edge is not None and x.edge.kind == EdgeKind.IMPORTS, is_test_path(x.caller.split("::")[0]),
                        -x.confidence, x.caller))
                    if entry:
                        out[sid].append(Read(sid, entry.caller, conf * entry.confidence, len(path), entry.edge,
                                             path=[entry.caller, *path] if entry.caller else path))
        return out

    # ------------------------------------------------------------------ writer -> reader

    def _unreadable(self, w: Side, r: Side, reads: dict[str, list[Read]], groups) -> None:
        """A file that became unreadable says nothing about the symbols that were in it: they are neither removed nor intact."""
        if w.head is None or not self.config.read_write:
            return
        old, new = w.base.errors, w.head.errors
        dark = {f: why for f, why in new.items() if why.startswith(UNREADABLE) and not old.get(f, "").startswith(UNREADABLE)
                and f in w.base.file_hashes and w.base.file_hashes[f] != w.head.file_hashes.get(f)}
        if not dark:
            return
        used = {sid.split("::")[0] for sid in reads if "::" in sid}
        for sid in list(reads):
            file = sid.split("::")[0]
            if file not in dark or sid == file and file in used:
                continue  # the import of a file says less than the use of what is in it
            found = groups[w.id, r.id, sid]
            for read in reads[sid]:
                if read.distance == 1 and not read.inherited and not any(f.caller == (read.caller or None) for f in found):
                    found.append(Finding(
                        "read_version_mismatch", 0.8 * read.confidence, ConflictKind.BEHAVIOR,
                        f"{w.label} left `{file}` unreadable ({dark[file]}), so what became of `{sid}` is unknown, and "
                        f"{_who(read, r)} uses it", f"Look at `{sid}` again once the file can be read.",
                        caller=read.caller or None, path=read.path if read.caller else []))

    # ------------------------------------------------------------------ uses that now reach other code

    def _exposed(self, w: Side, sid: str) -> Node | None:
        """The inherited method that uses of a removed override reach now."""
        gone = w.base.nodes.get(sid)
        if not self.config.rebinding or w.head is None or gone is None or gone.kind != NodeKind.METHOD:
            return None
        cls, _, name = sid.rpartition(".")
        if cls not in w.view.nodes or sid in w.view.nodes:
            return None
        return w.view.nodes.get(rebinding.inherited(self._graph(w.view).out, w.view.nodes, cls, name) or "")

    def _redirected(self, w: Side) -> list[tuple[str, str, Node, Node, str]]:
        """Overrides that came or went: (changed symbol, inherited method, method before, method now, what happened)."""
        if not self.config.rebinding or w.head is None:
            return []
        out = []
        for sid, c in w.changes.items():
            new = c.new_symbol_id or sid if c.kind in (ChangeKind.ADDED, ChangeKind.RENAMED, ChangeKind.MOVED) else ""
            node = w.view.nodes.get(new)
            if node is not None and node.kind == NodeKind.METHOD and new not in w.base.nodes:
                cls, _, name = new.rpartition(".")
                old = w.base.nodes.get(rebinding.inherited(self._graph(w.view).out, w.view.nodes, cls, name) or "")
                if old is not None and cls in w.base.nodes:
                    out.append((new, old.id, old, node, f"added `{new}`, which overrides `{old.id}`"))
            if c.kind in GONE and (below := self._exposed(w, sid)):
                out.append((sid, below.id, w.base.nodes[sid], below,
                            f"removed `{sid}`, so its uses now reach `{below.id}`"))
        return out

    def _redirections(self, w: Side, r: Side, redirected, reads: dict[str, list[Read]], groups) -> None:
        for sid, via, old, new, what in redirected:
            if sid in r.view.nodes and sid not in w.base.nodes:
                continue  # both sides define it: examined as two edits of one symbol
            for read in reads.get(via, ()):
                if (read.distance == 1 and read.edge is not None and read.edge.kind != EdgeKind.IMPORTS
                        and not (read.inherited and read.caller in w.changes)
                        and self._may_hold(r, read.caller, via.rpartition(".")[0], sid.rpartition(".")[0])):
                    groups[w.id, r.id, sid] += self._rebound(w, r, sid, old, new, read, what)
        self._shadowed(w, r, reads, groups)

    def _may_hold(self, r: Side, caller: str, owner: str, cls: str) -> bool:
        """Can the object on which ``caller`` calls a method of ``owner`` be a ``cls``?

        Judged by the related classes the caller names. If it names none, the receiver is unknown and can be anything.
        """
        out = self._graph(r.view).out
        named: dict[str, bool] = {}  # class -> only its constructor is called, so the object is exactly of that class
        for e in out.get(caller, ()):
            n = r.view.nodes.get(e.dst)
            if n is not None and n.kind in compat.CLASS_KINDS:
                named[e.dst] = named.get(e.dst, True) and e.kind == EdgeKind.CALLS
        named[caller.rpartition(".")[0]] = False  # self and super()
        family = {c: exact for c, exact in named.items() if c == owner or owner in rebinding.ancestors(out, c)}
        above = rebinding.ancestors(out, cls)
        return not family or any(c == cls or cls in rebinding.ancestors(out, c) or c in above and not exact
                                 for c, exact in family.items())

    def _shadowed(self, w: Side, r: Side, reads: dict[str, list[Read]], groups) -> None:
        """A new module-level definition that takes the place of an imported name the other side uses."""
        if not self.config.rebinding or w.head is None:
            return
        new = {n.id: n for sid, c in w.changes.items() if c.kind == ChangeKind.ADDED and (n := w.view.nodes.get(sid))
               and n.language == "python" and n.id == f"{n.path}::{n.name}" and n.id not in r.view.nodes}
        if not new:
            return

        before, after = self._names(w, r)
        for cid in sorted(r.edited):
            c = r.view.nodes.get(cid)
            if c is None or c.language != "python" or c.kind in (*CONTAINERS, *compat.CLASS_KINDS) or cid in w.changes:
                continue
            source = self._source(r, r.view, c)
            was = self._try(cid, {}, before.used, c.path, source)
            for written, sid in self._try(cid, {}, after.used, c.path, source).items():
                prior = was.get(written)
                if sid not in new or prior is None or prior == sid or prior in w.changes:
                    continue
                read = next((x for x in reads.get(prior, ()) if x.caller == cid and x.distance == 1), None) or Read(
                    prior, cid, RESOLVED, path=[cid, prior])
                groups[w.id, r.id, sid] += self._rebound(
                    w, r, sid, w.base.nodes.get(prior), new[sid], read,
                    f"added `{sid}`, which hides the imported `{prior}`",
                    lambda name, sid=sid, prior=prior: after.used(sid.split("::")[0], name).get(name) == prior)

    def _rebound(self, w: Side, r: Side, sid: str, old: Node | None, new: Node, read: Read, what: str,
                 original: Callable[[str], bool] | None = None) -> list[Finding]:
        """A use of ``old`` that will run ``new``: judged like an edit of ``old`` into ``new``. Never certain, because
        the class of an object and the order of imports are only known at run time."""
        cfg, who = self.config, _who(read, r)
        out: list[Finding] = []

        def add(signal, value, text, action="", certain=False, kind=None, at="", member="", doubt=""):
            out.append(Finding(signal, value * read.confidence, kind or ConflictKind.BEHAVIOR,
                               text.replace(f"{w.label} changed ", f"{w.label} {what}. This changed ", 1), action,
                               caller=read.caller or None, at=at, member=member,
                               path=[read.caller, new.id] if read.caller else []))

        effect, value, why = None, 1.0, ""
        if old is not None:
            texts = self._source(w, w.base, old), self._source(w, w.view, new)
            code = (NodeKind.FUNCTION, NodeKind.METHOD)
            callables = old.kind in code and new.kind in code
            # A property in place of a method, or a function in place of a class, is another contract whatever it does.
            alike = (callables or old.kind == new.kind) and rebinding.decorators(texts[0]) == rebinding.decorators(texts[1])
            if alike and callables:
                x, y = old.signature, new.signature
                fits = x is None or y is None or x.is_async == y.is_async and not compat.compare_signatures(x, y)
                on = original or (lambda f: f in (f"super().{new.name}", f"super.{new.name}"))
                if fits and any(self._try(sid, False, rebinding.forwards, t, new.language or "", on) for t in texts):
                    return []
                if cfg.edit_effects and old.language == new.language == "python":
                    effect = self._try(sid, None, effects.behaviour, *texts, frozenset(),
                                       {k: v[0] for k, v in self._classes(w, w.view).items()})
                if old.sig_hash != new.sig_hash and cfg.contracts:
                    self._interface(w, r, sid, old, new, read, add, False, effect)
            if old.value is not None and new.value is not None:
                if compat.same_value(old.value, new.value):
                    return []
                if cfg.values:
                    add("value_changed", 1.0, f"{w.label} changed `{sid}` from {_short(old.value)} to "
                        f"{_short(new.value)}, and {who} uses it",
                        f"Check that `{read.caller}` is still right with {_short(new.value)}.")
            elif not alike:
                value = self._strength(w, old.id, None)
            elif effect is not None:
                value, why = self._noticeable(w, r, old, read, effect)  # 0 for an equivalent body
            elif old.body_hash == new.body_hash:
                value = 0.0
        if read.inherited:  # code left alone: only interface breakage is the writer's business
            return [f for f in out if f.signal in ("call_incompatible", "async_changed")]
        if not out and value > 0 and cfg.read_write:
            traced = read.edge is not None and read.edge.provenance == Provenance.RUNTIME and "static" not in read.edge.attrs
            add("runtime_dependency" if traced else "read_version_mismatch", value,
                f"{w.label} {what}, and {who} was written against the other one{why}",
                f"Check which definition `{read.caller or sid}` should use.")
        return out

    def _directional(self, w: Side, r: Side, groups) -> None:
        redirected = self._redirected(w)
        reads = self._reads(r, w.changes.keys() | w.intended.keys() | {via for _, via, *_ in redirected})
        for sid, change in w.changes.items():
            if change.kind == ChangeKind.ADDED:
                continue
            old = r.view.nodes.get(sid) if sid not in r.changes else r.after(sid)
            old = old or r.base.nodes.get(sid) or w.base.nodes.get(sid)
            new = w.after(sid)
            if old is not None and new is not None:
                new = apply_delta(w.base.nodes.get(sid), new, old)
            if old is None or (new is not None and _same(old, new) and new.id == sid):
                continue  # the reader already has this version, or everything this edit did
            users = self._users(r, sid)
            found = groups[w.id, r.id, sid]
            for read in reads.get(sid, ()):
                if read.inherited and read.caller in w.changes:
                    continue  # the writer adapted this caller
                if read.edge is not None and read.edge.kind == EdgeKind.IMPORTS and self.config.edit_effects and any(
                        _encloses(read.caller, x.caller) for x in reads[sid] if x.caller and x.distance == 1):
                    continue  # the code that uses the imported name is examined itself
                found += self._use(w, r, change, old, new, read)
            if self.config.assumptions and r.tx is not None:
                below = self._exposed(w, sid) if change.kind in GONE else None
                kept, lost = self._kept(w, sid) if change.kind in GONE and not below else (None, not below)
                if kept is not None:  # still there under the old name: judged like any other edit of it
                    kept = kept.model_copy(update={"id": sid})
                held = self._assumptions(w, r, sid, old, below or kept or new, bool(reads.get(sid)))
                found += held if lost or kept is not None else [replace(f, certain=False) for f in held]
            for f in found:
                f.path = f.path or users
                if f.path and is_test_path(f.path[0].split("::")[0]):
                    f.path = self._users(r, sid, seen_from=f.path[0]) or f.path
        if r.tx is not None and self.config.assumptions:
            self._indirect_assumptions(w, r, groups)
        self._unreadable(w, r, reads, groups)
        self._redirections(w, r, redirected, reads, groups)
        for sid, (kind, conf) in w.intended.items():
            if kind == ChangeKind.ADDED:
                continue
            node = w.base.nodes.get(sid)
            likely = {ChangeKind.BODY: 0.5, ChangeKind.VALUE: 0.8, None: 0.6}.get(kind, 0.9)
            for a in r.tx.assumptions if r.tx and self.config.assumptions else ():
                # A body edit leaves signatures, fields and values alone.
                if a.symbol_id == sid and a.source != Source.INFERRED and (kind != ChangeKind.BODY or a.kind in (
                        AssumptionKind.BEHAVIOR, AssumptionKind.INVARIANT)):
                    groups[w.id, r.id, sid].append(Finding(
                        "assumption_at_risk", conf * a.confidence, _kind(w.base.nodes.get(sid), kind),
                        f"{w.label} intends to change `{sid}`; {r.label} assumes \"{a.statement}\"",
                        f"Settle with the other agent whether \"{a.statement}\" will hold.", assumption=a.id,
                        tests=[a.check] if a.check else []))
            for read in reads.get(sid, ()):
                if read.distance > 1 or read.inherited or node is None:
                    continue
                verb = f"intends to change ({kind.value})" if kind else "intends to change"
                groups[w.id, r.id, sid].append(Finding(
                    "intended_overlap", likely * conf * read.confidence, _kind(node, kind),
                    f"{w.label} {verb} `{sid}`, which {_who(read, r)} depends on",
                    f"Agree on the new contract of `{sid}` before relying on it.", caller=read.caller or None))

    def _users(self, r: Side, sid: str, seen_from: str | None = None) -> list[str]:
        """Path from the nearest code the reader wrote to S, for reads and assumptions that name no code.

        ``seen_from`` is a test that uses S: then only code which that test runs, and no test, is an answer.
        """
        called = None
        if seen_from is not None:
            called = self._graph(r.view).reach([seen_from], self.config.transitive_depth, reverse=False)
        elif sid in r.edited:
            return [sid, sid]
        reach = self._graph(r.view).reach([sid], self.config.transitive_depth, reverse=True)
        found = [(n.kind == NodeKind.TEST, len(path), -conf, s, path) for s, (conf, path) in reach.items()
                 if s in r.edited and (n := r.view.nodes.get(s)) and n.kind not in CONTAINERS
                 and (called is None or s in called and not is_test_path(n.path))]
        return min(found)[4][::-1] if found else []

    def _use(self, w: Side, r: Side, change: SymbolChange, old: Node, new: Node | None, read: Read,
             rebased: bool = False) -> list[Finding]:
        cfg, sid, conf = self.config, change.symbol_id, read.confidence
        who = _who(read, r)
        e = read.edge
        # Seen only in a trace: some call happened, but which call site made it is unknown.
        traced = e is not None and e.provenance == Provenance.RUNTIME and "static" not in e.attrs
        sure = e is not None and not traced and e.provenance.verified and conf >= CERTAIN
        # An edited caller whose use of S is old may be fixed by the merge if the writer fixed it too.
        sure = sure and (read.new or read.inherited or read.caller not in w.changes)
        # Both sides rewrote S: the merged S is neither version, so no call can be judged against it.
        sure = sure and sid not in r.changes
        out: list[Finding] = []

        def add(signal, value, text, action="", certain=False, kind=None, at="", member="", doubt=""):
            out.append(Finding(signal, value * conf, kind or _kind(old, change.kind),
                               text + (f" (not certain: {doubt})" if doubt else ""), action,
                               certain and sure and not doubt, bool(certain and sure and doubt), read.caller or None,
                               at=at, member=member, path=read.path if read.caller else []))

        effect = self._behaviour(w, sid, old, new) if new is not None and not read.inherited else None
        if read.distance > 1:
            # An unchanged intermediate passes the effect on. One the writer edited too is judged itself.
            adapted = len(read.path) > 1 and read.path[-2] in w.changes and cfg.edit_effects
            quiet = effect.intact if effect is not None else new is not None and self._grown(w, sid)
            if cfg.transitive and not read.inherited and new is not None and not adapted and not quiet:
                add("transitive_dependency", 0.7 ** (read.distance - 2) * self._strength(w, sid, effect),
                    f"{w.label} changed `{sid}`, reached from {who} via {' -> '.join(read.path)}",
                    f"Run the tests that cover `{read.path[0]}` with that change applied.",
                    kind=ConflictKind.BEHAVIOR)
            return out

        if new is None or new.id != sid:
            if below := self._exposed(w, sid):
                verb = "removed" if new is None else f"renamed or moved (to `{new.id}`)"
                return self._rebound(w, r, sid, old, below, read, f"{verb} `{sid}`, so its uses now reach `{below.id}`")
            if not cfg.removed_symbols:
                return out
            land = self._land(w, r, read, sid, new)
            there = w.view.nodes.get(land.to)
            if land.status == "same" and new is None and there is not None:
                return self._rebound(w, r, sid, old, there, read, f"moved `{sid}` to `{land.to}` and changed it")
            if land.status == "other":
                if there is not None:
                    return self._rebound(w, r, sid, old, there, read, f"put `{land.to}` in the place of `{sid}`")
                if cfg.read_write and not read.inherited:
                    add("read_version_mismatch", self._strength(w, sid, None),
                        f"{w.label} put `{land.to}`, which is not code of this project, in the place of `{sid}`, which "
                        f"{who} was written against", f"Check `{read.caller or sid}` against `{land.to}`.")
                return out
            if land.status != "same":
                if new is None:
                    text, fix = f"removed `{sid}`", f"Stop using `{sid}`, or ask for it to be kept."
                else:
                    text, fix = f"renamed or moved `{sid}` to `{new.id}`", f"Use `{new.id}` instead."
                add("removed_symbol_used", 1.0, f"{w.label} {text}, and {who} still uses the old one", fix, True,
                    ConflictKind.REMOVED_OR_RENAMED, doubt=land.why)
                return out

        changed = old.body_hash != new.body_hash or (not cfg.contracts and old.sig_hash != new.sig_hash)
        iface = old.sig_hash != new.sig_hash or change.kind in (ChangeKind.SIGNATURE, ChangeKind.FIELDS)
        noticed = False
        if not cfg.contracts:
            iface = False
        elif e is None:  # declared read: no call site to examine
            breaks = compat.compare_signatures(old.signature, new.signature) + compat.compare_fields(
                old.fields, new.fields)
            if breaks and cfg.read_write:
                noticed = True
                add("interface_changed", 1.0, f"{w.label} changed `{sid}`, which {who} read: {'; '.join(breaks)}",
                    f"Re-read `{sid}`; it is now `{compat.render(new)}`.")
        elif iface:
            noticed = self._interface(w, r, sid, old, new, read, add, rebased, effect)

        grown = self._grown(w, sid)
        if old.value is not None and not compat.same_value(old.value, new.value) and not grown:
            noticed = True
            if cfg.values and not read.inherited:
                add("value_changed", 1.0, f"{w.label} changed `{sid}` from {_short(old.value)} to "
                    f"{_short(new.value)}, and {who} uses it",
                    f"Check that `{read.caller or sid}` is still right with {_short(new.value)}.")
        if old.kind == NodeKind.DB_MODEL and cfg.edit_effects and not noticed and not self._names_columns(w, r, sid, read):
            noticed = True  # the statement was read, and it names none of the columns that changed
        elif old.kind in _SCHEMA and cfg.schema_config and not read.inherited and not noticed and not grown:
            noticed = True
            add("schema_or_config_changed", 1.0,
                f"{w.label} changed {old.kind.value} `{sid}` ({change.detail or 'definition'}), which {who} uses",
                f"Check the use of `{sid}` against its new definition.")

        if read.inherited:  # trunk code the writer left alone: only interface breakage is its business
            return [f for f in out if f.certain or f.doubted or f.signal in ("async_changed", "removed_field_used")]
        if changed and not noticed and not grown and sid not in r.changes:
            value, why = self._noticeable(w, r, old, read, effect)
            if value <= 0:
                pass
            elif traced:
                add("runtime_dependency", value, f"{w.label} changed the behaviour of `{sid}`, which was observed "
                    f"running under {who}{why}", f"Run the tests that cover `{read.caller}` with that change applied.")
            elif cfg.read_write:
                add("read_version_mismatch", value,
                    f"{w.label} changed the behaviour of `{sid}`, which {who} was written against{why}",
                    f"Check `{read.caller or sid}` against the new behaviour of `{sid}`.")
        return out

    def _interface(self, w: Side, r: Side, sid: str, old: Node, new: Node, read: Read, add, rebased: bool,
                   effect: effects.Behaviour | None = None) -> bool:
        """Examine the actual uses. Returns True when something was reported."""
        cfg, who, reported = self.config, _who(read, r), False
        caller = r.view.nodes.get(read.caller)
        seen = self._uses(r, old, read)

        if cfg.fields and (old.fields or new.fields):
            for text in compat.compare_fields(old.fields, new.fields):
                name = text.split("'")[1]
                touched = name in seen.attributes or name in seen.strings
                if not touched and seen.parsed:
                    continue  # the reader does not touch this member
                gone = name not in new.fields
                add("removed_field_used" if gone else "interface_changed", 1.0 if touched else 0.5,
                    f"{w.label}: {text} on `{sid}`" + (f", and {who} uses `.{name}`" if touched else
                                                      f", which {who} depends on"),
                    f"Stop using `{name}`; `{sid}` now has {', '.join(new.fields) or 'no fields'}.", member=name)
                reported = True

        if not cfg.call_compat:
            if compat.compare_signatures(old.signature, new.signature) and cfg.read_write:
                add("interface_changed", 1.0, f"{w.label} changed the signature of `{sid}`, which {who} uses")
                reported = True
            return reported
        target_old, target_new = old, new
        if old.kind in compat.CLASS_KINDS:
            before, after = w.base.nodes.get(sid), w.after(sid)
            first = self._constructor(w, w.base, before) if before else None
            if rebased:  # written against the writer's base; the reader's tree already holds the merge
                target_old, target_new = first, self._constructor(r, r.view, new)
            else:
                target_old = self._constructor(r, r.view if old.id in r.view.nodes else r.base, old)
                target_new = self._constructor(w, w.view, after) if after else None
                target_new = apply_delta(first, target_new, target_old) if first and target_new and target_old else None
        if target_old is None or target_new is None or target_old.signature is None or target_new.signature is None:
            return reported
        so, sn = target_old.signature, target_new.signature
        breaks = compat.compare_signatures(so, sn)
        exact = not (compat.opaque(so) or compat.opaque(sn))
        now = compat.render(target_new)
        for c in seen.calls:
            before, bound = compat.bind(compat.call_params(target_old, c.unbound), c)
            if before and exact:
                continue  # does not match the version the reader has: not a call to this symbol
            after, rebound = compat.bind(compat.call_params(target_new, c.unbound), c)
            at = f"{caller.path}:{c.line}" if caller else ""
            if after:
                # Too many arguments is only a type error in TypeScript; at run time it is ignored.
                strict = caller is not None and caller.language in ("python", "typescript", "tsx")
                add("call_incompatible", 1.0, f"{w.label} changed `{sid}` to `{now}`; {who} calls it as "
                    f"`{c.text}` at {at}, which {'; '.join(after)}",
                    f"Change the call at {at} to match `{now}`.", certain=exact and strict,
                    kind=ConflictKind.INTERFACE, at=at,
                    doubt=self._doubt(w, r, read, sid, new, c) if exact and strict else "")
                reported = True
                continue
            # A parameter renamed in place keeps its meaning; one that took over another's position does not.
            moved = [f"{bound[k]} -> {rebound[k]}" for k in bound if k in rebound and rebound[k] != bound[k]
                     and (rebound[k] in {p.name for p in so.params} or bound[k] in {p.name for p in sn.params})]
            if moved:
                add("argument_meaning_changed", 1.0, f"{w.label} changed `{sid}` to `{now}`; the call at {at} still "
                    f"runs but its arguments now mean something else ({', '.join(moved)})",
                    f"Reorder or name the arguments at {at}.", kind=ConflictKind.INTERFACE, at=at)
                reported = True
            if cfg.values:
                given = set(bound.values())
                olds, news = ({p.name: p.default for p in s.params if p.default is not None} for s in (so, sn))
                drift = [f"{k}: {olds[k]} -> {news[k]}" for k in olds
                         if k in news and k not in given and not compat.same_value(olds[k], news[k])]
                if drift:
                    add("default_changed", 1.0, f"{w.label} changed defaults of `{sid}` ({'; '.join(drift)}) that the "
                        f"call at {at} relies on", f"Pass the value explicitly at {at} if the old default matters.",
                        at=at)
                    reported = True
        if so.is_async != sn.is_async and (seen.calls or not seen.parsed):
            stale = [c for c in seen.calls if c.awaited != sn.is_async] or not seen.calls
            if stale:
                add("async_changed", 1.0, f"{w.label} made `{sid}` {'async' if sn.is_async else 'synchronous'}, and "
                    f"{who} calls it the other way", f"{'Await' if sn.is_async else 'Stop awaiting'} the call to `{sid}`.",
                    kind=ConflictKind.INTERFACE)
                reported = True
        if so.returns and sn.returns and so.returns != sn.returns and old.kind not in compat.CLASS_KINDS:
            used = _result(seen) if cfg.edit_effects else {"unknown"}
            matter = compat.return_effect(so.returns, sn.returns, used)
            if effect is not None and not effect.returns:
                matter *= 0.3  # the annotation was corrected; the value is the same
            if matter:
                add("return_changed", matter, f"{w.label} changed the return type of `{sid}` from {so.returns} to "
                    f"{sn.returns}, and {who} uses the result{_how(used)}", f"Handle {sn.returns} from `{sid}`.",
                    kind=ConflictKind.DATA_TYPE)
                reported = True
        if sorted(so.raises) != sorted(sn.raises) and not read.inherited:
            gained = sorted(set(sn.raises) - set(so.raises))
            lost = sorted(set(so.raises) - set(sn.raises))
            say = " and ".join(t for t in (f"now raises {', '.join(gained)}" if gained else "",
                                           f"no longer raises {', '.join(lost)}" if lost else "") if t)
            matter = _raise_matters(gained, lost, seen, effect) if cfg.edit_effects else 0.8
            if matter:
                add("interface_changed", matter, f"{w.label} changed `{sid}`: it {say}, and {who} calls it",
                    f"Check the error handling around `{sid}`.", kind=ConflictKind.API_BEHAVIOR)
                reported = True
        imports = read.edge is not None and read.edge.kind == EdgeKind.IMPORTS
        if breaks and not reported and not seen.calls and not imports:
            # Passed as a value, called through an alias, or an unreadable caller. An import alone uses
            # nothing; the code that uses the name has an edge of its own.
            add("interface_changed", 1.0 if not seen.parsed else 0.7,
                f"{w.label} changed `{sid}` to `{now}` ({'; '.join(breaks)}); {who} refers to it but no direct call "
                "could be checked", f"Check how `{read.caller}` uses `{sid}`.", kind=ConflictKind.INTERFACE)
            reported = True
        return reported

    def _uses(self, r: Side, target: Node, read: Read) -> compat.Uses:
        """What the caller's source does with ``target``."""
        caller = r.view.nodes.get(read.caller)
        if caller is None:
            return compat.Uses()
        owner = target.qualname.rpartition(".")[0].rpartition(".")[2] or None
        return self._try(caller.id, compat.Uses(), compat.uses, self._source(r, r.view, caller), caller.language or "",
                         target.name, caller.start_line or 1, _line(read.edge), owner, caller.kind == NodeKind.FILE)

    # ------------------------------------------------------------------ what an edit does

    def _behaviour(self, w: Side, sid: str, old: Node, new: Node) -> effects.Behaviour | None:
        """What a caller can notice of the writer's edit; None when that cannot be told."""
        if not self.config.edit_effects or old.language != "python":
            return None
        if not self.config.contracts and old.sig_hash != new.sig_hash:
            return None  # interfaces are not examined, so another signature is an unexplained difference
        if sid not in w.seen:
            before, after = w.base.nodes.get(sid), w.after(sid)
            out = None
            if before and after and before.kind not in compat.CLASS_KINDS:
                if "" not in w.seen:  # classes that only gained fields: a further argument for them adds nothing else
                    w.seen[""] = frozenset(
                        n.name for c in w.changes if (n := w.base.nodes.get(c)) and n.kind in compat.CLASS_KINDS
                        and (m := w.after(c)) and len(m.fields) > len(n.fields)
                        and all(m.fields.get(f) == t for f, t in n.fields.items()))
                out = self._try(sid, None, effects.behaviour, self._source(w, w.base, before),
                                self._source(w, w.view, after), w.seen[""],
                                {k: v[0] for k, v in self._classes(w, w.view).items()})
            w.seen[sid] = out
        return w.seen[sid]

    def _grown(self, w: Side, sid: str) -> bool:
        """The edit only added to a type, a table or a schema text, and all it added is optional."""
        before, after = w.base.nodes.get(sid), w.after(sid)
        if before is None or after is None or not self.config.edit_effects:
            return False
        key = "+" + sid
        if key not in w.seen:
            grown = False
            if before.kind == NodeKind.DB_MODEL and before.fields:
                x, y = before.fields, after.fields
                grown = len(y) > len(x) and all(y.get(f) == t for f, t in x.items()) and all(
                    sqltext.optional(t) for f, t in y.items() if f not in x)
            elif before.language == "python" and before.kind in compat.CLASS_KINDS:
                grown = self._try(sid, None, effects.class_extends, self._source(w, w.base, before),
                                  self._source(w, w.view, after)) is True
            elif before.value is not None and sqltext.tables(x := self._source(w, w.base, before)):
                grown = sqltext.extends(x, self._source(w, w.view, after))
            w.seen[key] = grown
        return w.seen[key]

    def _noticeable(self, w: Side, r: Side, old: Node, read: Read, effect: effects.Behaviour | None
                    ) -> tuple[float, str]:
        """How much of the edit reaches this use, in [0, 1], and what."""
        if effect is None:
            return self._strength(w, old.id, None), ""
        if effect.intact:
            return 0.0, ""
        calls = read.edge is not None and read.edge.kind in (EdgeKind.CALLS, EdgeKind.TESTS)
        seen = self._uses(r, old, read) if calls else compat.Uses()
        used = _result(seen)
        strength = self._strength(w, old.id, effect)
        differs = "its result may differ" if effect.same_kind is not False else (
            f"it now returns {effect.kinds[1]} instead of {effect.kinds[0]}")
        # None where there was none before, or none where the caller waits for it, is another contract.
        none = compat.return_effect(*(("T", "T | None") if effect.none_new else ("T | None", "T")), used) if (
            effect.none_new or effect.none_gone) else 0.0
        best = (0.0, "")
        for value, why in (
            (none, f": it {'can now' if effect.none_new else 'does no longer'} return None{_how(used)}"),
            (_raise_matters(effect.raised, effect.unraised, seen, effect) if effect.raised or effect.unraised else 0,
             f": it now raises {', '.join(effect.raised)}" if effect.raised else ": it no longer raises "
             + ", ".join(effect.unraised)),
            (strength if effect.returns and used else 0, f": {differs}{_how(used)}"),
            (0.5 if effect.grew and used & {"iterate", "compare", "unknown", "passed", "returned"} else 0,
             ": its result has more keys"),
            (0.6 if effect.effects else 0, ": it acts differently on what it is given"),
        ):
            if value > best[0]:
                best = (value, why)
        return best

    def _strength(self, w: Side, sid: str, effect: effects.Behaviour | None) -> float:
        """How likely an edit of S breaks its contract rather than its content.

        1 when the result became another kind of thing, or the writer had to rewrite code around unchanged
        calls of S: whoever did not follow is left behind. Less when the result is of the same kind and nothing
        else had to follow.
        """
        if not self.config.edit_effects:
            return 1.0
        if effect is not None and effect.same_kind is False:
            return 1.0
        if sid not in w.base.nodes or w.base.nodes[sid].language != "python":
            return 1.0
        key = "~" + sid
        if key not in w.seen:
            name = w.base.nodes[sid].name
            w.seen[key] = any(
                self._try(e.src, True, effects.adapted, self._source(w, w.base, c), self._source(w, w.view, n), name)
                for e in self._graph(w.base).into.get(sid, ()) if e.src in w.changes and e.src != sid
                and (c := w.base.nodes.get(e.src)) and c.kind not in CONTAINERS and (n := w.after(e.src)))
        if w.seen[key]:
            return 1.0
        return 0.8 if effect is None or effect.same_kind is None else 0.6

    def _classes(self, side: Side, snap: Snapshot) -> dict[str, tuple[str, bool]]:
        key = "class:" + snap.ref
        if key not in side.seen:
            found = [n for n in snap.nodes.values() if n.kind in compat.CLASS_KINDS and n.language == "python"]
            paths = list(dict.fromkeys(n.path for n in found if self._kind_key(snap, n) not in self._kinds))
            for i in range(0, len(paths), 200):  # in parts, so that they stay in memory until they are read
                self._fetch(snap, paths[i:i + 200])
                part = set(paths[i:i + 200])
                for n in found:
                    if n.path in part:
                        self._class_kind(side, snap, n)
            side.seen[key] = {n.name: self._class_kind(side, snap, n) for n in found}
        return side.seen[key]

    @staticmethod
    def _kind_key(snap: Snapshot, n: Node) -> tuple:
        return snap.file_hashes.get(n.path), n.path, n.start_line, n.end_line

    def _class_kind(self, side: Side, snap: Snapshot, n: Node) -> tuple[str, bool]:
        key = self._kind_key(snap, n)
        if key not in self._kinds or not key[0]:
            if len(self._kinds) > 500_000:
                self._kinds.clear()
            self._kinds[key] = self._try(n.id, ("", False), effects.class_kind, self._source(side, snap, n))
        return self._kinds[key]

    def _members(self, w: Side, r: Side, groups) -> None:
        """Members whose type changed, used on an object whose type the genome could not resolve.

        Matched by name, so only for names that a single class of the project has, and never as certain.
        """
        if not (self.config.fields and self.config.edit_effects) or w.head is None or r.head is None:
            return
        owners: dict[str, set[str]] = defaultdict(set)
        for n in w.base.nodes.values():
            if n.kind in compat.CLASS_KINDS:
                for f in n.fields:
                    owners[f].add(n.id)
        moved: dict[str, tuple[str, str, str]] = {}  # member -> (symbol, old type, new type)
        frozen: dict[str, str] = {}
        before: dict[tuple[str, str], set[str]] = defaultdict(set)
        after: dict[tuple[str, str], set[str]] = defaultdict(set)
        for sid in w.changes:
            x, y = w.base.nodes.get(sid), w.after(sid)
            if x is None or y is None or x.language != "python":
                continue
            if x.kind in compat.CLASS_KINDS:
                for f, t in x.fields.items():
                    if t and y.fields.get(f, t) not in (t, ""):
                        moved[f] = (sid, t, y.fields[f])
                if not self._class_kind(w, w.base, x)[1] and self._class_kind(w, w.view, y)[1]:
                    frozen |= dict.fromkeys(x.fields, sid)
            elif x.kind == NodeKind.METHOD:
                cls = sid.rpartition(".")[0]
                for side, snap, node, into in ((w, w.base, x, before), (w, w.view, y, after)):
                    names = {k: v[0] for k, v in self._classes(side, snap).items()}
                    for f, kinds in self._try(sid, {}, effects.member_kinds, self._source(side, snap, node), names).items():
                        into[cls, f] |= kinds
        for (cls, f), kinds in after.items():
            old, new = before.get((cls, f), set()) - {"", "None"}, kinds - {"", "None"}
            if old and new and not new <= old and f not in moved:
                moved[f] = (cls, "|".join(sorted(old)), "|".join(sorted(new)))
        if not moved and not frozen:
            return
        for cid in sorted(r.edited):
            c = r.view.nodes.get(cid)
            if c is None or c.kind in (*CONTAINERS, *compat.CLASS_KINDS) or c.language != "python" or cid in w.changes:
                continue
            for x in self._try(cid, [], compat.accesses, self._source(r, r.view, c), c.start_line or 1):
                at = f"{c.path}:{x.line}"
                sid = frozen.get(x.name) if x.stored else moved.get(x.name, ("",))[0]
                if not sid or len(owners[x.name] - {sid}) or (x.own and not cid.startswith(sid + ".")):
                    continue
                if x.stored:
                    groups[w.id, r.id, sid].append(Finding(
                        "interface_changed", 1.0, ConflictKind.DATA_TYPE,
                        f"{w.label} made `{sid}` immutable, and `{cid}` in {r.label} assigns `.{x.name}` at {at}",
                        f"Build a new `{sid.rpartition('::')[2]}` instead of assigning at {at}.", caller=cid, at=at,
                        path=[cid, sid]))
                    continue
                _, old, new = moved[x.name]
                matter = compat.return_effect(old, new, x.result)
                if matter and not any(f.caller == cid and f.member == x.name for f in groups.get((w.id, r.id, sid), ())):
                    groups[w.id, r.id, sid].append(Finding(
                        "interface_changed", 0.8 * matter, ConflictKind.DATA_TYPE,
                        f"{w.label}: `.{x.name}` of `{sid}` changed from {old} to {new}, and `{cid}` in {r.label} uses "
                        f"a `.{x.name}` at {at}{_how(x.result)}; matched by name, the object's type is not known",
                        f"Check `.{x.name}` at {at} against {new}.", caller=cid, at=at,
                        path=[cid, sid]))

    # ------------------------------------------------------------------ where a removed or renamed symbol went

    def _links(self, snap: Snapshot, file: str) -> set[str]:
        """Project files a file imports."""
        return {e.dst.split("::")[0] for e in self._graph(snap).out.get(file, ()) if e.kind == EdgeKind.IMPORTS}

    def _text(self, side: Side, snap: Snapshot) -> Callable[[str], str]:
        return lambda f: self._source(side, snap, n) if (n := snap.nodes.get(f)) is not None else ""

    def _names(self, w: Side, r: Side) -> tuple[rebinding.Names, rebinding.Names]:
        """What module-level names mean in the reader's code, and in both changes together."""
        key = f"names:{w.id}:{w.base.ref}:{w.view.ref}"
        if key not in r.seen:
            hw, hr = ((s.base.file_hashes, s.view.file_hashes) for s in (w, r))

            def changed(f: str) -> tuple[bool, bool]:
                return hw[0].get(f) != hw[1].get(f), hr[0].get(f) != hr[1].get(f)

            def exists(f: str) -> bool:
                a, b = changed(f)
                return not (a and f not in hw[1] or b and f not in hr[1]) and (f in hw[1] or f in hr[1])

            def links(f: str) -> tuple[set[str], set[str]]:
                here, lost = set(), set()
                for x in self._links(w.view, f) | self._links(r.view, f):
                    stem = rebinding.module_path(x)
                    y = next((y for y in (x, f"{stem}.py", f"{stem}/__init__.py") if exists(y)), None)
                    (here if y else lost).add(y or x)
                return here, lost

            before = rebinding.Names(self._text(r, r.view), lambda f: self._links(r.view, f))
            r.seen[key] = before, rebinding.Merged(
                rebinding.Names(self._text(w, w.base), lambda f: self._links(w.base, f)),
                rebinding.Names(self._text(w, w.view), lambda f: self._links(w.view, f)),
                before, changed, lambda f: links(f)[0], lambda f: links(f)[1])
        return r.seen[key]

    def _written(self, w: Side, r: Side, caller: Node, owner: str) -> set[str]:
        """The names by which a piece of Python code refers to ``owner``."""
        key = f"written:{w.id}:{caller.id}"
        if key not in r.seen:
            before = self._names(w, r)[0]
            found = self._try(caller.id, {}, before.used, caller.path, self._source(r, r.view, caller))
            if caller.kind == NodeKind.FILE:
                found = {b[1]: to for b in before.file(caller.path)[0] if (to := before.resolve(caller.path, b[1]))} | found
            r.seen[key] = found
        return {name for name, to in r.seen[key].items() if to == owner}

    def _reached(self, w: Side, r: Side, caller: Node, names: set[str]) -> tuple[set[str | None], bool]:
        """What the names mean in the combined code, and whether a module on the way can have names nobody sees."""
        after = self._names(w, r)[1]
        after.trail = set()
        found = self._try(caller.id, {}, after.used, caller.path, self._source(r, r.view, caller), names)
        if caller.kind == NodeKind.FILE:
            found = {n: to for n in names if (to := after.resolve(caller.path, n))} | found
        return {found.get(n) for n in names}, any(after.open(f) for f in set(after.trail) - {caller.path})

    def _land(self, w: Side, r: Side, read: Read, sid: str, new: Node | None) -> Landing:
        """What the reader's use of ``sid`` finds now. Members are reached through an object, so only code that names
        their class depends on the module the class is in."""
        if "::" not in sid:
            return Landing("unknown", why="it can also be defined outside the code")
        file, _, qual = sid.partition("::")
        top, _, tail = qual.partition(".")
        owner = f"{file}::{top}"
        if not tail:
            return self._land_name(w, r, read, owner, new.id if new else None) or Landing(
                "unknown", why="how the code gets to it could not be followed")
        if owner in w.view.nodes:
            return self._member(w, sid.rpartition(".")[0], sid.rpartition(".")[2])
        moved = self._moved(w, owner, new, tail)
        named = self._land_name(w, r, read, owner, moved)
        if named is not None and named.status != "same":
            return named if named.status != "other" else Landing("unknown", why=f"`{top}` is now `{named.to}`")
        if moved is None:
            kept, lost = self._kept(w, owner)
            return Landing("gone") if lost else Landing("unknown", why=f"`{file}` still has the name `{top}`")
        return self._there(w, moved, tail)

    def _moved(self, w: Side, owner: str, new: Node | None, tail: str) -> str | None:
        if new is not None and new.id.endswith("." + tail):
            return new.id[:-len(tail) - 1]
        c = w.changes.get(owner)
        return c.new_symbol_id if c is not None and c.kind in GONE else None

    def _there(self, w: Side, cls: str, tail: str) -> Landing:
        sid = f"{cls}.{tail}"
        return Landing("same", sid) if sid in w.view.nodes else self._member(w, *sid.rsplit(".", 1))

    def _member(self, w: Side, cls: str, name: str) -> Landing:
        """A member that its class no longer defines: gone, unless objects of the class can have it some other way."""
        node, short = w.view.nodes.get(cls), f"`{cls.partition('::')[2]}`"
        if node is None:
            return Landing("gone")
        if name.startswith("__") and name.endswith("__"):
            return Landing("unknown", why=f"{short} can have a default for it")
        for c in [cls, *rebinding.ancestors(self._graph(w.view).out, cls)]:
            n = w.view.nodes.get(c)
            if n is None:
                continue
            if name in n.fields or name in (n.attrs.get("instance_attrs") or ()):
                return Landing("unknown", why=f"{short} has an attribute of that name")
            bases = sum(e.kind == EdgeKind.INHERITS for e in self._graph(w.view).out.get(c, ()))
            why = self._try(c, "its class could not be read", rebinding.dynamic, self._source(w, w.view, n),
                            n.language or "", name, bases)
            if why:
                return Landing("unknown", why=why)
        return Landing("gone")

    def _land_name(self, w: Side, r: Side, read: Read, owner: str, moved: str | None) -> Landing | None:
        """For something defined at the top of a module. None: the reader does not write its name."""
        file, _, top = owner.partition("::")
        caller, old = r.view.nodes.get(read.caller), w.base.nodes.get(owner)
        if caller is None or old is None:
            return None
        if caller.language != "python" or old.language != "python":
            return self._land_edges(w, r, caller, owner, moved)
        names = self._written(w, r, caller, owner)
        if not names:
            return None
        found, unseen = self._reached(w, r, caller, names)
        if moved is not None and found == {moved}:
            return Landing("same", moved)
        if None not in found:
            return Landing("other", min(x for x in found if x))
        if unseen:
            return Landing("unknown", why="a module on the way can have names that are not visible")
        if moved and _same_layout(file, moved.split("::")[0]) and top == moved.partition("::")[2]:
            return Landing("unknown", why="the file moved, and its import path may be the same")
        roots = {n.split(".")[0] for n in names}
        texts = (self._text(r, r.view)(caller.path), self._source(r, r.view, caller))
        if any(self._try(caller.id, True, rebinding.guarded, t, roots) for t in texts):
            return Landing("unknown", why="the code is prepared for it to be missing")
        return Landing("gone")

    def _land_edges(self, w: Side, r: Side, caller: Node, owner: str, moved: str | None) -> Landing | None:
        """The same by the links of the graph, for languages whose names are not resolved here."""
        out = self._graph(r.view).out
        if not any(e.dst == owner for e in out.get(caller.id, ())):
            return None
        return self._offered(w, owner, moved, {caller.path, *self._links(r.view, caller.path)})

    def _offered(self, w: Side, owner: str, moved: str | None, files: Iterable[str] = ()) -> Landing:
        file, _, top = owner.partition("::")
        if moved is not None and moved.partition("::")[2] == top:
            home = moved.split("::")[0]
            if rebinding.module_path(home) == rebinding.module_path(file):
                return Landing("same", moved)
            for f in {file, *files}:
                for e in w.view.edges if f == file or f in w.view.nodes else ():
                    if e.src == f and e.kind in (EdgeKind.IMPORTS, EdgeKind.EXPORTS):
                        if e.dst == moved:
                            return Landing("same", moved)
                        if e.dst == home and "*" in (e.attrs.get("names") or ()):
                            return Landing("unknown", why=f"`{f}` passes on everything of `{home}`")
            if _same_layout(file, home):
                return Landing("unknown", why="the file moved, and its import path may be the same")
        text = self._text(w, w.view)(file)
        if re.search(rf"\b{re.escape(top)}\b|\bexport\s*\*", text):
            return Landing("unknown", why=f"`{file}` still has the name `{top}` or passes on names of other modules")
        return Landing("gone")

    def _kept(self, w: Side, sid: str) -> tuple[Node | None, bool]:
        """For whoever uses the old module: (the symbol if it is still offered there, whether it is certainly gone)."""
        file, _, qual = sid.partition("::")
        top, _, tail = qual.partition(".")
        owner, new, old = f"{file}::{top}", w.after(sid), w.base.nodes.get(sid)
        if not top or old is None:
            return None, False
        if tail and owner in w.view.nodes:
            return None, self._member(w, *sid.rsplit(".", 1)).status == "gone"
        moved = self._moved(w, owner, new, tail) if tail else new.id if new else None
        if old.language == "python":
            if "names" not in w.seen:
                w.seen["names"] = rebinding.Names(self._text(w, w.view), lambda f: self._links(w.view, f))
            names = w.seen["names"]
            stem = rebinding.module_path(file)
            home = next((f for f in (file, f"{stem}.py", f"{stem}/__init__.py") if f in w.view.nodes), file)
            to = self._try(owner, None, names.resolve, home, top)
            land = Landing("same", moved) if to and to == moved else Landing(
                "unknown" if to or self._try(home, True, names.open, home) or moved and _same_layout(
                    file, moved.split("::")[0]) else "gone")
        else:
            land = self._offered(w, owner, moved)
        if land.status == "same" and tail:
            land = self._there(w, moved, tail)
        return w.view.nodes.get(land.to) if land.status == "same" else None, land.status == "gone"

    def _doubt(self, w: Side, r: Side, read: Read, sid: str, new: Node, call: compat.CallSite) -> str:
        """Why a call that does not fit the new signature may still be right."""
        if (call.handled | call.expected) & {"TypeError", "*"}:
            return "the code around the call is prepared for the error"
        if new.attrs.get("alternatives"):
            return f"`{sid}` is defined in several branches"
        caller, node = r.view.nodes.get(read.caller), w.view.nodes.get(sid)
        if node is not None and node.kind in compat.CLASS_KINDS:
            why = self._try(sid, "its class could not be read", rebinding.made_otherwise, self._source(w, w.view, node))
            if why:
                return why
        owner = sid.partition(".")[0] if "::" not in sid else sid.partition("::")[0] + "::" + sid.partition(
            "::")[2].partition(".")[0]
        if caller is not None and caller.language == "python" and (names := self._written(w, r, caller, owner)):
            found, _ = self._reached(w, r, caller, names)
            if found != {owner}:
                return f"in the combined code the name leads to {' or '.join(sorted(f'`{x}`' if x else 'nothing' for x in found))}"
        return ""

    # ------------------------------------------------------------------ reading source

    def _try(self, what: str, unknown: Any, fn: Callable, *args) -> Any:
        """``fn(*args)``. Code it cannot cope with is noted and gives ``unknown``, and the analysis goes on."""
        try:
            return fn(*args)
        except Exception as e:  # any construct of any repository can get here
            note = f"{what}: {fn.__name__} failed with {type(e).__name__}: {e}"
            if note not in self.notes and len(self.notes) < 1000:
                self.notes.append(note)
                log.warning("not analysed, treated as unknown: %s", note)
            return unknown

    def _fetch(self, snap: Snapshot, paths: Iterable[str]) -> None:
        """Read files of a commit in one go."""
        git = getattr(self.engine, "git", None)
        want = {h for p in paths if (h := snap.file_hashes.get(p)) and h not in self._texts}
        if git is None or snap.ref.startswith("worktree:") or not want:
            return
        try:
            blobs = git.read_blobs(sorted(want))
        except (GitError, OSError, ValueError, IndexError):
            return  # each file is then read by itself
        for sha, data in blobs.items():
            self._texts[sha] = data.decode("utf-8", "replace").split("\n")
            self._held += len(data)
        while self._held > 64_000_000 and len(self._texts) > len(blobs):
            self._held -= sum(map(len, lines := self._texts.popitem(last=False)[1])) + len(lines) - 1

    def _lines(self, snap: Snapshot, path: str) -> list[str] | None:
        sha = snap.file_hashes.get(path)
        if not sha or snap.ref.startswith("worktree:"):
            return None
        if sha not in self._texts:
            self._fetch(snap, [path])
        else:
            self._texts.move_to_end(sha)
        return self._texts.get(sha)

    def _constructor(self, side: Side, snap: Snapshot, cls: Node) -> Node | None:
        return self._try(cls.id, None, compat.constructor, cls, snap.nodes.get(f"{cls.id}.__init__") or
                         snap.nodes.get(f"{cls.id}.constructor"), self._source(side, snap, cls))

    def _source(self, side: Side, snap: Snapshot, node: Node) -> str:
        where = side.where(snap)
        if not where or not node.path or node.kind == NodeKind.DIRECTORY:
            return ""
        if where == snap.ref and (lines := self._lines(snap, node.path)) is not None:
            return "\n".join(lines if node.kind == NodeKind.FILE else lines[max(node.start_line - 1, 0):node.end_line])
        try:
            return self.engine.source(where, node) or ""
        except (OSError, KeyError, ValueError, GitError):
            return ""  # the file moved on since the snapshot; callers treat this as "cannot tell"

    def _unadapted(self, w: Side, r: Side, groups) -> None:
        """After a rebase: code of ``r`` that fits the version it was written against and not today's."""
        reads = self._reads(r, set(w.changes))
        for sid, change in w.changes.items():
            old, new = w.base.nodes.get(sid), w.after(sid)
            if change.kind == ChangeKind.ADDED or old is None or groups.get((w.id, r.id, sid)):
                continue
            if new is not None and new.id == sid:
                # Its tree holds the trunk's version by now, possibly with additions of its own.
                new = r.view.nodes.get(sid) or new
                found = [f for read in reads.get(sid, ()) if read.distance == 1 and read.edge
                         for f in self._use(w, r, change, old, new, read, rebased=True)
                         if f.certain or f.doubted or f.signal in ("async_changed", "removed_field_used")]
            elif self.config.removed_symbols:
                # The edge vanished with the symbol, so look for the name in the code of this side.
                found = []
                for cid in sorted(r.edited):
                    c = r.view.nodes.get(cid)
                    if c is None or any(r.view.nodes[e.dst].name == old.name for e in self._graph(r.view).out[cid]
                                        if e.dst in r.view.nodes):
                        continue  # the name resolves to something that exists
                    use = self._try(cid, compat.Uses(), compat.uses, self._source(r, r.view, c), c.language or "",
                                    old.name, c.start_line or 1)
                    if use.calls:
                        now = f"renamed or moved to `{new.id}`" if new else "removed"
                        found.append(Finding(
                            "removed_symbol_used", 0.8, ConflictKind.REMOVED_OR_RENAMED,
                            f"`{sid}` was {now} on the trunk, and `{cid}` in {r.label} still calls `{old.name}` at "
                            f"{c.path}:{use.calls[0].line}", f"Use `{new.id}` instead." if new else
                            f"Stop using `{sid}`.", caller=cid))
            else:
                continue
            groups[w.id, r.id, sid] += found

    # ------------------------------------------------------------------ columns in SQL text

    def _schema_edit(self, w: Side) -> tuple[dict, dict]:
        """(table, column) that the writer removed or renamed, and required ones it added -> the edited symbol."""
        gone: dict[tuple[str, str], str] = {}
        needed: dict[tuple[str, str], str] = {}
        added: set[tuple[str, str]] = set()
        for sid, c in w.changes.items():
            before, after = w.base.nodes.get(sid), w.after(sid)
            node = after or before
            if node is None or c.node_kind == NodeKind.TEST:
                continue
            if node.kind == NodeKind.DB_MODEL:
                name = (node.attrs.get("table") or node.name).rpartition(".")[2].lower()
                x, y = ({name: {f.lower(): t for f, t in n.fields.items()}} if n else {} for n in (before, after))
            elif node.language != "python":
                continue
            else:
                texts = [self._ddl(w, snap, n) if n else "" for snap, n in ((w.base, before), (w.view, after))]
                x, y = map(sqltext.tables, texts)
                (old_out, old_new), (out, new) = map(sqltext.alterations, texts)
                gone |= dict.fromkeys(out - old_out, sid)
                added |= new.keys() - old_new.keys()
                needed |= {k: sid for k, d in new.items() if k not in old_new and d and not sqltext.optional(d)}
            for t in sorted(x.keys() & y.keys()):
                gone |= {(t, col): sid for col in x[t].keys() - y[t].keys()}
                added |= {(t, col) for col in y[t].keys() - x[t].keys()}
                needed |= {(t, col): sid for col, d in y[t].items() if col not in x[t] and not sqltext.optional(d)}
        return {k: v for k, v in gone.items() if k not in added}, needed

    def _columns(self, w: Side, r: Side, groups) -> None:
        """SQL the reader wrote against columns the writer dropped, or without ones it now requires."""
        if not (self.config.schema_config and self.config.edit_effects) or w.head is None or r.head is None:
            return
        gone, needed = self._schema_edit(w)
        if not gone and not needed:
            return
        for sid in sorted(r.edited):
            node = r.view.nodes.get(sid)
            if node is None or node.kind in (*CONTAINERS, *compat.CLASS_KINDS) or node.language != "python":
                continue
            before = r.base.nodes.get(sid)
            old = {t for t, _ in self._sql(r, r.base, before)} if before else set()
            for text, line in self._sql(r, r.view, node):
                if text in old and sid in w.changes:
                    continue  # the writer rewrote this function and with it the statement
                at = f"{node.path}:{(node.start_line or 1) + line - 1}"
                for key, conf in sorted(sqltext.columns(text).items()):
                    if key in gone:
                        groups[w.id, r.id, gone[key]].append(Finding(
                            "removed_field_used", conf, ConflictKind.DB_SCHEMA,
                            f"{w.label} removed column `{key[1]}` of table `{key[0]}`, and the SQL in `{sid}` of "
                            f"{r.label} at {at} still names it", f"Change the SQL at {at} to the new columns.",
                            caller=sid, at=at, path=[sid, gone[key]]))
                put = sqltext.inserted(text)
                for (table, col), src in sorted(needed.items()):
                    if put and put[0] == table and (put[1] is None or col not in put[1]):
                        groups[w.id, r.id, src].append(Finding(
                            "schema_or_config_changed", 1.0, ConflictKind.DB_SCHEMA,
                            f"{w.label} added the required column `{col}` to table `{table}`, and the INSERT in `{sid}` "
                            f"of {r.label} at {at} does not set it", f"Set `{col}` in the INSERT at {at}.",
                            caller=sid, at=at, path=[sid, src]))

    def _names_columns(self, w: Side, r: Side, sid: str, read: Read) -> bool:
        """Does the caller use a column the writer took away or changed? True also when that cannot be told."""
        caller, before, after = r.view.nodes.get(read.caller), w.base.nodes.get(sid), w.after(sid)
        if caller is None or before is None or after is None or not before.fields or caller.language != "python":
            return True
        table = (before.attrs.get("table") or before.name).rpartition(".")[2].lower()
        mine = [t for t, _ in self._sql(r, r.view, caller) if table in t.lower()]
        moved = {f.lower() for f, t in before.fields.items() if after.fields.get(f) != t}
        return not mine or any(sqltext.everything(t, table) or any((table, c) in sqltext.columns(t) for c in moved)
                               for t in mine)

    def _sql(self, side: Side, snap: Snapshot, node: Node) -> list[tuple[str, int]]:
        try:
            return sqltext.strings(ast.parse(textwrap.dedent(self._source(side, snap, node))))
        except (SyntaxError, ValueError, RecursionError):
            return []

    def _ddl(self, side: Side, snap: Snapshot, node: Node) -> str:
        return "\n;\n".join(t for t, _ in self._sql(side, snap, node))

    # ------------------------------------------------------------------ assumptions

    def _assumptions(self, w: Side, r: Side, sid: str, old: Node, new: Node | None, has_uses: bool) -> list[Finding]:
        out = []
        for a in r.tx.assumptions if r.tx else ():
            if a.symbol_id != sid:
                continue
            verdict = check_assumption(a, old, new)
            if verdict is None:
                continue
            violated, why = verdict
            declared = a.source != Source.INFERRED
            if not declared and has_uses:
                continue  # derived from the same dependency; the real uses were examined instead
            certain = violated and declared and a.confidence >= 0.9
            out.append(Finding(
                "assumption_violated" if violated else "assumption_at_risk", a.confidence * (1 if declared else 0.6),
                _kind(old, ChangeKind.VALUE if a.kind == AssumptionKind.VALUE else ChangeKind.BODY),
                f"{w.label} {why}; {r.label} {'assumes' if declared else 'was derived to assume'} \"{a.statement}\"",
                f"Drop or update the assumption \"{a.statement}\" and the code that relies on it.",
                certain, assumption=a.id, tests=[a.check] if a.check else []))
        return out

    def _indirect_assumptions(self, w: Side, r: Side, groups) -> None:
        """A behavioural assumption about S can fail because something S depends on changed."""
        for a in r.tx.assumptions if r.tx else ():
            if a.kind not in (AssumptionKind.BEHAVIOR, AssumptionKind.INVARIANT) or a.source == Source.INFERRED:
                continue
            if a.symbol_id in w.changes or a.symbol_id not in w.view.nodes:
                continue
            below = self._graph(w.view).reach([a.symbol_id], 2, reverse=False)
            for sid, change in w.changes.items():
                new = w.after(sid)
                if change.kind == ChangeKind.ADDED or new is None or new.id not in below:
                    continue
                if (mine := r.view.nodes.get(sid)) and _same(mine, apply_delta(w.base.nodes.get(sid), new, mine)):
                    continue
                conf, path = below[new.id]
                groups[w.id, r.id, sid].append(Finding(
                    "assumption_at_risk", conf * a.confidence, ConflictKind.BEHAVIOR,
                    f"{w.label} changed `{sid}`, which `{a.symbol_id}` depends on ({' -> '.join(path)}); {r.label} "
                    f"assumes \"{a.statement}\"", f"Check that \"{a.statement}\" still holds.",
                    assumption=a.id, tests=[a.check] if a.check else []))

    # ------------------------------------------------------------------ symmetric signals

    def _file_overlap(self, a: Side, b: Side, groups) -> None:
        """What a tool without a semantic graph can see."""

        def touched(s: Side) -> set[str]:
            planned = {i.split("::")[0] for i in s.intended}
            if s.head is None:
                return planned
            x, y = s.base.file_hashes, s.head.file_hashes
            return planned | {f for f in x.keys() | y.keys() if x.get(f) != y.get(f)}

        for f in sorted(touched(a) & touched(b)):
            if a.head and b.head and a.head.file_hashes.get(f) == b.head.file_hashes.get(f):
                continue
            groups[a.id, b.id, f].append(Finding("file_overlap", 1.0, ConflictKind.WRITE_WRITE,
                                                 f"{a.label} and {b.label} both change {f}",
                                                 f"Check that the changes to {f} fit together."))

    def _symmetric(self, a: Side, b: Side, groups) -> None:
        related = {s for (x, y, s), f in groups.items() if f}
        if self.config.write_write:
            self._write_write(a, b, groups)
        if self.config.duplicate_keys and a.head and b.head:
            self._duplicate_keys(a, b, groups)
        if self.config.shared_dependents and a.head and b.head and not related:
            self._shared_dependents(a, b, groups)
        if self.config.architecture and a.head and b.head:
            self._import_cycles(a, b, groups)

    def _write_write(self, a: Side, b: Side, groups) -> None:
        for sid in (set(a.changes) | set(a.intended)) & (set(b.changes) | set(b.intended)):
            ca, cb = a.changes.get(sid), b.changes.get(sid)
            if ca and cb and (x := a.after(sid)) and (y := b.after(sid)) and commute(a.base.nodes.get(sid), x, y):
                continue
            node = a.base.nodes.get(sid) or a.after(sid) or b.after(sid)
            if ca is None or cb is None:
                (ka, fa), (kb, fb) = ((c.kind, 1.0) if c else s.intended[sid] for c, s in ((ca, a), (cb, b)))
                if ka == kb == ChangeKind.ADDED and node is None:
                    text = f"{a.label} and {b.label} both plan to add `{sid}`"
                else:
                    text = f"{a.label} and {b.label} both change `{sid}` or plan to"
                groups[a.id, b.id, sid].append(Finding(
                    "write_write", 0.6 * fa * fb, ConflictKind.WRITE_WRITE, text,
                    f"Make your edit of `{sid}` on top of the other one.", path=[sid, sid]))
                continue
            na, nb = a.after(sid), b.after(sid)
            if na is None and nb is None or (na and nb and na.id == nb.id and _same(na, nb)):
                continue  # the same edit twice
            if na is None or nb is None:
                gone, kept = (a, b) if na is None else (b, a)
                groups[gone.id, kept.id, sid].append(Finding(
                    "write_write", 1.0, ConflictKind.REMOVED_OR_RENAMED,
                    f"{gone.label} removed `{sid}` while {kept.label} changed it",
                    f"Decide whether `{sid}` stays; otherwise move the change elsewhere.",
                    certain=self._exposed(gone, sid) is None and self._kept(gone, sid) == (None, True)))
                continue
            if na.id != nb.id and ChangeKind.ADDED not in (ca.kind, cb.kind):
                same_text = _same(na, nb)
                what = f"to `{na.id}` and `{nb.id}`"
                groups[a.id, b.id, sid].append(Finding(
                    "write_write", 0.7 if same_text else 1.0, ConflictKind.WRITE_WRITE,
                    f"{a.label} and {b.label} both change `{sid}`, {what}", f"Agree on one version of `{sid}`.",
                    path=[nb.id, na.id]))
                continue
            before = a.base.nodes.get(sid) or b.base.nodes.get(sid)
            both_iface = before is None or (na.sig_hash != before.sig_hash and nb.sig_hash != before.sig_hash)
            clash = na.sig_hash != nb.sig_hash and both_iface
            if before is not None and before.language == "python" and self.config.edit_effects and (
                    not clash or _widened(before, na, nb)):
                texts = [self._source(s, x, n) for s, x, n in ((a, a.base, before), (a, a.view, na), (b, b.view, nb))]
                if (met := effects.interaction(*texts)) is not None:
                    groups[a.id, b.id, sid].append(Finding(
                        "write_write", met[0], ConflictKind.WRITE_WRITE,
                        f"{a.label} and {b.label} both change `{sid}`: {met[1]}",
                        f"Combine both versions of `{sid}` and keep the intent of each.", path=[sid, sid]))
                    continue
            groups[a.id, b.id, sid].append(Finding(
                "write_write", 1.0 if clash else 0.8, ConflictKind.WRITE_WRITE,
                f"{a.label} and {b.label} both {'add' if before is None else 'change'} `{sid}` differently: "
                f"`{compat.render(na)}` and `{compat.render(nb)}`" if clash else
                f"{a.label} and {b.label} both {'add' if before is None else 'change'} `{sid}` differently",
                f"Combine both versions of `{sid}` and keep the intent of each.", path=[sid, sid]))

    def _claims(self, s: Side) -> dict[tuple[str, str, str], tuple[str, str]]:
        """Entries this side adds to something shared: (kind, owner, key) -> (symbol or file, how it is written)."""
        out: dict[tuple[str, str, str], tuple[str, str]] = {}
        old, new = s.base.file_hashes, s.head.file_hashes
        numbered: dict[str, set[str]] = defaultdict(set)
        for f in old:
            folder, _, name = f.rpartition("/")
            if m := _NUMBERED.match(name):
                numbered[folder].add(m[1])
        project = {n.name for n in s.view.nodes.values() if n.kind not in (*CONTAINERS, NodeKind.PACKAGE)}
        for f in new.keys():
            if new[f] == old.get(f) or is_test_path(f):
                continue
            folder, _, name = f.rpartition("/")
            if f not in old and (m := _NUMBERED.match(name)) and m[1] not in numbered[folder]:
                if len(numbered[folder]) > 1:  # the numbers of the files there are a sequence
                    out["number", folder, m[1]] = (f, f)
            node = s.view.nodes.get(f)
            if node is None or node.language != "python":
                continue
            was = s.base.nodes.get(f)
            before = self._try(was.id, {}, effects.claims, self._source(s, s.base, was)) if was else {}
            now = self._try(node.id, {}, effects.claims, self._source(s, s.view, node))
            for (registrar, key), (fn, line) in now.items():
                if (registrar, key) not in before and re.split(r"[.\[]", registrar)[0] in project:
                    sid = f"{f}::{fn}" if f"{f}::{fn}" in s.view.nodes else f
                    out["name", registrar, key] = (sid, f"{f}:{line}")
        return out

    def _duplicate_keys(self, a: Side, b: Side, groups) -> None:
        """Two additions without any edge between them that claim one key: a migration number, a registered name."""
        x, y = self._claims(a), self._claims(b)
        for kind, owner, key in sorted(x.keys() & y.keys()):
            (sa, at), (sb, bt) = x[kind, owner, key], y[kind, owner, key]
            if at.partition(":")[0] == bt.partition(":")[0]:
                continue  # one file: Git or the comparison of its symbols deals with it
            what = (f"a file number {key} to {owner or 'the top directory'}" if kind == "number"
                    else f"an entry named '{key}' with `{owner.partition('keyword(')[0]}`")
            groups[a.id, b.id, "key:" + "+".join((sa, sb))].append(Finding(
                "duplicate_key", 1.0, ConflictKind.WRITE_WRITE,
                f"{a.label} and {b.label} both add {what}, at {at} and {bt}; one may replace or hide the other",
                "Take the next free number." if kind == "number" else f"Choose another name than '{key}'.",
                path=[sb, sa]))

    def _shared_dependents(self, a: Side, b: Side, groups) -> None:
        """Common callers or tests of two otherwise unrelated behaviour changes."""

        def reached(s: Side):
            roots = {(c.new_symbol_id or sid) for sid, c in s.changes.items()
                     if c.kind not in (ChangeKind.ADDED, ChangeKind.REMOVED) and c.node_kind != NodeKind.TEST
                     and not self._harmless(s, sid)}
            return roots, self._graph(s.view).reach(roots, self.config.impact_depth, reverse=True)

        (ra, ia), (rb, ib) = reached(a), reached(b)
        if ra & rb:  # one symbol both changed: that is judged as such, and its dependents say nothing more
            return
        common = [(ia[s][0] * ib[s][0], s) for s in ia.keys() & ib.keys() - ra - rb]
        tests, callers = [], []
        for conf, s in sorted(common, key=lambda x: (-x[0], x[1])):
            n = a.view.nodes.get(s) or b.view.nodes.get(s)
            if n is not None and n.kind not in CONTAINERS:
                (tests if n.kind == NodeKind.TEST else callers).append((conf, s))
        for name, items in (("shared_test", tests), ("shared_caller", callers)):
            if not items:
                continue
            conf, top = items[0]
            x, y = ia[top][1][0], ib[top][1][0]
            more = f" and {len(items) - 1} more" if len(items) > 1 else ""
            groups[a.id, b.id, "shared:" + "+".join(sorted((x, y)))].append(Finding(
                name, conf, ConflictKind.BEHAVIOR,
                f"`{x}` changed by {a.label} and `{y}` changed by {b.label} both run under `{top}`{more}",
                f"Run `{top}` with both changes.", caller=top, tests=[s for _, s in tests[:10]], path=[y, x]))

    def _harmless(self, s: Side, sid: str) -> bool:
        old, new = s.base.nodes.get(sid), s.after(sid)
        if old is None or new is None:
            return False
        effect = self._behaviour(s, sid, old, new)
        return effect.intact if effect is not None else self._grown(s, sid)

    def _import_cycles(self, a: Side, b: Side, groups) -> None:
        def imports(s: Snapshot) -> set[tuple[str, str]]:
            return {(x, y) for e in s.edges if e.kind == EdgeKind.IMPORTS
                    for x, y in [(e.src.split("::")[0], e.dst.split("::")[0])] if x != y and y in s.nodes}

        na, nb = (imports(s.head) - imports(s.base) for s in (a, b))
        if not na or not nb:
            return
        adj: dict[str, set[str]] = defaultdict(set)
        for x, y in imports(a.head) | imports(b.head):
            adj[x].add(y)

        def path(src: str, dst: str) -> list[str] | None:
            seen, todo = {src}, [[src]]
            while todo:
                p = todo.pop(0)
                if p[-1] == dst:
                    return p
                for n in sorted(adj[p[-1]] - seen):
                    seen.add(n)
                    todo.append([*p, n])
            return None

        for x, y in sorted(na):
            p = path(y, x)
            # both new imports must be part of it, otherwise one side made the cycle alone
            if p and set(zip(p, p[1:], strict=False)) & (nb - na):
                groups[a.id, b.id, "cycle:" + "+".join(sorted(set(p)))].append(Finding(
                    "import_cycle", 1.0, ConflictKind.ARCHITECTURE,
                    f"{a.label} adds the import {x} -> {y} and {b.label} closes it into a cycle: {' -> '.join([x, *p])}",
                    "Break the cycle by moving the shared code or importing inside a function."))
                return

    def _architecture(self, tx: Side, groups) -> None:
        rules = self._rules() if callable(self._rules) else self._rules
        if not self.config.architecture or not rules or tx.head is None:
            return
        before = {v.key for v in rules.check(tx.base)}
        for v in rules.check(tx.head):
            if v.key not in before:
                groups[tx.id, TRUNK, f"rule:{v.key}"].append(Finding(
                    "architecture", v.confidence, ConflictKind.ARCHITECTURE,
                    f"{tx.label} breaks an architecture rule: {v.message}",
                    f"Remove the dependency of {v.src_path} on {v.dst_path}, or change the rule."))

    def _co_change(self, a: Side, b: Side, groups) -> None:
        """Corroboration only: files that usually change together. Never enough to report on its own."""
        if not self.config.co_change or self.machine is None or not any(groups.values()):
            return
        fa, fb = ({s.split("::")[0] for s in (*x.changes, *x.intended)} for x in (a, b))
        try:
            edges = self.machine.co_change()
        except GitError:
            return
        best = max((e for e in edges if e.src in fa and e.dst in fb and e.src != e.dst), key=lambda e: e.confidence,
                   default=None)
        if best is None:
            return
        for found in groups.values():
            if found:
                found.append(Finding("co_change", best.confidence, found[0].kind,
                                     f"{best.src} and {best.dst} usually change together ({best.evidence})"))

    # ------------------------------------------------------------------ assembling

    def _build(self, groups: dict[tuple[str, str, str], list[Finding]], *sides: Side) -> list[Conflict]:
        by_id = {s.id: s for s in sides}
        out = []
        groups = _most_specific(groups)
        for (wid, rid, root), found in groups.items():
            if not found:
                continue
            found.sort(key=lambda f: (-f.certain, -self.ranker.weight(f.signal) * f.value, f.text))
            signals: dict[str, Signal] = {}
            for f in found:
                if f.signal not in signals:
                    signals[f.signal] = Signal(name=f.signal, value=round(min(1.0, f.value), 4),
                                               weight=self.ranker.weight(f.signal), explanation=f.text)
            risk = self.ranker.score(list(signals.values()))
            certain = any(f.certain for f in found)
            if risk < self.config.min_risk and not certain:
                continue
            if root.startswith(_SYNTHETIC):
                symbols = root.partition(":")[2].replace(" -> ", "+").split("+")
            else:
                new = by_id[wid].after(root)
                symbols = [root] + ([new.id] if new is not None and new.id != root else [])
            symbols += [f.caller for f in found if f.caller]
            tests = [t for f in found for t in f.tests]
            texts = list(dict.fromkeys(f.text for f in found))
            out.append(Conflict(
                id="cf_" + hashlib.sha256(json.dumps([wid, rid, root]).encode()).hexdigest()[:12],
                tx_a=wid, tx_b=rid, kind=found[0].kind,
                status=ConflictStatus.DETECTED if certain else ConflictStatus.SUSPECTED,
                risk=risk, signals=list(signals.values()), symbols=list(dict.fromkeys(symbols)),
                assumption_ids=list(dict.fromkeys(f.assumption for f in found if f.assumption)),
                affected=_affected(found, by_id[wid], root),
                explanation=". ".join(texts[:4]) + (f". And {len(texts) - 4} more." if len(texts) > 4 else "."),
                suggested_action=next((f.action for f in found if f.action), ""),
                suggested_tests=list(dict.fromkeys(tests)),
            ))
        return sorted(out, key=lambda c: (c.status != ConflictStatus.DETECTED, -c.risk, c.id))


# ---------------------------------------------------------------------- helpers

_SYNTHETIC = ("shared:", "cycle:", "rule:", "key:")  # conflicts about a relation rather than one changed symbol
_NUMBERED = re.compile(r"[vV]?(\d{2,})[-_.](?=\D)")
_SCHEMA = (NodeKind.DB_MODEL, NodeKind.CONFIG_KEY, NodeKind.PACKAGE, NodeKind.BUILD_TARGET, NodeKind.ENDPOINT)


def _affected(found: list[Finding], writer: Side, root: str) -> list[ImpactItem]:
    """One item per (reader symbol, changed symbol), code before tests, strongest first.

    Complete on purpose: clearing a conflict asks about every pair, so one left out here would go unasked.
    """
    now = writer.after(root)
    out: dict[tuple[str, str], ImpactItem] = {}
    for f in found:
        path = list(f.path) or ([f.caller, root] if f.caller and not root.startswith(_SYNTHETIC) else [])
        if not path:
            continue
        if now is not None and path[-1] == root:
            path[-1] = now.id
        out.setdefault((path[0], path[-1]), ImpactItem(
            symbol_id=path[0], distance=max(1, len(path) - 1), confidence=round(min(1.0, f.value), 4), path=path))
    return sorted(out.values(), key=lambda i: is_test_path(i.symbol_id.split("::")[0]))


def _same_layout(a: str, b: str) -> bool:
    """``pkg/a.py`` and ``src/pkg/a.py``: which part of a path is the import path is not known here."""
    a, b = rebinding.module_path(a), rebinding.module_path(b)
    return a == b or a.endswith("/" + b) or b.endswith("/" + a)


def _encloses(outer: str, inner: str) -> bool:
    return inner.startswith((outer + "::", outer + ".") if "::" in outer else outer + "::")


def _most_specific(groups: dict[tuple[str, str, str], list[Finding]]) -> dict[tuple[str, str, str], list[Finding]]:
    """Count one dependency once.

    A file that imports S and the function in it that uses S are the same evidence, and so are a class that
    lost a field and the field itself. The enclosing one goes, from the text and from the risk score. It stays
    when it says something of its own: a call at another place, or a certain break where the inner is doubtful.
    """
    out = {}
    for (w, r, root), found in groups.items():
        keep = []
        for f in found:
            if f.member and groups.get((w, r, f"{root}.{f.member}")):
                continue
            inner = [g for g in found if f.caller and g.caller and _encloses(f.caller, g.caller)]
            own_call = f.at and all(g.at != f.at for g in inner)
            if inner and not own_call and (not f.certain or any(g.certain for g in inner)):
                continue
            keep.append(f)
        out[w, r, root] = keep
    return out


def _same(a: Node, b: Node) -> bool:
    return (a.sig_hash, a.body_hash) == (b.sig_hash, b.body_hash) and compat.same_value(a.value, b.value)


def _widened(before: Node, *after: Node) -> bool:
    """Every version still takes all calls the old one took, and they add different parameters."""
    old = {p.name for p in before.signature.params} if before.signature else set()
    new = [{p.name for p in n.signature.params} - old if n.signature else set() for n in after]
    return not set.intersection(*new) and all(
        not compat.compare_signatures(before.signature, n.signature) for n in after)


def _rank(r: Read) -> tuple:
    assert r.edge is not None
    return r.new, r.edge.kind in (EdgeKind.CALLS, EdgeKind.TESTS), r.edge.provenance.verified, r.confidence


def likely_reads(tx: Transaction, base: Snapshot) -> list[tuple[str, float, str]]:
    """Symbols the description of a transaction names: (id, confidence, reason). A guess, labelled as one.

    A name written like code (``find_customer``, `Settings`, ``Table.search``) counts more than one that is
    also an ordinary word, and a name several symbols share is divided among them.
    """
    text = f"{tx.title}\n{tx.objective}"
    quoted = {w for q in re.findall(r"`([^`]+)`", text) for w in re.findall(r"[A-Za-z_][\w.]*", q)}
    names: dict[str, set[str]] = defaultdict(set)
    for w in quoted | set(re.findall(r"[A-Za-z_][\w.]*\w", text)):
        names[w.rpartition(".")[2]].add(w)
    planned = {w.symbol_id for w in tx.intended_writes}
    found: dict[str, list[tuple[str, float]]] = defaultdict(list)
    for n in base.nodes.values():
        if n.kind in (*CONTAINERS, NodeKind.TEST) or n.name not in names or n.id in planned:
            continue
        written = names[n.name]
        dotted = any("." in w and n.qualname.endswith(w) for w in written)
        codelike = dotted or bool(written & quoted) or "_" in n.name.strip("_") or bool(
            re.search(r"[a-z][A-Z]", n.name))
        if codelike or (n.name[:1].isupper() and len(n.name) > 3):
            found[n.name].append((n.id, 0.6 if codelike else 0.4))
    return sorted((sid, round(conf / len(hits), 3), f"its description names `{name}`")
                  for name, hits in found.items() if len(hits) <= 3 for sid, conf in hits)


def _who(read: Read, r: Side) -> str:
    if read.guessed:
        return f"{r.label} probably (inferred: {read.guessed})"
    return f"`{read.caller}` in {r.label}" if read.caller else r.label


def _raise_matters(gained: list[str], lost: list[str], seen: compat.Uses, effect: effects.Behaviour | None) -> float:
    """An exception matters unless every call already handles it. A lost one matters to those who wait for it."""
    calls = seen.calls
    if not calls:
        return 0.8
    if gained and any(not ({"*", *gained} & c.handled) for c in calls):
        waits = effect is not None and effect.none_gone and any(c.result & {"none", "truth"} for c in calls)
        return 1.0 if waits else 0.8
    if any(set(lost) & c.handled for c in calls):
        return 0.8
    return 0.0 if effect is not None else 0.2


def _result(seen: compat.Uses) -> set[str]:
    """Everything the calls do with the result. Without a call to look at, anything is possible."""
    return set().union(*(c.result for c in seen.calls)) if seen.calls else {"unknown"}


def _how(used: set[str]) -> str:
    return f" ({', '.join(sorted(used))})" if used and "unknown" not in used else ""


def _line(edge: Edge | None) -> int | None:
    tail = edge.evidence.rpartition(":")[2] if edge else ""
    return int(tail) if tail.isdigit() else None


def _short(value: str | None) -> str:
    value = "nothing" if value is None else value
    return value if len(value) <= 60 else value[:57] + "..."


def _kind(node: Node | None, change: ChangeKind | None) -> ConflictKind:
    if change in GONE:
        return ConflictKind.REMOVED_OR_RENAMED
    if node is None:
        return ConflictKind.BEHAVIOR
    if node.kind == NodeKind.DB_MODEL:
        return ConflictKind.DB_SCHEMA
    if node.kind in (NodeKind.CONFIG_KEY, NodeKind.PACKAGE, NodeKind.BUILD_TARGET):
        return ConflictKind.CONFIG
    if node.kind == NodeKind.ENDPOINT:
        return ConflictKind.API_BEHAVIOR
    if change == ChangeKind.FIELDS or node.kind in (NodeKind.TYPE,):
        return ConflictKind.DATA_TYPE
    if change == ChangeKind.SIGNATURE:
        return ConflictKind.INTERFACE
    if change == ChangeKind.VALUE or node.kind == NodeKind.VARIABLE:
        return ConflictKind.BUSINESS_RULE
    return ConflictKind.BEHAVIOR


def check_assumption(a: Assumption, old: Node | None, new: Node | None) -> tuple[bool, str] | None:
    """(violated, reason) when a change old -> new touches the assumption; None when it does not.

    ``violated`` means contradicted by the new version. False means only that it may no longer hold.
    ``expected`` is a fingerprint, a value, or for FIELDS optionally the member names it needs.
    """
    sid = a.symbol_id
    if new is None or new.id != sid:
        return True, f"removed `{sid}`" if new is None else f"renamed `{sid}` to `{new.id}`"
    if a.kind == AssumptionKind.VALUE:
        expected = a.expected or (old.value if old else None)
        if expected is None or new.value is None or compat.same_value(expected, new.value):
            return None
        if old is not None and compat.same_value(old.value, new.value):
            return None  # not the doing of this change
        return True, f"set `{sid}` to {_short(new.value)} (expected {_short(expected)})"
    if a.kind == AssumptionKind.FIELDS:
        names = [x.strip() for x in a.expected.strip("[]{} ").replace('"', "").replace("'", "").split(",") if x.strip()]
        if a.expected and a.expected not in (new.sig_hash, old.sig_hash if old else "") and (
                len(names) > 1 or (names and old and names[0] in old.fields)):
            missing = [n for n in names if n not in new.fields and (old is None or n in old.fields)]
            return (True, f"removed {', '.join(missing)} from `{sid}`") if missing else None
        breaks = compat.compare_fields(old.fields, new.fields) if old else []
        return (True, f"changed `{sid}`: {'; '.join(breaks)}") if breaks else None
    if a.kind == AssumptionKind.SIGNATURE:
        breaks = compat.compare_signatures(old.signature, new.signature) if old else []
        return (True, f"changed `{sid}` to `{compat.render(new)}`: {'; '.join(breaks)}") if breaks else None
    if a.kind in (AssumptionKind.BEHAVIOR, AssumptionKind.INVARIANT):
        if new.body_hash == a.expected or (old and _same(old, new)):
            return None
        return False, f"changed `{sid}`"
    return None
