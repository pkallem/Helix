"""What a symbol will look like once a writer's edit is applied to the version the reader has.

Comparing the two sides' versions directly mistakes everything one side added for something the other
removed. A removal is only that if the member was in the writer's *base* and is missing from its head.
So every check compares the reader's version with ``apply_delta(writer base, writer head, reader version)``,
which holds the reader's own additions and exactly the writer's edits. If the reader never touched the
symbol, the result is the writer's version.
"""

from __future__ import annotations

import hashlib
from typing import Any

from ..core.models import Node, Param, Signature
from .compat import same_value


def _pick(base: Any, head: Any, onto: Any) -> Any:
    return onto if head == base else head


def _ordered(base: list[str], head: list[str], onto: list[str]) -> list[str]:
    """Names after the edit: the writer's removals, additions and reordering applied to ``onto``."""
    names = [n for n in onto if n not in base or n in head]
    stay = [n for n in base if n in head and n in names]
    if stay != (wanted := [n for n in head if n in stay]):
        slots = iter(wanted)
        names = [next(slots) if n in stay else n for n in names]
    for i, n in enumerate(head):
        if n not in base and n not in names:
            before = next((p for p in reversed(head[:i]) if p in names), None)
            names.insert(names.index(before) + 1 if before else 0, n)
    return names


def _params(base: Signature, head: Signature, onto: Signature) -> list[Param]:
    b, h, o = ({p.name: p for p in s.params} for s in (base, head, onto))
    out = []
    for name in _ordered(list(b), list(h), list(o)):
        if name not in h or name not in o or name not in b:
            out.append(o[name] if name not in h else h[name] if name not in o or h[name] != b.get(name) else o[name])
            continue
        out.append(Param(**{k: _pick(getattr(b[name], k), getattr(h[name], k), getattr(o[name], k))
                            for k in Param.model_fields}))
    return out


def _signature(base: Signature | None, head: Signature | None, onto: Signature | None) -> Signature | None:
    if base is None or head is None or onto is None:
        return _pick(base, head, onto)
    gained, lost = set(head.raises) - set(base.raises), set(base.raises) - set(head.raises)
    return Signature(
        params=_params(base, head, onto), returns=_pick(base.returns, head.returns, onto.returns),
        raises=[r for r in onto.raises if r not in lost] + sorted(gained - set(onto.raises)),
        is_async=_pick(base.is_async, head.is_async, onto.is_async),
        decorators=_pick(base.decorators, head.decorators, onto.decorators))


def _fingerprint(base: str, head: str, onto: str) -> str:
    if head == base or onto == head:
        return onto
    return head if onto == base else "merged:" + hashlib.sha256(f"{onto}:{head}".encode()).hexdigest()[:16]


def apply_delta(base: Node | None, head: Node, onto: Node) -> Node:
    """``onto`` with the edit ``base -> head``. Without a base there is no edit to isolate: ``head``."""
    if base is None:
        return head
    names = _ordered(list(base.fields), list(head.fields), list(onto.fields))
    fields = {n: head.fields[n] if n in head.fields and head.fields[n] != base.fields.get(n) or n not in onto.fields
              else onto.fields[n] for n in names}
    signature = _signature(base.signature, head.signature, onto.signature)
    sig_hash = _fingerprint(base.sig_hash, head.sig_hash, onto.sig_hash)
    # Fields hold names and types, not defaults: only an edit that is visible in them can be seen to be there already.
    visible = (head.fields, head.signature) != (base.fields, base.signature)
    if visible and (fields, signature) == (onto.fields, onto.signature):
        sig_hash = onto.sig_hash  # the reader has everything the edit did
    return head.model_copy(update={
        "fields": fields, "signature": signature, "sig_hash": sig_hash,
        "body_hash": _fingerprint(base.body_hash, head.body_hash, onto.body_hash),
        "value": onto.value if same_value(base.value, head.value) else head.value,
    })


def commute(base: Node | None, a: Node, b: Node) -> bool:
    """Both edits only add members, and different ones, so either order gives the same type."""
    if base is None or not (a.fields and b.fields):
        return False
    old, x, y = base.fields, a.fields, b.fields
    grew = all(all(s.get(n) == t for n, t in old.items()) and len(s) > len(old) for s in (x, y))
    return grew and not (x.keys() & y.keys()) - old.keys()
