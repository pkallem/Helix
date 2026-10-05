"""GenomeEngine: snapshots of a repository's meaning, and questions about them."""

from __future__ import annotations

import gc
import hashlib
import os
import re
import sys
import threading
import time
import weakref
import zlib
from collections import OrderedDict, defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from ..core.gitio import Git, GitError
from ..core.models import Edge, EdgeKind, ImpactItem, Node, NodeKind, Provenance, SemanticDiff, Snapshot
from ..core.store import Store
from .analyzers.base import Analyzer, Facts, Registry, default_registry
from .diff import UNREADABLE, Differ
from .graph import Adjacency
from .linker import Linker, LinkState, is_test_path
from .runtime import RuntimeLinks, check

FORMAT = "5"  # bump when Facts changes shape
MAX_BYTES = 1_500_000
MEMORY_SNAPSHOTS = 12
MEMORY_FACTS = 20_000
TEST_DEPTH = 8
# decorators that leave a function reachable only by its own name
PLAIN_DECORATORS = frozenset(
    "staticmethod classmethod property abstractmethod contextmanager asynccontextmanager cached_property cache lru_cache wraps overload "
    "override final dataclass setter getter deleter fixture parametrize mark skip skipif usefixtures total_ordering runtime_checkable".split()
)


@dataclass
class TestChoice:
    """Tests that reach some symbols, and what is known to be missing from that list."""

    __test__ = False
    tests: list[str]
    complete: bool  # False if a gap is known. True only means that none was found: static analysis cannot promise more.
    reasons: list[str] = field(default_factory=list)


class GenomeEngine:
    """Snapshots are shared between callers: treat them as read-only (``ingest_trace`` copies)."""

    def __init__(self, root, store: Store, analyzers: Registry | list[Analyzer] | None = None, incremental_link: bool = False,
                 runtime_links: bool = False):  # fmt: skip
        """incremental_link reuses link results whose recorded questions still have the same answers (see
        ``linker``). Randomised tests find it equal to a full link, but that is evidence and not a proof,
        so the default links every file again.

        runtime_links adds the calls given to ``record_calls`` to every snapshot (see ``runtime``)."""
        self.incremental_link = incremental_link
        self.git = Git(root)
        self.root = self.git.root
        self.store = store
        self.registry = analyzers if isinstance(analyzers, Registry) else Registry(analyzers) if analyzers else default_registry()
        self._snaps: OrderedDict[str, Snapshot] = OrderedDict()
        self._facts: OrderedDict[str, tuple[Facts, dict]] = OrderedDict()
        self._adj: dict[int, tuple[weakref.ref, int, Adjacency]] = {}
        self._labels: dict[str, Path] = {}
        self._runtime_version = 0
        self.runtime: RuntimeLinks | None = None
        if runtime_links:
            self.use_runtime_links()
        self._links = LinkState()
        self._trees: OrderedDict[bytes, Snapshot] = OrderedDict()  # by content of the file listing
        self._lock = threading.RLock()

    # -------------------------------------------------------------------- snapshots

    def snapshot(self, ref: str = "HEAD") -> Snapshot:
        sha = self.git.resolve(ref)
        with self._lock:
            self._refresh()
            hit = self._snaps.get(sha)
            if hit is not None:
                self._snaps.move_to_end(sha)
                return hit
            snap = self._quick_build(sha, self.git.ls_tree(sha), {})
            self._snaps[sha] = snap
            while len(self._snaps) > MEMORY_SNAPSHOTS:
                self._snaps.popitem(last=False)
            return snap

    def snapshot_worktree(self, path=None, label: str = "work") -> Snapshot:
        """State of the files on disk: committed, staged, modified and untracked but not ignored."""
        top = Path(self.git.run("rev-parse", "--show-toplevel", cwd=path or self.root).rstrip("\n")).resolve()
        tree: dict[str, str] = {}
        for rec in self.git.run("ls-files", "-s", "-z", cwd=top).split("\0"):
            if rec:
                meta, p = rec.split("\t", 1)
                mode, sha, _stage = meta.split()
                if mode not in ("120000", "160000"):
                    tree[p] = sha
        algo = hashlib.sha256 if any(len(s) == 64 for s in tree.values()) else hashlib.sha1
        dirty = set(self.git.run("ls-files", "-m", "-z", cwd=top).split("\0"))
        dirty |= set(self.git.run("ls-files", "-o", "--exclude-standard", "-z", cwd=top).split("\0"))
        blobs: dict[str, bytes] = {}
        for p in dirty - {""}:
            tree.pop(p, None)
            f = top / p
            if p.startswith(".helix-state/") or p.endswith("/") or f.is_symlink() or not f.is_file():
                continue
            try:
                data = f.read_bytes()
            except OSError:  # vanished or unreadable between listing and reading
                continue
            sha = algo(b"blob %d\0" % len(data) + data).hexdigest()
            tree[p] = sha
            blobs[sha] = data
        with self._lock:
            self._labels[label] = top
            self._refresh()
            return self._quick_build(f"worktree:{label}", tree, blobs)

    def _refresh(self) -> None:
        """Drop snapshots made with fewer recorded calls than there are now."""
        if self.runtime is not None:
            self.runtime.load()
            if self.runtime.version != self._runtime_version:
                self._runtime_version = self.runtime.version
                self._snaps.clear()
                self._trees.clear()

    def use_runtime_links(self) -> None:
        """From now on snapshots have the calls that were recorded, including those recorded through another engine on this store."""
        if self.runtime is None:
            self.runtime = RuntimeLinks(self.store)

    def record_calls(self, record: dict) -> dict[str, int]:
        """Take in the calls seen in a traced test run; ``runtime`` describes the format. The commit must be in the repository."""
        if self.runtime is None:
            raise ValueError("runtime links are off for this engine")
        commit, _, _ = check(record)
        snap = self.snapshot(commit)
        with self._lock:
            return self.runtime.add(snap, record, self._runtime_id)

    def _key(self, analyzer: Analyzer, variant: str, sha: str) -> str:
        return f"{FORMAT}:{analyzer.name}:{analyzer.version}:{variant}:{sha}"

    def _quick_build(self, ref: str, tree: dict[str, str], blobs: dict[str, bytes]) -> Snapshot:
        """Building allocates many long-lived objects and little garbage; collector passes nearly double its cost."""
        t0 = time.perf_counter()
        tree = dict(sorted(tree.items()))
        key = hashlib.sha256(repr(tree).encode("utf-8", "surrogateescape")).digest()
        same = self._trees.get(key)
        if same is not None:  # an unmodified worktree, a revert, two branches at one state
            self._trees.move_to_end(key)
            n = same.stats["files_parsed"] + same.stats["files_reused"]
            took = {"files_parsed": 0, "files_reused": n, "cells_relinked": 0, "parse_seconds": 0.0, "link_seconds": 0.0,
                    "seconds": round(time.perf_counter() - t0, 4)}  # fmt: skip
            return same.model_copy(update={"ref": ref, "stats": {**same.stats, **took}})
        on = gc.isenabled()
        gc.disable()
        try:
            snap = self._trees[key] = self._build(ref, tree, blobs)
        finally:
            if on:
                gc.enable()
        while len(self._trees) > MEMORY_SNAPSHOTS:
            self._trees.popitem(last=False)
        return snap

    def _build(self, ref: str, tree: dict[str, str], blobs: dict[str, bytes]) -> Snapshot:
        t0 = time.perf_counter()
        plan: dict[str, tuple[Analyzer, str, str]] = {}
        loaded: dict[str, tuple[Facts, dict]] = {}
        todo: dict[str, tuple[Analyzer, str, str]] = {}  # cache key -> how to compute it
        for p, sha in tree.items():
            found = self.registry.find(p)
            if not found:
                continue
            key = self._key(*found, sha)
            plan[p] = (*found, key)
            if key in loaded or key in todo:
                continue
            hit = self._cached(key)
            if hit:
                loaded[key] = hit
            else:
                todo[key] = (*found, sha)
        need = [sha for _, _, sha in todo.values() if sha not in blobs]
        content = {**self.git.read_blobs(need), **blobs}
        with self.store.atomic():
            for key, (analyzer, variant, sha) in todo.items():
                facts, extra = self._analyze(analyzer, variant, content.get(sha))
                loaded[key] = (facts, extra)
                self._remember(key, facts, extra)
        files, extras, errors = {}, {}, {}
        for p, (_, _, key) in plan.items():
            facts, extra = loaded[key]
            extra = dict(extra)
            problem = extra.pop("problem", "") or facts.error
            if problem:
                errors[p] = problem
            if not extra.get("skipped"):
                files[p] = facts
            extras[p] = extra
        t1 = time.perf_counter()
        if not self.incremental_link:
            self._links.cells.clear()
        keys = {p: key for p, (_, _, key) in plan.items()}
        linker = Linker(files, tree, extras, keys, self._links)
        nodes, edges = linker.run()
        followed = 0
        if self.runtime is not None and self.runtime.types:
            have = {(e.src, e.dst, e.kind) for e in edges}
            for e in Linker(files, tree, extras, keys, self._links, self.runtime).run()[1]:
                if e.kind in (EdgeKind.CALLS, EdgeKind.TESTS) and (e.src, e.dst, e.kind) not in have and e.src in nodes and e.dst in nodes:
                    if e.provenance != Provenance.HEURISTIC:  # certain given the types, but those are observations
                        e = e.model_copy(update={"provenance": Provenance.HEURISTIC, "confidence": min(e.confidence, 0.5)})
                    edges.append(e)
                    followed += 1
        done = time.perf_counter()
        parsed = sum(1 for _, _, key in plan.values() if key in todo)
        stats = {"files": len(tree), "files_parsed": parsed, "files_reused": len(plan) - parsed,
                 "cells_relinked": linker.relinked, "files_limited": len(linker.limited), "nodes": len(nodes), "edges": len(edges),
                 "parse_seconds": round(t1 - t0, 4), "link_seconds": round(done - t1, 4), "seconds": round(done - t0, 4)}  # fmt: skip
        if self.runtime is not None:
            stats["runtime_followed"] = followed
        snap = Snapshot(ref=ref, nodes=nodes, edges=edges, file_hashes=tree, errors=errors, stats=stats)
        return self.runtime.over(snap) if self.runtime is not None else snap

    def _cached(self, key: str) -> tuple[Facts, dict] | None:
        hit = self._facts.get(key)
        if hit:
            self._facts.move_to_end(key)
            return hit
        raw = self.store.cache_get("facts", key)
        if raw is None:
            return None
        try:
            facts = Facts.loads(raw)
            extra = facts.data.pop("_extra", {})
        except (ValueError, TypeError, zlib.error):  # written by another version; recompute
            return None
        self._facts[key] = (facts, extra)
        return facts, extra

    def _remember(self, key: str, facts: Facts, extra: dict) -> None:
        facts.data["_extra"] = extra
        raw = facts.dumps()
        del facts.data["_extra"]
        self.store.cache_put("facts", key, raw)
        self._facts[key] = (facts, extra)
        while len(self._facts) > MEMORY_FACTS:
            self._facts.popitem(last=False)

    @staticmethod
    def _analyze(analyzer: Analyzer, variant: str, data: bytes | None) -> tuple[Facts, dict]:
        """Facts plus file attributes. One bad file must never fail a snapshot."""

        def skip(why: str) -> tuple[Facts, dict]:
            size = len(data or b"")
            return Facts(), {"skipped": why, "problem": why, "bytes": size}

        if data is None:
            return skip("content is not available in the object database")
        lines = data.count(b"\n") + (not data.endswith(b"\n") and bool(data))
        if len(data) > MAX_BYTES:
            return skip(f"not analysed: {len(data)} bytes exceeds {MAX_BYTES}")
        if b"\0" in data[:8000]:
            return skip("not analysed: binary content")
        if len(data) > 20_000 and (len(data) / max(lines, 1) > 400):
            return skip("not analysed: minified or generated")
        extra: dict = {"lines": lines}
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            m = re.match(rb"(?:[^\n]*\n)?[^\n]*coding[:=][ \t]*([-\w.]+)", data)
            enc = m.group(1).decode() if m else "latin-1"
            try:
                data = data.decode(enc).encode()
            except (LookupError, UnicodeDecodeError):
                data = data.decode("latin-1").encode()
            extra["problem"] = "" if m else "not valid UTF-8; read as latin-1"
        limit = sys.getrecursionlimit()
        try:
            # The visitors recurse once per syntax level, and long operator chains nest deeply.
            sys.setrecursionlimit(max(limit, 12_000))
            return analyzer.analyze(data, variant), extra
        except RecursionError:
            return skip("not analysed: nesting too deep")
        except Exception as e:  # a third-party analyzer may raise anything
            return skip(f"analyzer {analyzer.name} failed: {type(e).__name__}: {str(e)[:200]}")
        finally:
            sys.setrecursionlimit(limit)

    # -------------------------------------------------------------------- questions

    def diff(self, base: Snapshot, head: Snapshot) -> SemanticDiff:
        with no_gc():
            return Differ(base, head, self._facts_of).run()

    def _facts_of(self, snap: Snapshot, path: str) -> Facts | None:
        found, sha = self.registry.find(path), snap.file_hashes.get(path)
        hit = self._cached(self._key(*found, sha)) if found and sha else None
        return hit[0] if hit else None

    def _adjacency(self, snap: Snapshot) -> Adjacency:
        with self._lock:
            hit = self._adj.get(id(snap))
            if hit and hit[0]() is snap and hit[1] == len(snap.edges):
                return hit[2]
            self._adj = {k: v for k, v in self._adj.items() if v[0]() is not None}
            with no_gc():
                adj = Adjacency(snap)
            self._adj[id(snap)] = (weakref.ref(snap), len(snap.edges), adj)
            return adj

    def impact(self, snap: Snapshot, symbol_ids: list[str], max_depth: int = 4, min_confidence: float = 0.2) -> list[ImpactItem]:
        """What depends on these symbols, nearest first."""
        return self._adjacency(snap).reach(symbol_ids, False, max_depth, min_confidence)

    def dependencies(self, snap: Snapshot, symbol_ids: list[str], max_depth: int = 2) -> list[ImpactItem]:
        return self._adjacency(snap).reach(symbol_ids, True, max_depth)

    def tests_for(self, snap: Snapshot, symbol_ids: list[str]) -> list[str]:
        """Tests that reach these symbols, most direct first. Python gives node ids, JavaScript file paths.

        The list can miss tests. ``select_tests`` says when that is to be expected."""
        adj = self._adjacency(snap)
        own = [ImpactItem(symbol_id=i, distance=0, confidence=1.0) for i in sorted(adj.expand(symbol_ids))]
        out: list[str] = []
        files: list[str] = []
        for it in own + adj.reach(symbol_ids, False, TEST_DEPTH, 0.1):
            n = snap.nodes[it.symbol_id]
            if n.language == "python" and n.name.startswith("test") and "." in n.qualname and n.kind in (NodeKind.TEST, NodeKind.METHOD):
                out += [t for t in self._inherited_test(snap, adj, n) if t not in out]
            if n.kind == NodeKind.TEST:
                tid = f"{n.path}::{n.qualname.replace('.', '::')}" if n.language == "python" else n.path
                if tid not in out:
                    out.append(tid)
            elif n.kind == NodeKind.FILE and is_test_path(n.path) and not n.path.endswith("conftest.py"):
                files.append(n.path)
        if self.runtime is not None:  # they ran it when last traced, which stays the best guess after it was changed
            seen = {t.split("[")[0] for i in adj.expand(symbol_ids) for t in self.runtime.ran.get(i, ())}
            known = set(out)
            out += [t for t in sorted(seen) if t not in known and t.split("::")[0] in snap.nodes]
        # A test file that only touches the symbol at import time or through unresolved code still counts.
        covered = {t.split("::")[0] for t in out}
        return out + [f for f in dict.fromkeys(files) if f not in covered]

    @staticmethod
    def _inherited_test(snap: Snapshot, adj: Adjacency, n: Node) -> list[str]:
        """pytest names an inherited test after each class that inherits it."""
        out, todo, seen = [], [n.id.rpartition(".")[0]], set()
        while todo:
            for d, e in adj.dependents.get(todo.pop(), ()):
                if e.kind != EdgeKind.INHERITS or d in seen or f"{d}.{n.name}" in snap.nodes:
                    continue
                seen.add(d)
                todo.append(d)
                c = snap.nodes[d]
                up, above = [d], set()
                while up:  # collected if named Test*, or a TestCase through any base
                    x = up.pop()
                    if x not in above:
                        above.add(x)
                        up += [b for b, e2 in adj.dependencies.get(x, ()) if e2.kind == EdgeKind.INHERITS]
                bases = [b for x in above for b in snap.nodes[x].attrs.get("bases", [])]
                if is_test_path(c.path) and (c.name.startswith("Test") or any("TestCase" in b for b in bases)):
                    out.append(f"{c.path}::{c.qualname.replace('.', '::')}::{n.name}")
        return sorted(out)

    def select_tests(self, snap: Snapshot, symbol_ids: list[str]) -> TestChoice:
        """``tests_for`` with the reasons why running only these tests would not be safe."""
        adj = self._adjacency(snap)
        tests = self.tests_for(snap, symbol_ids)
        reasons: list[str] = []
        some = lambda xs: ", ".join(xs[:3]) + (f" and {len(xs) - 3} more" if len(xs) > 3 else "")  # noqa: E731
        if gone := [i for i in symbol_ids if i not in snap.nodes]:
            reasons.append(f"not in this snapshot: {some(gone)}")
        if not tests:
            reasons.append("no test was found that reaches these symbols")
        if broken := sorted(p for p, why in snap.errors.items() if why.startswith(UNREADABLE) and self._is_code(p)):
            reasons.append(f"files that could not be analysed: {some(broken)}")
        seeds = adj.expand(symbol_ids)
        reached = adj.reach(symbol_ids, False, TEST_DEPTH, 0.1)
        if any(i.distance == TEST_DEPTH for i in reached):
            reasons.append(f"dependents were followed for {TEST_DEPTH} steps only")
        affected = [n for i in sorted({*seeds, *(i.symbol_id for i in reached)}) if (n := snap.nodes[i]).kind != NodeKind.TEST and not is_test_path(n.path)]
        if other := [n.id for n in affected if n.id in seeds and n.kind not in (NodeKind.FUNCTION, NodeKind.METHOD, NodeKind.CLASS, NodeKind.DIRECTORY)]:
            reasons.append(f"not a function or class, so its readers are found by name only: {some(other)}")
        callables = [n for n in affected if n.kind in (NodeKind.FUNCTION, NodeKind.METHOD, NodeKind.CLASS)]
        by_name, unnamed = self._unresolved(snap, adj)
        if lost := [f"{n.id} (perhaps in {by_name[n.name][0]})" for n in callables if n.name in by_name]:
            reasons.append(f"calls by that name on a value of unknown type: {some(lost)}")
        if special := [n.id for n in callables if re.fullmatch(r"__\w+__", n.name) and n.name not in ("__init__", "__post_init__")]:
            reasons.append(f"called by syntax, which is linked only where the type is known: {some(special)}")
        if props := [n.id for n in callables if n.attrs.get("property")]:
            reasons.append(f"properties, whose reads on values of unknown type are not recorded: {some(props)}")
        values = [n.id for n in callables if n.kind != NodeKind.CLASS and any(
            e.kind == EdgeKind.REFERENCES and not e.attrs.get("write") for _, e in adj.dependents.get(n.id, ()))]  # fmt: skip
        if values:
            reasons.append(f"passed around as a value, so the callers are not all known: {some(values)}")
        wrapped = [n.id for n in callables if any(
            re.split(r"\(", d)[0].split(".")[-1] not in PLAIN_DECORATORS for d in ((n.signature.decorators if n.signature else None) or n.attrs.get("decorators", [])))]  # fmt: skip
        if wrapped:
            reasons.append(f"registered or replaced by a decorator: {some(wrapped)}")
        if unnamed and callables:
            reasons.append(f"code that picks its target by name at run time: {some(unnamed)}")
        return TestChoice(tests, not reasons, reasons)

    def _is_code(self, path: str) -> bool:
        found = self.registry.find(path)
        return found is not None and found[0].name in ("python", "typescript")

    @staticmethod
    def _unresolved(snap: Snapshot, adj: Adjacency) -> tuple[dict[str, list[str]], list[str]]:
        """Names called without a known target -> where; and places that use getattr(x, name)()."""
        if not hasattr(adj, "unresolved"):
            names, unnamed = defaultdict(list), []
            for i, n in snap.nodes.items():
                for c in n.attrs.get("unresolved_calls", ()):
                    if c["name"] and c["call"] != "getattr()":
                        names[c["name"]].append(i)
                    elif c["call"].startswith("getattr") and i not in unnamed:
                        unnamed.append(i)
            adj.unresolved = names, unnamed
        return adj.unresolved

    def search(self, snap: Snapshot, query: str, limit: int = 20) -> list[Node]:
        """Lexical search over ids, names, signatures and docs. Rare words weigh more."""
        q = query.strip().lower()
        words = [w for w in dict.fromkeys(_words(query)) if w]
        if not words:
            return []
        docs = {i: (set(_words(n.name)), set(_words(n.id)), set(_words(n.doc or "")[:200])) for i, n in snap.nodes.items()
                if n.kind != NodeKind.DIRECTORY}  # fmt: skip
        freq = {w: sum(1 for name, full, doc in docs.values() if w in full or w in doc) for w in words}
        scored = []
        for i, (name, full, doc) in docs.items():
            n = snap.nodes[i]
            s = 0.0
            for w in words:
                weight = 1.0 / (1 + freq[w]) ** 0.3
                s += weight * (4 * (w in name) + 2 * (w in full) + (w in doc))
                if w not in full and len(w) > 2:
                    s += weight * (1.5 * any(x.startswith(w) for x in full))
            low = n.name.lower()
            s += 20 * (low == q or i.lower() == q or n.qualname.lower() == q) + 3 * (len(q) > 2 and q in low)
            if s > 0:
                s *= 0.6 if n.kind == NodeKind.TEST or is_test_path(n.path) else 1.0 if n.is_public else 0.85
                scored.append((-s, len(n.id), i))
        return [snap.nodes[i] for _, _, i in sorted(scored)[:limit]]

    def source(self, ref_or_path, node: Node) -> str:
        """Source text of a node at a commit, in a ``worktree:label`` snapshot, or under a directory."""
        if not node.path or node.kind == NodeKind.DIRECTORY:
            return ""
        ref = ref_or_path.ref if isinstance(ref_or_path, Snapshot) else ref_or_path
        base: Path | None = None
        if isinstance(ref, Path) or os.path.isabs(str(ref)):
            base = Path(ref)
        elif str(ref).startswith("worktree:"):
            base = self._labels.get(str(ref)[9:])
            if base is None:
                raise GitError(f"unknown worktree snapshot {ref!r}; pass its directory")
        if base is not None:
            root = base.resolve()
            f = (root / node.path).resolve()
            if not f.is_relative_to(root):
                raise ValueError(f"{node.path!r} leaves the repository")
            data = f.read_bytes()
        else:
            data = self.git.show(str(ref), node.path)
        text = data.decode("utf-8", "replace")
        if node.kind == NodeKind.FILE:
            return text
        return "\n".join(text.split("\n")[max(node.start_line - 1, 0) : node.end_line])

    def ingest_trace(self, snap: Snapshot, trace: list[tuple[str, str]]) -> Snapshot:
        """Add observed calls as RUNTIME edges to a copy. Pairs that match no node are counted, not invented."""
        edges = {(e.src, e.dst, e.kind): e for e in snap.edges}
        added = confirmed = unknown = 0
        for pair in dict.fromkeys(map(tuple, trace)):
            src, dst = (self._runtime_id(snap, x) for x in pair)
            if src is None or dst is None:
                unknown += 1
                continue
            key = (src, dst, EdgeKind.CALLS)
            old = edges.get(key)
            if src == dst or old is not None and old.provenance == Provenance.RUNTIME:
                continue
            if old is None:
                added += 1
                edges[key] = Edge(src=src, dst=dst, kind=EdgeKind.CALLS, provenance=Provenance.RUNTIME, evidence="observed in a trace")
            else:
                confirmed += 1
                edges[key] = old.model_copy(update={"provenance": Provenance.RUNTIME, "confidence": 1.0,
                                                    "attrs": {**old.attrs, "static": old.provenance.value}})  # fmt: skip
        stats = {**snap.stats, "runtime_added": added, "runtime_confirmed": confirmed, "runtime_unknown": unknown}
        return snap.model_copy(update={"edges": list(edges.values()), "stats": stats})

    @staticmethod
    def _runtime_id(snap: Snapshot, sid: str) -> str | None:
        """Tracers report ``f.<locals>.g`` and lambdas; fall back to the nearest enclosing symbol."""
        path, _, qual = sid.partition("::")
        qual = qual.replace(".<locals>", "")
        while qual:
            if f"{path}::{qual}" in snap.nodes:
                return f"{path}::{qual}"
            qual = qual.rpartition(".")[0]
        return path if path in snap.nodes else None


@contextmanager
def no_gc():
    """The collector would look at every object of a large graph again and again while one is being built."""
    on = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if on:
            gc.enable()


def _words(text: str) -> list[str]:
    parts = re.findall(r"[A-Za-z][a-z]+|[A-Z]+(?![a-z])|[a-z]+|\d+", text)
    return [p.lower() for p in parts]
