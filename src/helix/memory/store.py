"""Project memory that knows what it was based on.

An entry records the fingerprint of each symbol it talks about. When the code moves on, the entry
becomes suspect or stale instead of quietly misleading the next agent.

"fresh" means: the symbols, everything defined inside them and their direct dependencies have the
fingerprints they had at writing. Changes further away are not tracked.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
import weakref

from pydantic import BaseModel, Field

from ..core.gitio import Git, GitError
from ..core.models import Evidence, MemoryEntry, Node, NodeKind, Snapshot
from ..history import lineage
from .text import bm25, tokenize


class MemoryBaseline(BaseModel):
    """What surrounded an entry's symbols when it was written."""

    id: str  # the entry's id
    deps: dict[str, dict[str, str]] = Field(default_factory=dict)  # symbol -> {dependency: fingerprint}
    # symbol -> dependencies resolved with confidence. If one is no longer used although no body changed,
    # a name now means something else, for example after an import was pointed at another module.
    uses: dict[str, list[str]] = Field(default_factory=dict)
    # symbol -> {symbol defined inside it: fingerprint}. A class or file fingerprint leaves its members
    # out. None: written before members were recorded, so nobody can say whether they changed.
    members: dict[str, dict[str, str]] | None = None


def fingerprint(node: Node) -> str:
    return f"{node.sig_hash}:{node.body_hash}"


class MemoryBank:
    def __init__(self, store, engine):
        self.store = store
        self.engine = engine
        self._local = threading.local()  # the member index of the last snapshot looked at

    # ------------------------------------------------------------------ writing

    def add(self, entry: MemoryEntry) -> MemoryEntry:
        """Store a memory. Symbols given without a fingerprint get the one at ``entry.commit`` or HEAD."""
        entry = entry.model_copy(deep=True)
        if not entry.title.strip() or not entry.body.strip():
            raise ValueError("a memory needs a title and a body")
        snap = None
        if entry.symbols or not entry.commit:
            try:
                snap = self.engine.snapshot(entry.commit or "HEAD")
            except GitError:
                if entry.commit or entry.symbols:
                    raise ValueError(f"cannot read the code at {entry.commit or 'HEAD'}") from None
        self._check_evidence(entry.evidence, snap.ref if snap and not entry.commit else None)
        if snap:
            entry.commit = entry.commit or snap.ref
            for sid, recorded in entry.symbols.items():
                if not recorded:
                    if sid not in snap.nodes:
                        raise ValueError(f"unknown symbol {sid!r} at {snap.ref[:12]}")
                    entry.symbols[sid] = fingerprint(snap.nodes[sid])
        entry.status, entry.stale_reason, entry.last_checked = "fresh", "", time.time()
        # Analysis stays outside the write transaction: the engine takes its own lock first, then the store's.
        base = self._baseline(entry, snap) if snap and entry.symbols else None
        if snap and base:  # given fingerprints may already be out of date, and some nodes have none
            entry.status, entry.stale_reason = self.evaluate(entry, snap, base)
        with self.store.atomic():
            self.store.put(entry)
            if base:
                self.store.put(base)
        return entry

    def _check_evidence(self, evidence: list[Evidence], head: str | None = None) -> None:
        """Also replaces HEAD and branch names by the commit they mean now; ``head`` if the caller has asked already."""
        if not evidence or any(not e.kind.strip() or not e.ref.strip() for e in evidence):
            raise ValueError("a memory needs evidence: at least one item, each with a kind and a ref")
        git = getattr(self.engine, "git", None)
        for e in evidence:
            if e.kind == "commit" and isinstance(git, Git):
                try:
                    sha = git.resolve(head if head and e.ref == "HEAD" else e.ref)
                    if not sha.startswith(e.ref.lower()):  # HEAD or a branch will mean something else tomorrow
                        e.ref = sha
                except GitError:
                    raise ValueError(f"evidence names a commit that does not exist: {e.ref!r}") from None

    def reaffirm(self, id: str, snap: Snapshot, evidence: Evidence) -> MemoryEntry:
        """Someone checked the entry against today's code: adopt the current fingerprints. Needs new evidence."""
        evidence = evidence.model_copy()
        self._check_evidence([evidence])
        entry = self._get(id)
        before = entry.model_copy(deep=True)
        missing = [s for s in entry.symbols if s not in snap.nodes]
        if missing:
            raise ValueError(f"cannot reaffirm, symbols no longer exist: {', '.join(missing)}")
        entry.symbols = {s: fingerprint(snap.nodes[s]) for s in entry.symbols}
        entry.evidence.append(evidence)
        entry.commit, entry.last_checked, entry.status = snap.ref, time.time(), "fresh"
        base = self._baseline(entry, snap)
        entry.status, entry.stale_reason = self.evaluate(entry, snap, base)
        with self.store.atomic():
            now = self._get(id)
            if (now.symbols, now.evidence) != (before.symbols, before.evidence) or \
                    (now.status == "retired") != (before.status == "retired"):
                raise ValueError("the memory was changed by someone else meanwhile; try again")
            self.store.put(entry)
            self.store.put(base)
        return entry

    def retire(self, id: str, reason: str) -> None:
        if not reason.strip():
            raise ValueError("retiring a memory needs a reason")
        with self.store.atomic():
            entry = self._get(id)
            entry.status, entry.stale_reason = "retired", reason
            self.store.put(entry)

    def _get(self, id: str) -> MemoryEntry:
        entry = self.store.get(MemoryEntry, id)
        if entry is None:
            raise KeyError(id)
        return entry

    # ------------------------------------------------------------------ staleness

    def _deps(self, entry: MemoryEntry, snap: Snapshot) -> dict[str, dict[str, str]]:
        out = {}
        for sid in entry.symbols:
            if sid in snap.nodes:
                out[sid] = {i.symbol_id: fingerprint(snap.nodes[i.symbol_id])
                            for i in self.engine.dependencies(snap, [sid], max_depth=1)
                            if i.symbol_id in snap.nodes and i.symbol_id not in entry.symbols
                            and snap.nodes[i.symbol_id].body_hash + snap.nodes[i.symbol_id].sig_hash}
        return out

    def _baseline(self, entry: MemoryEntry, snap: Snapshot) -> MemoryBaseline:
        return MemoryBaseline(id=entry.id, deps=self._deps(entry, snap),
                              uses={s: sorted(d for d, conf in self._used(s, snap).items() if conf >= 0.9)
                                    for s in entry.symbols if s in snap.nodes},
                              members={s: self._members(s, snap) for s in entry.symbols if s in snap.nodes})

    def _used(self, sid: str, snap: Snapshot) -> dict[str, float]:
        return {i.symbol_id: i.confidence for i in self.engine.dependencies(snap, [sid], max_depth=1)}

    def _members(self, sid: str, snap: Snapshot) -> dict[str, str]:
        """Fingerprints of what is defined inside a symbol. A directory lists its files, each with one
        fingerprint combined from the file and everything in it."""
        ref, by_file = getattr(self._local, "index", (lambda: None, {}))
        if ref() is not snap:
            by_file = {}
            for n in snap.nodes.values():
                if n.path and n.kind != NodeKind.DIRECTORY and (n.id == n.path or n.id.startswith(n.path + "::")):
                    by_file.setdefault(n.path, []).append(n)
            self._local.index = (weakref.ref(snap), by_file)
        if snap.nodes[sid].kind == NodeKind.DIRECTORY:
            return {path: hashlib.sha256("\n".join(sorted(f"{n.id} {fingerprint(n)}" for n in nodes)).encode()).hexdigest()[:16]
                    for path, nodes in by_file.items() if sid in ("", ".") or path.startswith(sid + "/")}
        inside = sid + ("." if "::" in sid else "::")
        out = {n.id: fingerprint(n) for n in by_file.get(snap.nodes[sid].path, ()) if n.id.startswith(inside)}
        if imports := snap.nodes[sid].attrs.get("bindings"):  # what the file's imports and exports refer to
            out[f"{sid} (imports)"] = ":" + hashlib.sha256(json.dumps(imports, sort_keys=True).encode()).hexdigest()[:16]
        return out

    def evaluate(self, entry: MemoryEntry, snap: Snapshot, base: MemoryBaseline | None = None) -> tuple[str, str]:
        """(status, reason) of the entry against this snapshot. Reads only."""
        if entry.status == "retired":
            return entry.status, entry.stale_reason
        stale, suspect = [], []
        for sid, recorded in entry.symbols.items():
            node = snap.nodes.get(sid)
            sig, _, body = recorded.partition(":")
            if node is None:
                new = self._successor(entry, sid, snap)
                stale.append(f"{sid} was renamed or moved to {new}" if new else f"{sid} no longer exists")
            elif node.sig_hash != sig:
                stale.append(f"the interface of {sid} changed")
            elif node.body_hash != body:
                suspect.append(f"the body of {sid} changed")
        if stale:
            return "stale", "; ".join(stale + suspect)
        base = base or self.store.get(MemoryBaseline, entry.id)
        for sid, recorded in entry.symbols.items():
            if base is None or base.members is None or sid not in base.members:
                suspect.append(f"it was written before the members of {sid} were recorded, so changes inside it "
                               "cannot be ruled out; reaffirm it after a check")
                continue
            then, now = base.members[sid], self._members(sid, snap)
            if recorded == ":" and not then:
                suspect.append(f"{sid} has no fingerprint, so changes to it cannot be detected")
            changed = [f"{m} no longer exists" for m in then if m not in now]
            for m, print_ in now.items():
                if m not in then:
                    changed.append(f"{m} was added")
                elif print_ != then[m]:
                    part = "interface" if print_.partition(":")[0] != then[m].partition(":")[0] else "body"
                    changed.append(f"{m} changed" if m not in snap.nodes or snap.nodes[sid].kind == NodeKind.DIRECTORY
                                   else f"the {part} of {m} changed")
            if changed:
                more = f" and {len(changed) - 5} more" if len(changed) > 5 else ""
                suspect.append(f"inside {sid}: {', '.join(changed[:5])}{more}")
        for sid, deps in (base.deps if base else {}).items():
            for dep, recorded in deps.items():
                node = snap.nodes.get(dep)
                if node is None:
                    suspect.append(f"{sid} depended on {dep}, which no longer exists")
                elif fingerprint(node) != recorded:
                    what = "interface" if node.sig_hash != recorded.partition(":")[0] else "body"
                    suspect.append(f"{sid} depends on {dep}, whose {what} changed")
        if base and not suspect:
            for sid, before in base.uses.items():
                now = self._used(sid, snap) if before else {}
                suspect += [f"{sid} no longer uses {d}" for d in before if d not in now]
        return ("suspect", "; ".join(suspect)) if suspect else ("fresh", "")

    def _successor(self, entry: MemoryEntry, sid: str, snap: Snapshot) -> str | None:
        if entry.commit:
            try:
                base = self.engine.snapshot(entry.commit)
            except GitError:  # e.g. the commit was rebased away and pruned
                base = None
            if base and sid in base.nodes:
                return lineage.forward(sid, self.engine.diff(base, snap), snap)[0]
        same = [n.id for n in snap.nodes.values() if fingerprint(n) == entry.symbols[sid] and n.body_hash]
        return same[0] if len(same) == 1 else None

    def refresh(self, snap: Snapshot) -> list[MemoryEntry]:
        """Re-evaluate every entry against ``snap`` and store the result. Returns those that changed.
        Reverting the code makes an entry fresh again: only the comparison counts."""
        verdicts = {e.id: self.evaluate(e, snap) for e in self.store.all(MemoryEntry) if e.status != "retired"}
        changed = []
        with self.store.atomic():
            for id, (status, reason) in verdicts.items():
                entry = self.store.get(MemoryEntry, id)
                if entry is None or entry.status == "retired":  # retired while we were evaluating
                    continue
                differs = (entry.status, entry.stale_reason) != (status, reason)
                entry.status, entry.stale_reason, entry.last_checked = status, reason, time.time()
                self.store.put(entry)
                if differs:
                    changed.append(entry)
        return changed

    # ------------------------------------------------------------------ reading

    def query(self, text: str = "", symbols: list[str] | None = None, include_stale: bool = False,
              limit: int = 20) -> list[MemoryEntry]:
        """Ranked by symbol overlap, then text relevance. Suspect entries carry their status and reason.
        Status is as of the last ``refresh``. Retired entries are never returned."""
        entries = [e for e in self.store.all(MemoryEntry)
                   if e.status != "retired" and (include_stale or e.status != "stale")]
        scores = bm25(text, [tokenize(f"{e.title} {e.title} {e.body} {e.applies_when} {' '.join(e.symbols)}")
                             for e in entries])
        wanted = list(dict.fromkeys(symbols or []))
        ranked = []
        for e, score in zip(entries, scores, strict=True):
            overlap = sum(max((_overlap(w, s) for s in e.symbols), default=0.0) for w in wanted)
            if (wanted or tokenize(text)) and not (overlap or score):
                continue
            ranked.append(((-overlap, -score, e.status != "fresh", -e.created_at), e))
        return [e for _, e in sorted(ranked, key=lambda x: x[0])[:max(0, limit)]]


def _overlap(a: str, b: str) -> float:
    """1 for the same symbol, less when one contains the other (file and function, class and method)."""
    if a == b:
        return 1.0
    short, long = sorted((a, b), key=len)
    return 0.4 if long.startswith((short + "::", short + ".")) and ("::" in short or "::" in long) else 0.0
