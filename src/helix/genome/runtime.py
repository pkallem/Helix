"""Calls observed while tests ran, kept as an optional layer over the static graph.

Input (JSON), one record per traced run:

    {"format": 1, "commit": "<sha>", "tests": ["path::test", ...],
     "calls": [["path::caller", "path::callee", [0, 3]], ...]}

    optionally "types": [["path::function", "", "path::function", "inst", "path::Class"],
                         ["path::Class", "attribute", "path::function", "cls", "path::Other"], ...]

``commit`` is the exact content that ran. The numbers are positions in ``tests``; an empty list means that
the call happened outside any test, for example on import. Names may contain ``<locals>`` and ``<lambda>``.

A call is kept with a digest of what it depends on in that commit: both functions, the declaration of the
class each belongs to, and which subclasses override the called method. What a recorded call becomes in
another snapshot depends on whether these are the same there:

all the same   A static edge between the two keeps its provenance and gets ``attrs.runtime``; a heuristic one
               also gains confidence, but stays below what counts as certain. Without a static edge there is a
               new one with provenance RUNTIME: observed in a run, not resolved.
something else A static edge is left as it is, apart from ``attrs.runtime.stale``, the list of what changed.
               Without one there is a hint: provenance HEURISTIC, low confidence, the same list.
a node is gone Nothing, only counted.

``types`` says which class of the repository a function returned, or an attribute held when the function named
third returned ("cls": the class itself rather than an instance). Calls speak only of callers that ran; a type
also helps to follow the code of a caller that never ran. The linker uses one where the code alone says
nothing, and what follows from it is a hint: HEURISTIC, never RESOLVER or RUNTIME, marked in ``attrs.why``.
If the function was changed since, the mark says so.

This is evidence about unchanged code, not a promise: a change elsewhere, such as another argument, can
still redirect the call.

The layer is a function of (static snapshot, recorded calls), applied after linking, so it cannot make an
incremental snapshot differ from a full one.
"""

from __future__ import annotations

import json
import re
import zlib
from typing import Any, Callable

from ..core.models import Edge, EdgeKind, Node, Provenance, Snapshot
from ..core.store import Store
from .analyzers.base import digest

NAMESPACE, KEY = "runtime", "calls:3"
SHOWN_TESTS = 20  # on an edge; tests_for uses all
MAX_CALLS = 200_000  # in one record
MAX_TESTS = 100_000
MAX_ID = 500
MAX_TYPES = 50_000  # in one record, and in the store
MAX_KEPT = 200_000  # calls in the store; the oldest go first
VERSIONS = 4  # states of one pair that are remembered, since branches alternate
CONFIRMED = 0.9  # confidence of a heuristic edge that a run confirmed: the call site is still a guess
HINT = 0.4
PARTS = ("caller", "callee", "class of the caller", "class of the callee")
Resolve = Callable[[Snapshot, str], str | None]


class States:
    """Digests of what a call from or to a node depends on, in one snapshot."""

    def __init__(self, snap: Snapshot):
        self.nodes = snap.nodes
        self.below: dict[str, list[str]] = {}
        for e in snap.edges:
            if e.kind == EdgeKind.INHERITS:
                self.below.setdefault(e.dst, []).append(e.src)
        self.known: dict[tuple[str, bool], tuple[str, str]] = {}

    def of(self, sid: str, called: bool) -> tuple[str, str]:
        """(the function itself, its class)."""
        hit = self.known.get((sid, called))
        if hit is None:
            n = self.nodes[sid]
            hit = self.known[sid, called] = digest(n.kind.value, n.sig_hash, n.body_hash), self.owner(n, called)
        return hit

    def owner(self, n: Node, called: bool) -> str:
        c = self.nodes.get(n.id.rpartition(".")[0]) if "." in n.qualname else None
        if c is None or c.kind.value not in ("class", "type", "db_model"):
            return ""
        over, seen, todo = [], {c.id}, [c.id]
        while called and todo:
            for x in self.below.get(todo.pop(), ()):
                if x not in seen:
                    seen.add(x)
                    todo.append(x)
                    if f"{x}.{n.name}" in self.nodes:
                        over.append(x)
        return digest(c.kind.value, c.sig_hash, *sorted(over))

    def pair(self, a: str, b: str) -> list[str]:
        (x, cx), (y, cy) = self.of(a, False), self.of(b, True)
        return [x, y, cx, cy]


def check(record: Any) -> tuple[str, list[str], list[tuple[str, str, list[int]]]]:
    """The parts of a record. It comes from a process that ran repository code, so nothing about it is trusted."""
    if not isinstance(record, dict) or record.get("format") != 1:
        raise ValueError("not a record of observed calls (format 1)")
    commit, tests, calls = record.get("commit"), record.get("tests"), record.get("calls")
    if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit):
        raise ValueError("commit must be a full object id")
    if not isinstance(tests, list) or not isinstance(calls, list) or not all(isinstance(t, str) and len(t) <= 4 * MAX_ID for t in tests):
        raise ValueError("tests and calls must be lists")
    if len(calls) > MAX_CALLS or len(tests) > MAX_TESTS:
        raise ValueError("too many calls or tests")
    out = []
    for c in calls:
        if not (isinstance(c, list) and len(c) == 3 and isinstance(c[0], str) and isinstance(c[1], str) and isinstance(c[2], list)
                and all(type(i) is int and 0 <= i < len(tests) for i in c[2])):  # fmt: skip
            raise ValueError("a call must be [caller, callee, [positions in tests]]")
        if len(c[0]) > MAX_ID or len(c[1]) > MAX_ID:
            raise ValueError("a name is too long")
        out.append((c[0], c[1], c[2]))
    return commit, tests, out


def check_types(record: dict) -> list[tuple[str, str, str, str, str]]:
    types = record.get("types", [])
    if not isinstance(types, list) or len(types) > MAX_TYPES:
        raise ValueError("types must be a list, and not too long")
    for x in types:
        if not (isinstance(x, list) and len(x) == 5 and all(isinstance(p, str) and len(p) <= MAX_ID for p in x) and x[3] in ("inst", "cls")):
            raise ValueError("a type must be [function or class, attribute or '', function, 'inst' or 'cls', class]")
    return [tuple(x) for x in types]


class RuntimeLinks:
    def __init__(self, store: Store):
        self.store = store
        # (caller, callee) -> versions, newest last: [the four digests, commit, tests, number of the record]
        self.calls: dict[tuple[str, str], list[list]] = {}
        # (function, "") or (class, attribute) -> {function that ran: {its digest: [("inst" or "cls", class), ...]}}
        self.types: dict[tuple[str, str], dict[str, dict[str, list[tuple[str, str]]]]] = {}
        self.version = 0
        self.raw = b""
        self.last = 0
        self.ran: dict[str, set[str]] = {}
        self.load()

    def load(self) -> None:
        """Read what another process may have recorded."""
        raw = self.store.cache_get(NAMESPACE, KEY) or b""
        if raw == self.raw:
            return
        self.raw = raw
        self.calls, self.types, self.last = {}, {}, 0
        try:
            d = json.loads(zlib.decompress(raw)) if raw else {"tests": [], "calls": []}
            for a, b, states, commit, tests, n in d["calls"]:
                self.calls.setdefault((a, b), []).append([states, commit, [d["tests"][i] for i in tests], n])
                self.last = max(self.last, n)
            for owner, name, by, state, vals in d.get("types", []):
                self.types.setdefault((owner, name), {}).setdefault(by, {})[state] = [(k, c) for k, c in vals]
        except (ValueError, KeyError, TypeError, IndexError, zlib.error):  # damaged
            self.calls, self.types = {}, {}
        self._changed()

    def _changed(self) -> None:
        self.version += 1
        self.ran = {}  # function -> tests in which it was seen
        for (a, b), versions in self.calls.items():
            for _, _, tests, _ in versions:
                for i in (a, b) if tests else ():
                    self.ran.setdefault(i, set()).update(tests)

    def add(self, snap: Snapshot, record: dict, resolve: Resolve) -> dict[str, int]:
        """Merge one record. ``snap`` is the snapshot of the commit it names."""
        commit, tests, calls = check(record)
        types = check_types(record)
        new: dict[tuple[str, str], set[str]] = {}
        unknown = 0
        ids: dict[str, str | None] = {}
        for a, b, where in calls:
            for x in (a, b):
                if x not in ids:
                    ids[x] = resolve(snap, x)
            src, dst = ids[a], ids[b]
            if src is None or dst is None:
                unknown += 1
            elif src != dst:
                new.setdefault((src, dst), set()).update(tests[i] for i in where)
        states = States(snap)
        with self.store.atomic():
            self.load()
            self.last += 1
            for pair, seen in new.items():
                now, versions = states.pair(*pair), self.calls.setdefault(pair, [])
                for old in [v for v in versions if v[0] == now]:
                    seen |= set(old[2])
                    versions.remove(old)
                versions.append([now, commit, sorted(seen), self.last])
                del versions[:-VERSIONS]
            for owner, name, by, kind, cls in types:
                ids = [resolve(snap, x) for x in (owner, by, cls)]
                if None in ids or "::" not in ids[2] or name and ids[0] != owner:
                    continue
                n = snap.nodes[ids[1]]
                states_of = self.types.setdefault((ids[0], name), {}).setdefault(ids[1], {})
                vals = states_of.pop(state := digest(n.sig_hash, n.body_hash), [])
                states_of[state] = sorted({*vals, (kind, ids[2])})
                while len(states_of) > VERSIONS:
                    del states_of[next(iter(states_of))]
            while len(self.types) > MAX_TYPES:
                del self.types[next(iter(self.types))]
            if len(self.calls) > MAX_KEPT:
                newest = sorted(self.calls, key=lambda p: (-self.calls[p][-1][3], p))[:MAX_KEPT]
                self.calls = {p: self.calls[p] for p in newest}
            names = sorted({t for vs in self.calls.values() for v in vs for t in v[2]})
            at = {t: i for i, t in enumerate(names)}
            rows = [[*p, v[0], v[1], [at[t] for t in v[2]], v[3]] for p, vs in sorted(self.calls.items()) for v in vs]
            held = [[*k, by, state, vals] for k, bys in self.types.items() for by, states_of in bys.items() for state, vals in states_of.items()]
            self.raw = zlib.compress(json.dumps({"tests": names, "calls": rows, "types": held}, separators=(",", ":")).encode())
            self.store.cache_put(NAMESPACE, KEY, self.raw)
        self._changed()
        return {"calls": len(new), "unknown": unknown, "types": len(types)}

    def held(self, key: tuple[str, str], state: Callable[[str], str | None]) -> tuple[tuple[tuple[str, str], ...], bool]:
        """(what a function returned or an attribute held, does it date from before a change). ``state`` gives the
        digest that a function has now, or None if it is gone."""
        fresh: set[tuple[str, str]] = set()
        old: set[tuple[str, str]] = set()
        for by, states_of in self.types.get(key, {}).items():
            now = state(by)
            if now in states_of:
                fresh.update(states_of[now])
            elif now is not None:
                old.update(next(reversed(states_of.values())))
        return tuple(sorted(fresh or old)), bool(old) and not fresh

    def stale(self, snap: Snapshot) -> dict[tuple[str, str], list[str]]:
        """Recorded calls whose code has changed since -> what changed. Calls between nodes that are gone are left out."""
        states = States(snap)
        found = ((p, self.compare(snap, states, p)) for p in sorted(self.calls))
        return {p: x[1] for p, x in found if x and x[1]}

    def compare(self, snap: Snapshot, states: States, pair: tuple[str, str]) -> tuple[list, list[str]] | None:
        """The recorded version that fits best, and what differs from it. None if a node is gone."""
        if pair[0] not in snap.nodes or pair[1] not in snap.nodes:
            return None
        now = states.pair(*pair)
        diff = lambda v: [name for name, x, y in zip(PARTS, v[0], now) if x != y]  # noqa: E731
        best = min(reversed(self.calls[pair]), key=lambda v: len(diff(v)))
        return best, diff(best)

    def over(self, snap: Snapshot) -> Snapshot:
        edges = list(snap.edges)
        at = {(e.src, e.dst): i for i, e in enumerate(edges) if e.kind == EdgeKind.CALLS}
        states = States(snap)
        count = dict.fromkeys(("added", "confirmed", "stale", "gone"), 0)
        for pair in sorted(self.calls):
            found = self.compare(snap, states, pair)
            if found is None:
                count["gone"] += 1
                continue
            (_, commit, tests, _), changed = found
            seen: dict[str, Any] = {"commit": commit, "tests": tests[:SHOWN_TESTS], "tests_total": len(tests)}
            if changed:
                seen["stale"] = changed
                count["stale"] += 1
            i = at.get(pair)
            if i is not None:
                e, more = edges[i], {}
                if not changed:
                    count["confirmed"] += 1
                    more = {"confidence": max(e.confidence, CONFIRMED)}
                edges[i] = e.model_copy(update={"attrs": {**e.attrs, "runtime": seen}, **more})
            elif changed:
                edges.append(Edge(src=pair[0], dst=pair[1], kind=EdgeKind.CALLS, provenance=Provenance.HEURISTIC, confidence=HINT,
                                  evidence=f"observed in a run of {commit[:10]}; changed since: {', '.join(changed)}",
                                  attrs={"lines": [], "why": "observed before a change", "runtime": seen}))  # fmt: skip
            else:
                count["added"] += 1
                edges.append(Edge(src=pair[0], dst=pair[1], kind=EdgeKind.CALLS, provenance=Provenance.RUNTIME, confidence=1.0,
                                  evidence=f"observed in a run of {commit[:10]}", attrs={"runtime": seen}))  # fmt: skip
        stats = {**snap.stats, **{f"runtime_{k}": n for k, n in count.items()}}
        return snap.model_copy(update={"edges": edges, "stats": stats})
