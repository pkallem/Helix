"""In-process client. The CLI, the MCP server and the HTTP server are all thin layers over it."""

from __future__ import annotations

import dataclasses
import functools
import json
import os
import subprocess
import threading
import time
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Iterator

from .. import __version__
from ..core.gitio import GitError
from ..core.models import (
    Assumption,
    Conflict,
    ConflictStatus,
    ContextPackage,
    Contract,
    Edge,
    Event,
    ImpactItem,
    InteractionCoverage,
    MemoryEntry,
    Node,
    Notification,
    ReadEntry,
    SchedulePlan,
    SemanticDiff,
    Snapshot,
    Transaction,
    TxState,
    VerificationReport,
    WriteEntry,
)
from ..conflict.coverage import interactions
from ..conflict.detector import TRUNK
from ..transactions.gitops import LockTimeout
from ..transactions.states import IllegalTransition
from ..verify.sandbox import IsolationUnavailable
from . import graphview
from .errors import HelixError
from .views import AckResult, AdoptedOrder, AdoptedSchedule, CommitResult, GraphView, Health, RepoInfo, SymbolDetail, TransactionDetail

if TYPE_CHECKING:
    from ..witness import WitnessReport
    from ..workspace import Workspace

HISTORY_BUDGET = 5.0  # seconds of first-time history analysis per call; a repeat continues from the cache
WORKTREE = "worktree:"  # a ref beginning with this means the uncommitted files; ':' is illegal in Git refs
# benchmark/results sits next to src/ in a checkout of Helix itself
BENCHMARK_FILE = Path(__file__).resolve().parents[3] / "benchmark" / "results" / "summary.json"


def find_root(start: str | Path = ".") -> Path:
    """The main checkout for ``start``, even from inside a linked worktree.

    Agents run inside their transaction's worktree, and all of them must reach the same store.
    """
    start = Path(start).resolve()
    if not start.is_dir():
        raise HelixError(f"no such directory: {start}", 404)
    p = subprocess.run(
        ["git", "rev-parse", "--path-format=absolute", "--git-common-dir", "--show-toplevel"],
        cwd=start, capture_output=True, text=True,
        env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")},  # set inside Git hooks
    )
    if p.returncode:
        raise HelixError(f"not inside a Git work tree: {start}")
    common, top = (Path(x) for x in p.stdout.splitlines()[:2])
    return common.parent if common.name == ".git" else top  # submodules keep their git dir elsewhere


def _op(fn: Callable) -> Callable:
    """Give both clients one error type."""

    @functools.wraps(fn)
    def wrapped(*a, **kw):
        try:
            return fn(*a, **kw)
        except HelixError:
            raise
        except KeyError as e:
            raise HelixError(f"not found: {e.args[0] if e.args else e}", 404) from e
        except IllegalTransition as e:
            raise HelixError(str(e), 409) from e
        except LockTimeout as e:
            raise HelixError(str(e), 423) from e
        except (ValueError, GitError, IsolationUnavailable) as e:
            raise HelixError(str(e)) from e

    return wrapped


def _entries(cls, items):
    if items is None:
        return None
    return [cls(symbol_id=i) if isinstance(i, str) else cls.model_validate(i) for i in items]


def to_trace(conflicts: list[Conflict]) -> list[InteractionCoverage]:
    """The suspected interactions a verification should trace."""
    return [i for c in conflicts for i in interactions(c)]


class LocalClient:
    def __init__(self, root: str | Path | None = None, workspace: "Workspace | None" = None,
                 benchmark_file: Path = BENCHMARK_FILE):
        if workspace is None:
            from ..workspace import Workspace

            workspace = Workspace(find_root(root or "."))
        self.ws = workspace
        self._benchmark = benchmark_file
        self._snap_lock = threading.Lock()

    def close(self) -> None:
        self.ws.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ------------------------------------------------------------------ helpers

    def snapshot(self, ref: str) -> Snapshot:
        # A page load asks for the same snapshot from several threads; analyse it once.
        with self._snap_lock:
            if ref.startswith(WORKTREE):
                return self.ws.engine.snapshot_worktree()
            return self.ws.engine.snapshot(ref)

    def _known(self, snap: Snapshot, ids: list[str]) -> list[str]:
        for i in ids:
            if i not in snap.nodes:
                raise HelixError(f"unknown symbol: {i}", 404)
        return ids

    def _tx(self, tx_id: str) -> Transaction:
        tx = self.ws.store.get(Transaction, tx_id)
        if tx is None:
            raise HelixError(f"unknown transaction: {tx_id}", 404)
        return tx

    def transaction_for(self, path: str | Path = ".") -> Transaction | None:
        """The active transaction whose worktree contains ``path``."""
        path = Path(path).resolve()
        for tx in self.ws.manager.list(True):
            if tx.worktree and path.is_relative_to(Path(tx.worktree).resolve()):
                return tx
        return None

    # --------------------------------------------------------------- repository

    @_op
    def health(self) -> Health:
        try:
            head = self.ws.git.head()
        except GitError:
            head = None
        return Health(ok=True, version=__version__, root=str(self.ws.git.root), head=head)

    @_op
    def repo(self) -> RepoInfo:
        snap = self.snapshot("HEAD")
        return RepoInfo(
            root=str(self.ws.git.root), head=self.ws.git.head(), branch=self.ws.git.branch(),
            nodes=dict(Counter(n.kind.value for n in snap.nodes.values())),
            edges=dict(Counter(e.kind.value for e in snap.edges)),
            languages=dict(Counter(n.language for n in snap.nodes.values()
                                   if n.kind.value == "file" and n.language)),
            errors=snap.errors, stats=snap.stats,
        )

    @_op
    def graph(self, ref: str = "HEAD", level: str = "file", focus: str | None = None, depth: int = 1,
              limit: int = 500) -> GraphView:
        return graphview.view(self.snapshot(ref), level, focus, depth, limit)

    @_op
    def symbols(self, q: str = "", ref: str = "HEAD", limit: int = 20) -> list[Node]:
        return self.ws.engine.search(self.snapshot(ref), q, limit)

    @_op
    def symbol(self, id: str, ref: str = "HEAD") -> SymbolDetail:
        snap, eng = self.snapshot(ref), self.ws.engine
        self._known(snap, [id])
        node = snap.nodes[id]
        where = self.ws.git.root if ref.startswith(WORKTREE) else ref
        return SymbolDetail(
            node=node,
            source=eng.source(where, node) if node.path else "",
            dependents=eng.impact(snap, [id]),
            dependencies=eng.dependencies(snap, [id]),
            tests=eng.tests_for(snap, [id]),
            contract=self.ws.contracts.current(id),
            history=self.track(id, "HEAD" if ref.startswith(WORKTREE) else ref),
        )

    @_op
    def impact(self, ids: list[str], ref: str = "HEAD", depth: int = 4) -> list[ImpactItem]:
        snap = self.snapshot(ref)
        return self.ws.engine.impact(snap, self._known(snap, ids), max_depth=depth)

    @_op
    def dependencies(self, ids: list[str], ref: str = "HEAD", depth: int = 2) -> list[ImpactItem]:
        snap = self.snapshot(ref)
        return self.ws.engine.dependencies(snap, self._known(snap, ids), max_depth=depth)

    @_op
    def diff(self, base: str, head: str = "HEAD") -> SemanticDiff:
        return self.ws.engine.diff(self.snapshot(base), self.snapshot(head))

    @_op
    def timeline(self, limit: int = 200, budget_s: float = HISTORY_BUDGET) -> list[dict[str, Any]]:
        """Rows with ``analyzed: False`` were not examined, which is not the same as unchanged. With
        ``boundary: True`` they never can be: the clone is shallow there."""
        return self.ws.machine.timeline(limit, budget_s=budget_s)

    @_op
    def track(self, id: str, ref: str = "HEAD", budget_s: float = HISTORY_BUDGET) -> list[dict[str, Any]]:
        """Ends with a ``history_truncated`` row when the origin was not reached, with ``boundary: True`` if
        that is because the clone is shallow."""
        return self._mark_boundary(self.ws.machine.track(id, ref, budget_s=budget_s))

    def _mark_boundary(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """``track`` and ``suspects`` stop at the edge of a shallow clone but say so only in prose."""
        git = self.ws.git
        listed = git.root / git.run("rev-parse", "--git-path", "shallow").strip()
        edge = set(listed.read_text().split()) if listed.is_file() else set()
        for r in rows:
            if r["sha"] in edge and (r.get("analyzed") is False or "history_truncated" in r.get("changes", ())):
                r["boundary"] = True
        return rows

    @_op
    def suspects(self, target: str, good: str, bad: str = "HEAD", budget_s: float = HISTORY_BUDGET
                 ) -> list[dict[str, Any]]:
        """Commits in good..bad ranked as places to look for a regression of a test or symbol. In rows with
        ``analyzed: False`` the score of 0 means nothing."""
        return self._mark_boundary(self.ws.machine.suspects(target, good, bad, budget_s=budget_s))

    @_op
    def hotspots(self, limit: int = 20) -> list[dict[str, Any]]:
        return self.ws.machine.hotspots(limit)

    @_op
    def drift(self, limit: int = 50, budget_s: float = HISTORY_BUDGET) -> dict[str, Any]:
        """``truncated`` means that the past was cut short, so the trend covers only the listed points."""
        return self.ws.machine.drift(limit=limit, budget_s=budget_s)

    @_op
    def cochange(self, limit: int = 100) -> list[Edge]:
        edges = self.ws.machine.co_change()
        return sorted(edges, key=lambda e: -e.confidence)[:limit]

    # ------------------------------------------------------------- transactions

    @_op
    def transactions(self, active_only: bool = False) -> list[Transaction]:
        return self.ws.manager.list(active_only)

    @_op
    def transaction(self, tx_id: str) -> TransactionDetail:
        return TransactionDetail(
            transaction=self._tx(tx_id),
            conflicts=self.ws.manager.conflicts(tx_id),
            notifications=self.ws.manager.notifications(tx_id, unacknowledged_only=False),
            reports=[r for r in self.reports() if tx_id in r.tx_ids],
        )

    @_op
    def waiting_for(self, tx_id: str) -> list[str]:
        """The open transactions behind the last decision; empty if the reason is its own work or the trunk."""
        self._tx(tx_id)
        return self.ws.manager.waiting_for(tx_id)

    @_op
    def register(self, agent_id: str, title: str, objective: str = "", base: str = "HEAD",
                 intended_writes: list | None = None, reads: list | None = None,
                 assumptions: list | None = None, validation_tests: list[str] | None = None,
                 depends_on: list[str] | None = None, priority: int = 0,
                 create_worktree: bool = True) -> Transaction:
        for d in depends_on or []:
            self._tx(d)
        return self.ws.manager.register(
            agent_id, title, objective=objective, base=base,
            intended_writes=_entries(WriteEntry, intended_writes), reads=_entries(ReadEntry, reads),
            assumptions=_entries(Assumption, assumptions), validation_tests=validation_tests,
            depends_on=depends_on, priority=priority, create_worktree=create_worktree,
        )

    @_op
    def declare(self, tx_id: str, reads: list | None = None, writes: list | None = None,
                assumptions: list | None = None, constraints: list[str] | None = None,
                expected_behavior: list[str] | None = None) -> Transaction:
        self._tx(tx_id)
        return self.ws.manager.declare(
            tx_id, reads=_entries(ReadEntry, reads), writes=_entries(WriteEntry, writes),
            assumptions=_entries(Assumption, assumptions), constraints=constraints,
            expected_behavior=expected_behavior,
        )

    @_op
    def observe(self, tx_id: str, head: str | None = None) -> Transaction:
        """Re-read the worktree. ``head`` names the commit instead when there is no worktree."""
        self._tx(tx_id)
        return self.ws.manager.observe(tx_id, head=head)

    @_op
    def propose(self, tx_id: str, verify: bool = True) -> Transaction:
        self._tx(tx_id)
        return self.ws.manager.propose(tx_id, verify=verify)

    @_op
    def commit(self, tx_id: str, target_branch: str | None = None) -> CommitResult:
        """Check ``committed``: the trunk may have moved and the change may have been sent back."""
        self._tx(tx_id)
        return CommitResult.of(self.ws.manager.commit(tx_id, target_branch))

    @_op
    def abort(self, tx_id: str, reason: str = "") -> Transaction:
        self._tx(tx_id)
        return self.ws.manager.abort(tx_id, reason)

    @_op
    def rebase(self, tx_id: str) -> Transaction:
        self._tx(tx_id)
        return self.ws.manager.rebase(tx_id)

    @_op
    def reopen(self, tx_id: str, reason: str) -> Transaction:
        """A person's decision about an escalated transaction. Not offered to agents over MCP."""
        self._tx(tx_id)
        return self.ws.manager.reopen(tx_id, reason)

    # ---------------------------------------------------- conflicts, coordination

    @_op
    def conflicts(self, tx: str | None = None) -> list[Conflict]:
        if tx:
            self._tx(tx)
        return self.ws.manager.conflicts(tx)

    @_op
    def conflict(self, id: str) -> Conflict:
        c = self.ws.manager.conflict(id)  # one that only the witness check knows is not in the store
        if c is None:
            raise HelixError(f"unknown conflict: {id}", 404)
        return c

    @_op
    def notifications(self, tx: str | None = None, unacknowledged_only: bool = True) -> list[Notification]:
        if tx:
            self._tx(tx)
            return self.ws.manager.notifications(tx, unacknowledged_only=unacknowledged_only)
        return [n for n in self.ws.store.all(Notification) if not (unacknowledged_only and n.acknowledged)]

    @_op
    def acknowledge(self, notification_id: str) -> AckResult:
        """A notice that was withdrawn meanwhile needs no answer any more, so that is not an error."""
        if not notification_id.startswith("ntf_"):
            raise HelixError(f"not a notification id: {notification_id}", 404)
        try:
            self.ws.manager.acknowledge(notification_id)
        except KeyError:
            return AckResult(status="already_resolved")
        return AckResult(status="acknowledged")

    @_op
    def contracts(self, symbol: str | None = None) -> list[Contract]:
        """Every version for one symbol, or the latest version of each contract."""
        if symbol:
            return self.ws.contracts.history(symbol)
        latest: dict[str, Contract] = {}
        for c in self.ws.store.all(Contract):
            if c.symbol_id not in latest or c.version > latest[c.symbol_id].version:
                latest[c.symbol_id] = c
        return sorted(latest.values(), key=lambda c: c.symbol_id)

    @_op
    def memory(self, q: str = "", symbols: list[str] | None = None, include_stale: bool = False,
               limit: int = 20) -> list[MemoryEntry]:
        # Commits made with plain Git do not pass through the manager, so judge freshness here.
        if self.ws.store.all(MemoryEntry):
            self.ws.memory.refresh(self.snapshot("HEAD"))
        return self.ws.memory.query(q, symbols=symbols, include_stale=include_stale, limit=limit)

    @_op
    def add_memory(self, entry: MemoryEntry | dict[str, Any]) -> MemoryEntry:
        return self.ws.memory.add(MemoryEntry.model_validate(entry))

    @_op
    def retire_memory(self, id: str, reason: str) -> None:
        if self.ws.store.get(MemoryEntry, id) is None:
            raise HelixError(f"unknown memory entry: {id}", 404)
        self.ws.memory.retire(id, reason)

    @_op
    def context(self, task: str, ref: str = "HEAD", seeds: list[str] | None = None,
                token_budget: int = 6000, tx_id: str | None = None) -> ContextPackage:
        if tx_id:
            self._tx(tx_id)
        return self.ws.context.build(task, ref=ref, seeds=seeds, token_budget=token_budget, tx_id=tx_id)

    @_op
    def lookup(self, what: str, tx_id: str | None = None, limit: int | None = None) -> str:
        """A symbol, or the symbols matching a few words, in a few lines. With ``tx_id`` it reads that worktree."""
        kw: dict[str, Any] = {} if limit is None else {"limit": limit}
        if tx_id and (tree := self._tx(tx_id).worktree):
            kw |= {"tree": tree, "label": tx_id}
        return self.ws.context.lookup(what, **kw)

    @_op
    def digest(self, tx_id: str, sync: bool = True) -> str:
        """What other changes mean for this transaction, each said once; empty if there is nothing new.
        With ``sync`` a landed change may be merged into the worktree first."""
        self._tx(tx_id)
        return self.ws.manager.digest(tx_id, sync=sync)

    @_op
    def schedule(self, tx_ids: list[str] | None = None, max_parallel: int = 4,
                 policy: str = "adaptive") -> SchedulePlan:
        txs = [self._tx(i) for i in tx_ids] if tx_ids is not None else self.ws.manager.list(True)
        return self.ws.scheduler.plan(txs, max_parallel=max_parallel, policy=policy)

    @_op
    def adopted_schedule(self) -> AdoptedSchedule:
        """The orders in force. A plan that was not adopted is not in here."""
        m = self.ws.manager
        active = {t.id for t in m.list(True)}
        return AdoptedSchedule(orders=[AdoptedOrder(tx_id=o.id, wait_for=[i for i in o.after if i in active],
                                                    adopted_at=o.adopted_at) for o in m.adopted_orders()])

    @_op
    def adopt_schedule(self, plan: SchedulePlan | dict[str, Any]) -> SchedulePlan:
        """Make a plan binding for who goes first. ``schedule`` alone changes nothing.

        From then on, where two of its transactions overlap, the one that waits is told to adapt and what for,
        and unread notices to the one that goes first are withdrawn. It starts, stops and blocks nothing.
        """
        plan = SchedulePlan.model_validate(plan)
        after = {t.tx_id: t.wait_for for t in plan.tasks}
        if not after or len(after) != len(plan.tasks):
            raise HelixError("a plan needs at least one task, and each transaction only once")
        for i in after:
            if (state := self._tx(i).state) not in ACTIVE_STATES:
                raise HelixError(f"this plan is out of date: {i} is {state.value}. Make a new one", 409)
        for i in {w for ws in after.values() for w in ws}:
            self._tx(i)
        left = dict(after)
        while ready := [i for i, ws in left.items() if not set(ws) & set(left)]:
            for i in ready:
                del left[i]
        if left:
            raise HelixError(f"these transactions wait for each other: {', '.join(sorted(left))}")
        self.ws.manager.adopt(plan)
        return plan

    @_op
    def verify(self, tx_ids: list[str]) -> VerificationReport:
        if len(tx_ids) not in (1, 2) or len(set(tx_ids)) != len(tx_ids):
            raise HelixError("verify takes one transaction, or two different ones")
        txs = [self._tx(i) for i in tx_ids]
        run = self.ws.verifier.verify_pair if len(txs) == 2 else self.ws.verifier.verify_against
        among = set(tx_ids) if len(txs) == 2 else {tx_ids[0], TRUNK}
        found = [c for c in self.ws.manager.conflicts(tx_ids[0])
                 if {c.tx_a, c.tx_b} == among and c.status != ConflictStatus.RESOLVED]
        report = run(*txs, interactions=[*to_trace(found), *(i for t in txs for i in self.ws.manager.trace_targets(t))])
        if self.ws.store.get(VerificationReport, report.id) is None:
            self.ws.store.put(report)
        return report

    def witness_terms(self) -> str:
        """What the witness check sends to whom and what it may cost. Say it before the first request."""
        w = self.ws.witness
        if w is None:
            return "The witness check is off."
        cfg, who = w.config, type(w.provider).__name__
        return (f"The witness check sends source code to {who.removesuffix('Provider')} (model {cfg.model}), under your account "
                "there: titles, tasks and patches of the open changes, and the program with them merged. Files that Git "
                "ignores and files that look like they hold secrets are left out, but that is no guarantee. "
                f"Cost: at most {cfg.check_usd:.2f} USD per check and {cfg.total_usd:.2f} USD for this repository in all; "
                f"{w.spent():.4f} USD used so far.")

    @_op
    def check_witnesses(self) -> list[WitnessReport]:
        """One round of the witness check, if ``WorkspaceConfig.witness`` enables it. It is advice."""
        return self.ws.manager.check_witnesses()

    @_op
    def use_test_policy(self, policy: str) -> None:
        """auto, selective or full, for every later verification of this client."""
        v = self.ws.verifier
        v.config = dataclasses.replace(v.config, policy=policy, always_full=False)

    @_op
    def record_coverage(self, ref: str = "HEAD", timeout: float | None = None) -> dict[str, Any]:
        """Run the full suite once and remember what each test executes, for suites too slow to run each time."""
        return self.ws.verifier.record_coverage(ref, timeout)

    @_op
    def reports(self) -> list[VerificationReport]:
        return self.ws.store.all(VerificationReport)

    # ------------------------------------------------------------------- events

    @_op
    def events(self, after: int = 0, limit: int = 500) -> list[Event]:
        return self.ws.store.events(after, limit)

    def last_seq(self) -> int:
        seq = 0
        while batch := self.ws.store.events(seq, 5000):
            seq = batch[-1].seq
        return seq

    def stream(self, after: int = 0, poll: float = 0.5, stop: Callable[[], bool] | None = None
               ) -> Iterator[Event]:
        """Follow the event log. It lives in SQLite, so events from other processes arrive too.

        ``after=-1`` starts at the present.
        """
        after = self.last_seq() if after < 0 else after
        while not (stop and stop()):
            batch = self.events(after)
            for e in batch:
                after = e.seq
                yield e
            if not batch:
                time.sleep(poll)

    @_op
    def benchmark(self) -> dict[str, Any]:
        try:
            return json.loads(self._benchmark.read_text())
        except (OSError, ValueError):
            return {"available": False}


ACTIVE_STATES = frozenset(set(TxState) - {TxState.COMMITTED, TxState.ABORTED})
OPEN_CONFLICTS = frozenset(set(ConflictStatus) - {ConflictStatus.RESOLVED, ConflictStatus.VERIFIED_COMPATIBLE})
