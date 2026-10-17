"""Reduce a snapshot to a graph small enough to draw."""

from __future__ import annotations

from collections import defaultdict

from ..core.models import Edge, EdgeKind, Node, NodeKind, Snapshot
from .errors import HelixError
from .views import GraphView


def _file_level(snap: Snapshot) -> tuple[dict[str, Node], list[Edge]]:
    """Collapse symbols into their files. Nodes outside any file (packages, endpoints) stay."""
    nodes = {i: n for i, n in snap.nodes.items() if n.kind == NodeKind.FILE or not n.path}

    def owner(sid: str) -> str | None:
        n = snap.nodes.get(sid)
        if n is None:
            return None
        return n.path if n.path in nodes else (sid if sid in nodes else None)

    merged: dict[tuple[str, str, EdgeKind], Edge] = {}
    for e in snap.edges:
        a, b = owner(e.src), owner(e.dst)
        if a is None or b is None or a == b or e.kind == EdgeKind.CONTAINS:
            continue
        key = (a, b, e.kind)
        old = merged.get(key)
        count = (old.attrs["count"] if old else 0) + 1
        best = old if old and old.confidence >= e.confidence else e  # keep the strongest evidence
        merged[key] = Edge(
            src=a, dst=b, kind=e.kind, provenance=best.provenance, confidence=best.confidence,
            evidence=best.evidence, attrs={"count": count},
        )
    return nodes, list(merged.values())


def view(snap: Snapshot, level: str = "file", focus: str | None = None, depth: int = 1,
         limit: int = 500) -> GraphView:
    if level not in ("file", "symbol"):
        raise HelixError("level must be 'file' or 'symbol'")
    if level == "file":
        nodes, edges = _file_level(snap)
    else:
        nodes, edges = snap.nodes, [e for e in snap.edges if e.src in snap.nodes and e.dst in snap.nodes]
    near: dict[str, set[str]] = defaultdict(set)
    for e in edges:
        near[e.src].add(e.dst)
        near[e.dst].add(e.src)

    if focus:
        if focus not in nodes:
            if level == "file" and focus in snap.nodes and snap.nodes[focus].path in nodes:
                focus = snap.nodes[focus].path
            else:
                raise HelixError(f"unknown symbol: {focus}", 404)
        keep, frontier = {focus: 0}, [focus]
        for d in range(1, depth + 1):
            frontier = sorted({m for n in frontier for m in near[n] if m not in keep})
            keep.update(dict.fromkeys(frontier, d))
        ranked = sorted(keep, key=lambda i: (keep[i], -len(near[i]), i))
    else:
        ranked = sorted(nodes, key=lambda i: (-len(near[i]), i))  # hubs first when we must cut
    kept = set(ranked[:limit])
    return GraphView(
        nodes=[nodes[i] for i in ranked[:limit]],
        edges=[e for e in edges if e.src in kept and e.dst in kept],
        truncated=len(ranked) > limit,
    )
