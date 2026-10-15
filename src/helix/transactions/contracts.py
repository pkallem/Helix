"""Versioned interface contracts of symbols, so that agents can see what was promised and when it changed."""

from __future__ import annotations

from ..conflict.compat import compare_fields, compare_signatures
from ..core.models import Contract, Provenance, Snapshot
from ..core.store import Store


class ContractRegistry:
    def __init__(self, store: Store, engine):
        self.store, self.engine = store, engine

    def publish(self, symbol_id: str, snap: Snapshot | str = "HEAD", behaviors: list[str] | None = None,
                checks: list[str] | None = None, owner_tx: str | None = None) -> Contract:
        """Record the interface ``symbol_id`` has in ``snap``. Unchanged contracts are not versioned again.

        Omitted ``behaviors`` and ``checks`` carry over from the previous version.
        """
        if isinstance(snap, str):
            snap = self.engine.snapshot(snap)
        node = snap.nodes.get(symbol_id)
        if node is None:
            raise KeyError(symbol_id)
        with self.store.atomic():
            last = self.current(symbol_id)
            new = Contract(
                symbol_id=symbol_id, version=last.version + 1 if last else 1, commit=snap.ref,
                signature=node.signature, fields=node.fields, sig_hash=node.sig_hash,
                behaviors=behaviors if behaviors is not None else (last.behaviors if last else []),
                checks=checks if checks is not None else (last.checks if last else []),
                # the interface is read from code; clauses in prose are only somebody's word
                provenance=Provenance.DECLARED if behaviors else Provenance.AST, owner_tx=owner_tx,
            )
            if last and (last.sig_hash, last.behaviors, last.checks) == (new.sig_hash, new.behaviors, new.checks):
                return last
            self.store.put(new)
            self.store.emit("contract.published", symbol_id, version=new.version, tx=owner_tx)
            return new

    def history(self, symbol_id: str) -> list[Contract]:
        return sorted((c for c in self.store.all(Contract) if c.symbol_id == symbol_id), key=lambda c: c.version)

    def current(self, symbol_id: str) -> Contract | None:
        return next(iter(reversed(self.history(symbol_id))), None)

    @staticmethod
    def compare(old: Contract, new: Contract) -> list[str]:
        """What code relying on ``old`` can no longer rely on. Empty means backwards compatible."""
        out = compare_signatures(old.signature, new.signature) + compare_fields(old.fields, new.fields)
        return out + [f"no longer promises: {b}" for b in old.behaviors if b not in new.behaviors]
