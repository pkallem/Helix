"""A Workspace built from the contract, with a hand-made snapshot. Lets the interface layer be tested for
its own behaviour (validation, errors, streaming, exit codes) apart from the analysis behind it."""

from __future__ import annotations

import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

from helix.core.gitio import Git
from helix.verify.engine import VerifyConfig
from helix.transactions.basis import Basis, evidence
from helix.transactions.states import ScheduleOrder
from helix.workspace import WorkspaceConfig
from helix.core.models import (
    InteractionCoverage,
    Conflict, ConflictKind, ConflictStatus, ContextPackage, Contract, Edge, EdgeKind, ImpactItem, Node,
    NodeKind, Notification, ScheduledTask, SchedulePlan, SemanticDiff, Signature, Snapshot, Transaction,
    TxState, VerificationReport,
)
from helix.core.store import Store


def make_repo(path: Path, files: dict[str, str]) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (path / name).parent.mkdir(parents=True, exist_ok=True)
        (path / name).write_text(text)
    for cmd in (["init", "-q", "-b", "main"], ["config", "user.email", "t@example.com"],
                ["config", "user.name", "T"], ["add", "."], ["commit", "-qm", "first"]):
        subprocess.run(["git", *cmd], cwd=path, check=True, capture_output=True)
    return path


def snapshot(ref="c0") -> Snapshot:
    def fn(path, name):
        return Node(id=f"{path}::{name}", kind=NodeKind.FUNCTION, name=name, path=path, qualname=name,
                    language="python", start_line=1, end_line=2, signature=Signature(), sig_hash="s")

    def file(path):
        return Node(id=path, kind=NodeKind.FILE, name=path, path=path, language="python")

    nodes = [file("a.py"), file("b.py"), fn("a.py", "price"), fn("b.py", "total"), fn("b.py", "tax"),
             Node(id="package:requests", kind=NodeKind.PACKAGE, name="requests")]
    edges = [
        Edge(src="b.py::total", dst="a.py::price", kind=EdgeKind.CALLS, confidence=0.6),
        Edge(src="b.py::tax", dst="a.py::price", kind=EdgeKind.CALLS, confidence=0.9),
        Edge(src="b.py", dst="package:requests", kind=EdgeKind.IMPORTS),
        Edge(src="b.py", dst="b.py::total", kind=EdgeKind.CONTAINS),
    ]
    return Snapshot(ref=ref, nodes={n.id: n for n in nodes}, edges=edges, stats={"seconds": 0.0})


class Engine:
    def __init__(self, git):
        self.git = git

    def snapshot(self, ref="HEAD"):
        return snapshot(self.git.resolve(ref))

    def snapshot_worktree(self, path=None, label="work"):
        return snapshot(f"worktree:{label}")

    def diff(self, base, head):
        return SemanticDiff(base=base.ref, head=head.ref)

    def impact(self, snap, ids, max_depth=4, min_confidence=0.2):
        return [ImpactItem(symbol_id=e.src, distance=1, confidence=e.confidence) for e in snap.edges
                if e.dst in ids]

    def dependencies(self, snap, ids, max_depth=2):
        return [ImpactItem(symbol_id=e.dst, distance=1, confidence=e.confidence) for e in snap.edges
                if e.src in ids]

    def tests_for(self, snap, ids):
        return ["test_a.py::test_price"]

    def search(self, snap, query, limit=20):
        return [n for n in snap.nodes.values() if query in n.id][:limit]

    def source(self, ref_or_path, node):
        return "def price(): ..."


class Machine:
    def timeline(self, limit=200, budget_s=60):
        return [{"sha": "c0", "subject": "evil \x1b[2J subject", "breaking": 0, "analyzed": True, "truncated": False},
                {"sha": "c1", "subject": "old", "analyzed": False, "truncated": True}][:limit]

    def suspects(self, test_or_symbol, good, bad, limit=200, budget_s=120):
        return [{"sha": "c1", "subject": "likely", "score": 0.7, "analyzed": True, "reasons": ["body change"]},
                {"sha": "c2", "subject": "UNSEEN", "score": 0.0, "analyzed": False, "reasons": ["not analysed"]}]

    def track(self, symbol_id, ref="HEAD", **limits):
        return [{"sha": "c0", "symbol_id": symbol_id, "changes": ["body"]},
                {"sha": "c9", "symbol_id": symbol_id, "changes": ["history_truncated"], "detail": "stopped after 3",
                 "truncated": True}]

    def co_change(self, min_support=3, limit_commits=1000):
        return []

    def drift(self, rules=None, limit=50, budget_s=60):
        return {"mode": "coupling", "points": [], "current": [], "introduced": [], "resolved": [], "trend": None,
                "commits_analyzed": 1, "truncated": True}

    def hotspots(self, limit=20):
        return []


class Manager:
    """Registering a second writer of a symbol creates a conflict and a critical notification for the first."""

    def __init__(self, store, git):
        self.store, self.git, self.observed = store, git, []

    def register(self, agent_id, title, objective="", base="HEAD", intended_writes=None, reads=None,
                 assumptions=None, validation_tests=None, depends_on=None, priority=0, create_worktree=True):
        tx = Transaction(agent_id=agent_id, title=title, objective=objective, base_commit=self.git.resolve(base),
                         intended_writes=intended_writes or [], read_set=reads or [],
                         assumptions=assumptions or [], depends_on=depends_on or [], state=TxState.ACTIVE)
        if create_worktree:
            wt = self.git.root / ".helix-state" / "worktrees" / tx.id
            tx.worktree, tx.branch = str(wt), f"rg/{tx.id}"
            self.git.worktree_add(wt, base, tx.branch)
        mine = {w.symbol_id for w in tx.intended_writes}
        for other in self.list(True):
            shared = sorted(mine & {w.symbol_id for w in other.intended_writes})
            if shared:
                c = Conflict(tx_a=tx.id, tx_b=other.id, kind=ConflictKind.WRITE_WRITE, risk=0.8, symbols=shared,
                             status=ConflictStatus.DETECTED, explanation=f"both write {shared[0]}")
                self.store.put(c)
                self.store.put(Notification(tx_id=other.id, conflict_id=c.id, severity="critical",
                                            message=f"{agent_id} also writes {shared[0]}", action="coordinate"))
        self.store.put(tx)
        self.store.emit("tx.registered", tx.id, title=title)
        return tx

    def _set(self, tx_id, **kw):
        tx = self.store.get(Transaction, tx_id).model_copy(update=kw)
        self.store.put(tx)
        return tx

    def declare(self, tx_id, reads=None, writes=None, assumptions=None, constraints=None, expected_behavior=None):
        return self._set(tx_id, intended_writes=writes or [], assumptions=assumptions or [])

    def observe(self, tx_id, head=None):
        self.observed.append(tx_id)
        return self.get(tx_id)

    def propose(self, tx_id, verify=True):
        bad = self.conflicts(tx_id)
        return self._set(tx_id, state=TxState.NEEDS_REVISION if bad else TxState.APPROVED)

    def commit(self, tx_id, target_branch=None):
        if self.get(tx_id).state != TxState.APPROVED:
            raise ValueError("only an approved transaction can be committed")
        return self._set(tx_id, state=TxState.COMMITTED)

    def abort(self, tx_id, reason=""):
        return self._set(tx_id, state=TxState.ABORTED, decision_reason=reason)

    def rebase(self, tx_id):
        return self.get(tx_id)

    def list(self, active_only=False):
        done = (TxState.COMMITTED, TxState.ABORTED)
        return [t for t in self.store.all(Transaction) if not (active_only and t.state in done)]

    def get(self, tx_id):
        return self.store.get(Transaction, tx_id)

    def notifications(self, tx_id, unacknowledged_only=True):
        return [n for n in self.store.all(Notification)
                if n.tx_id == tx_id and not (unacknowledged_only and n.acknowledged)]

    def digest(self, tx_id, sync=True):
        self.digested = [*getattr(self, "digested", []), (tx_id, sync)]
        return "\n".join(n.message for n in self.notifications(tx_id) if n.conflict_id)

    def waiting_for(self, tx_id):
        return [t.id for t in self.list(True) if t.id != tx_id]

    def trace_targets(self, tx, snap=None):
        return []

    def rests_on(self, tx, report, snap=None):
        return Basis(*evidence(tx.id, report))

    def conflict(self, conflict_id):
        return self.store.get(Conflict, conflict_id)

    def adopted_orders(self):
        plan = getattr(self, "adopted", None)
        return [ScheduleOrder(id=t.tx_id, after=t.wait_for) for t in plan.tasks] if plan else []

    def adopt(self, plan):
        self.adopted = plan

    def acknowledge(self, notification_id):
        if self.store.get(Notification, notification_id) is None:
            raise KeyError(notification_id)
        self.store.put(self.store.get(Notification, notification_id).model_copy(update={"acknowledged": True}))

    def conflicts(self, tx_id=None):
        return [c for c in self.store.all(Conflict) if tx_id in (None, c.tx_a, c.tx_b)]


class Memory:
    def __init__(self, store):
        self.store = store

    def add(self, entry):
        if not entry.evidence:
            raise ValueError("evidence is required")
        self.store.put(entry)
        return entry

    def refresh(self, snap):
        return []

    def query(self, text="", symbols=None, include_stale=False, limit=20):
        from helix.core.models import MemoryEntry

        return [e for e in self.store.all(MemoryEntry) if e.status != "retired"][:limit]

    def retire(self, id, reason):
        from helix.core.models import MemoryEntry

        self.store.put(self.store.get(MemoryEntry, id).model_copy(update={"status": "retired"}))


class Verifier:
    delay = 0.0

    def __init__(self):
        self.config = VerifyConfig()

    def record_coverage(self, ref="HEAD", timeout=None):
        return {"commit": "c" * 40, "tests": 0 if timeout else 3, "seconds": 1.0, "finished": not timeout}

    def verify_pair(self, a, b, extra_checks=None, interactions=None):
        time.sleep(self.delay)
        self.asked = interactions
        seen = [InteractionCoverage(writer_tx=a.id, reader_tx=b.id, changed_symbol="a.py::price", reader_symbol=f"b.py::{n}",
                                    covered=covered) for n, covered in (("ran", True), ("lost", None), ("idle", False))]
        return VerificationReport(tx_ids=[a.id, b.id], verdict="verified_regression", regressions=["t::x"],
                                  notes=[f"basis: policy {self.config.policy}", "other"], interactions=seen)

    def verify_against(self, tx, target="HEAD", interactions=None):
        time.sleep(self.delay)
        own = InteractionCoverage(writer_tx=tx.id, reader_tx=tx.id, changed_symbol="a.py::price", reader_symbol="a.py::price",
                                  covered=True)
        return VerificationReport(tx_ids=[tx.id], verdict="verified_compatible", interactions=[own])


def workspace(root: Path, config: WorkspaceConfig | None = None, db: str | Path | None = None):
    git, store = Git(root), Store(db or root / ".helix-state" / "genome.db")
    return SimpleNamespace(
        config=config or WorkspaceConfig(), git=git, store=store, close=store.close, engine=Engine(git), machine=Machine(), memory=Memory(store),
        manager=Manager(store, git), verifier=Verifier(),
        contracts=SimpleNamespace(current=lambda s: None, history=lambda s: [Contract(symbol_id=s)]),
        context=SimpleNamespace(build=lambda task, ref="HEAD", seeds=None, token_budget=6000, tx_id=None:
                                ContextPackage(task=task, commit="c0", rendered=f"context for {task}",
                                               omitted=25, omitted_items=[f"symbol: d.py::d{i}" for i in range(25)],
                                               token_budget=token_budget),
                                lookup=lambda what, tree=None, label="", limit=700: f"{what} in {label or 'HEAD'}"[:limit]),
        scheduler=SimpleNamespace(plan=lambda txs, max_parallel=4, policy="adaptive": SchedulePlan(
            tasks=[ScheduledTask(tx_id=t.id, wave=0, mode="optimistic") for t in txs], waves=1)),
    )
