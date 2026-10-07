"""Following one symbol id across a semantic diff, in either direction."""

from __future__ import annotations

from ..core.models import SemanticDiff, Snapshot


def _follow(sid: str, moves: dict[str, str], target: Snapshot) -> tuple[str | None, float]:
    """Direct mapping first, then through a renamed or moved container (class or file)."""
    if sid in moves and moves[sid] in target.nodes:
        return moves[sid], 1.0
    if sid in target.nodes:
        return sid, 1.0
    head = sid
    while True:
        cut = max(head.rfind("."), head.rfind("::")) if "::" in head else -1
        if cut < 0:
            return None, 0.0
        head = head[:cut]
        if head in moves:
            candidate = moves[head] + sid[len(head):]
            if candidate in target.nodes:
                return candidate, 0.9


def renames(diff: SemanticDiff, files: list[tuple[str, str, str | None]] = ()) -> dict[str, str]:
    """old id -> new id. Git's file renames fill in what the semantic diff did not report."""
    out = {old: new for st, new, old in files if st == "R" and old}
    out.update({c.symbol_id: c.new_symbol_id for c in diff.changes
                if c.new_symbol_id and c.new_symbol_id != c.symbol_id})
    return out


def forward(sid: str, diff: SemanticDiff, head: Snapshot, files=()) -> tuple[str | None, float]:
    """What ``sid`` (an id in diff.base) is called in ``head``."""
    return _follow(sid, renames(diff, files), head)


def backward(sid: str, diff: SemanticDiff, base: Snapshot, files=()) -> tuple[str | None, float]:
    """What ``sid`` (an id in diff.head) was called in ``base``."""
    return _follow(sid, {new: old for old, new in renames(diff, files).items()}, base)


def resolve(text: str, snap: Snapshot, limit: int = 5) -> list[str]:
    """Symbol ids meant by an id, a pytest node id, a qualified name or a bare name. More than one
    result means the text is ambiguous; the caller decides what to do about that."""
    text = text.strip()
    if text in snap.nodes:
        return [text]
    path, *rest = text.split("[", 1)[0].split("::")
    as_id = f"{path}::{'.'.join(rest)}" if rest else path
    if as_id in snap.nodes:
        return [as_id]
    if rest or not text:
        return []
    for match in (lambda n: n.qualname == text, lambda n: n.name == text,
                  lambda n: n.path == n.id and n.id.endswith("/" + text)):
        found = sorted(n.id for n in snap.nodes.values() if match(n))
        if found:
            return found[:limit]
    return []
