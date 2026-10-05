"""Graph views of a snapshot: adjacency for impact queries and an export to networkx."""

from __future__ import annotations

from collections import defaultdict
from typing import Iterable

import networkx as nx

from ..core.models import Edge, EdgeKind, ImpactItem, NodeKind, Snapshot

# "a depends on b" is the edge direction for every kind except HANDLES (function -> endpoint):
# an endpoint depends on its handler. Containment and co-change are not dependencies.
NOT_DEPENDENCY = (EdgeKind.CONTAINS, EdgeKind.CO_CHANGES)


def to_networkx(snap: Snapshot) -> nx.MultiDiGraph:
    g = nx.MultiDiGraph(ref=snap.ref)
    for n in snap.nodes.values():
        g.add_node(n.id, kind=n.kind.value, name=n.name, path=n.path, language=n.language, complexity=n.complexity, public=n.is_public)
    for e in snap.edges:
        g.add_edge(e.src, e.dst, key=e.kind.value, kind=e.kind.value, provenance=e.provenance.value, confidence=e.confidence, evidence=e.evidence)
    return g


class Adjacency:
    def __init__(self, snap: Snapshot):
        self.nodes = snap.nodes
        self.dependents: dict[str, list[tuple[str, Edge]]] = defaultdict(list)
        self.dependencies: dict[str, list[tuple[str, Edge]]] = defaultdict(list)
        self.children: dict[str, list[str]] = defaultdict(list)
        for e in snap.edges:
            if e.kind == EdgeKind.CONTAINS:
                self.children[e.src].append(e.dst)
            elif e.kind not in NOT_DEPENDENCY:
                a, b = (e.dst, e.src) if e.kind == EdgeKind.HANDLES else (e.src, e.dst)
                self.dependencies[a].append((b, e))
                self.dependents[b].append((a, e))

    def expand(self, ids: Iterable[str]) -> set[str]:
        """Changing a file, directory or class means changing what is inside it."""
        out: set[str] = set()
        todo = [i for i in ids if i in self.nodes]
        while todo:
            i = todo.pop()
            if i not in out:
                out.add(i)
                todo += self.children.get(i, ())
        return out

    def reach(self, seeds: Iterable[str], forward: bool, max_depth: int, min_confidence: float = 0.0) -> list[ImpactItem]:
        """Best path by product of confidences, at most max_depth edges; ties go to the shorter path."""
        adj = self.dependencies if forward else self.dependents
        asked = [s for s in seeds if s in self.nodes]
        start = self.expand(asked)
        best: dict[str, tuple[float, tuple[str, ...]]] = {s: (1.0, (s,)) for s in start}
        frontier = {s: best[s] for s in sorted(start)}
        for _ in range(max_depth):
            nxt: dict[str, tuple[float, tuple[str, ...]]] = {}
            for node, (conf, path) in frontier.items():
                # A file reached through one of its imports is affected, but that does not make
                # everything importing that file affected. Only seeds spread at file level.
                if len(path) > 1 and self.nodes[node].kind in (NodeKind.FILE, NodeKind.PACKAGE):
                    continue
                for other, e in adj.get(node, ()):
                    c = conf * e.confidence
                    if c < min_confidence or other in start or other not in self.nodes:
                        continue
                    old = nxt.get(other) or best.get(other)
                    if old is None or c > old[0] + 1e-12:
                        nxt[other] = (c, (*path, other))
            best.update(nxt)
            frontier = nxt
        items = [ImpactItem(symbol_id=i, distance=len(p) - 1, confidence=round(c, 4), path=list(p)) for i, (c, p) in best.items() if i not in start]
        return sorted(items, key=lambda x: (x.distance, -x.confidence, x.symbol_id))
