"""Transactions: semantic optimistic concurrency control over Git worktrees.

Policy: **first committer wins**. Transactions run in parallel without locks. Whoever commits first
defines the trunk, and every other transaction has to be valid against that trunk before it can commit
(backward validation in ``propose`` and ``commit``). Right after a commit the remaining active
transactions are checked against the new trunk and only those really affected are told (forward
validation). Between two open transactions nobody has won yet, so a conflict stops a proposal only if the
other side is already approved; otherwise the other side gets a warning.

Decisions of ``propose``

- *approved*: valid against one exact trunk head, and no approved peer objects.
- *needs_revision*: this transaction must adapt. It conflicts with the trunk, or fails on its own.
- *deferred*: it conflicts with an approved peer, or a prerequisite is open. It cannot adapt to code that
  is not on the trunk yet, so it waits for that transaction to commit or abort.
- *escalated*: several revisions in a row failed, the combination with an approved peer fails and nothing
  says which side is wrong, or a serious suspicion could not be checked by running anything.

Integrity: propose freezes the worktree in a commit, and that commit is what is analysed, tested and
merged. The approval names the resulting tree, and commit publishes exactly that tree or validates again.
``Transaction.evidence`` says what an approval rests on: "tested" (a passing test executed code that this
change touches), "suite_only" (tests passed, but none is known to have executed any of it) or "untested".
Only what changed since ``base_commit`` belongs to a transaction, and that commit has to be on the target branch.

After a crash: the order is always journal, Git, store. Moving a branch with its checkout is journalled by ``carry``,
the work after a transaction ended by ``Pending``. Every public operation first completes what a dead process left
(``_tidy``) and tells the owner. Nobody waits for something that can no longer happen: whenever a transaction stops
being approved, whoever waits for it is released in the same database transaction (``_set_state``), and a decision to
wait is only stored if the other side is still worth waiting for (``_settle``).

Concurrency: document updates use ``Store.atomic``. Long work (detection, tests) runs outside it, under a
file lock per transaction, and re-reads the state before it writes. Commits are serialised by one more
file lock and finish with a compare-and-swap of the branch, which also covers people using plain Git. A third lock
guards the short moments in which checkouts change. Locks are taken in this order: transaction, commit, checkout.
"""

from __future__ import annotations

import hashlib
import re
import time
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from ..conflict.coverage import RULES, Outcome, clears, interactions, outcome
from ..conflict.detector import TRUNK
from ..core.gitio import Git, GitError
from ..core.models import (
    Assumption,
    AssumptionKind,
    ChangeKind,
    Conflict,
    ConflictKind,
    ConflictStatus,
    Evidence,
    InteractionCoverage,
    MemoryEntry,
    MemoryKind,
    Node,
    NodeKind,
    Notification,
    Provenance,
    ReadEntry,
    SchedulePlan,
    Signal,
    Snapshot,
    Source,
    Transaction,
    TxState,
    VerificationReport,
    WriteEntry,
)
from ..core.store import Store
from ..genome.linker import is_test_path
from . import basis, carry, gitops, notices
from .basis import Basis
from .contracts import ContractRegistry
from .states import (
    TERMINAL,
    TRANSITIONS,
    ConflictMark,
    Digest,
    DirtyWorktree,
    IllegalTransition,
    NoticeMark,
    Pending,
    RuntimeTrace,
    ScheduleOrder,
    Tell,
    Trash,
    Trunk,
    Validation,
)
from .witnesses import KEY as WITNESS
from .witnesses import Witnesses

if TYPE_CHECKING:
    from ..witness import WitnessChecker, WitnessReport
    from ..workspace import ClientConfig

CLOSED = (ConflictStatus.RESOLVED, ConflictStatus.VERIFIED_COMPATIBLE)
RUNNING = (TxState.PROPOSED, TxState.VALIDATING)
WAITING = (TxState.DEFERRED, TxState.ESCALATED)


class LookAgain(Exception):
    """Something a decision was about to rest on has changed."""


@dataclass
class ManagerConfig:
    contracts: bool = True  # publish interface contracts, and run executable assumptions as checks
    # Tell the others what a commit means for them. Off, they find out when they propose; validation
    # before a commit is not optional and stays on.
    forward_validation: bool = True
    # Suspicions at least this strong are checked by running the pair. None: whatever the detector reports.
    verify_risk: float | None = None
    clearing_rule: str = "always"  # when a compatible run closes a suspicion, see conflict.coverage.clears
    test_requests: bool = False  # ask for a test of an open interaction: designed, not built, so True is refused
    notify_risk: float = 0.45  # unconfirmed suspicions weaker than this are recorded and not announced
    escalate_risk: float = 0.6  # suspicions this strong need evidence before approval
    max_failures: int = 3  # failed revisions in a row before a person is asked
    max_repeats: int = 5  # the same for proposing rejected content again without changing it
    max_pairs: int = 3  # pair runs per proposal, strongest first
    lock_timeout: float = 900.0
    trash_seconds: float = 600.0  # how long the files of a closed worktree stay in .helix-state/trash
    trash_seconds_ignored: float = 7 * 86400.0  # the same if it had ignored files that are not caches
    witness_delay: float = 20.0  # collect proposals for so many seconds before one witness check covers them all

    def __post_init__(self) -> None:
        if self.clearing_rule not in RULES:  # it would clear nothing, and nobody would notice
            raise ValueError(f"unknown clearing_rule {self.clearing_rule!r}; choose from {', '.join(RULES)}")
        if self.test_requests:
            raise ValueError("test_requests is designed but not built; leave it False")
        if not self.witness_delay >= 0:
            raise ValueError(f"witness_delay must be a number of seconds, not {self.witness_delay!r}")


class TransactionManager:
    def __init__(self, root, store: Store, engine, detector, verifier=None, memory=None, contracts=None,
                 config: ManagerConfig | None = None, *, client: ClientConfig | None = None,
                 witness: WitnessChecker | None = None):
        self.config = config or ManagerConfig()
        self.client = client  # only for ``digest``
        self.git = Git(root)
        self.root = self.git.root
        self.store, self.engine, self.detector = store, engine, detector
        self.verifier, self.memory = verifier, memory
        self.contracts = contracts or ContractRegistry(store, engine)
        self.state_dir = self.root / gitops.STATE_DIR
        self._area = self.state_dir / "publish"
        # Generated tests for pairs of open changes: advice, and only if the user enabled it. See ``witnesses``.
        self._witnesses = Witnesses(self, witness) if witness is not None and witness.config.enabled else None

    def close(self, timeout: float = 0.0) -> None:
        """Ends the background work, waiting at most ``timeout`` seconds for a check that is running. Without waiting its
        result is lost, but not the state: the next process finds out what is left to do."""
        if self._witnesses:
            self._witnesses.close(timeout)

    @property
    def _verify_risk(self) -> float:
        given = self.config.verify_risk
        return given if given is not None else getattr(getattr(self.detector, "config", None), "min_risk", 0.15)

    # ------------------------------------------------------------------ reading

    def get(self, tx_id: str) -> Transaction:
        tx = self.store.get(Transaction, tx_id)
        if tx is None:
            raise KeyError(tx_id)
        return tx

    def list(self, active_only: bool = False) -> list[Transaction]:
        return [t for t in self.store.all(Transaction) if not (active_only and t.state in TERMINAL)]

    def conflicts(self, tx_id: str | None = None) -> list[Conflict]:
        """For readers: with the findings of the witness check, if it is on. Decisions use ``_conflicts``."""
        found = self._conflicts(tx_id)
        return self._witnesses.overlay(found, tx_id) if self._witnesses else found

    def conflict(self, conflict_id: str) -> Conflict | None:
        """One conflict as ``conflicts`` shows it. Those found by the witness check are not in the store."""
        return self._witnesses.conflict(conflict_id) if self._witnesses else self.store.get(Conflict, conflict_id)

    def check_witnesses(self) -> list[WitnessReport]:
        """Run the witness check now and wait for it, instead of in the background after ``propose`` and ``commit``. For
        processes that end soon. Holds no lock that a transaction needs. Empty if the check is off or nothing is left."""
        return self._witnesses.round() if self._witnesses else []

    def _conflicts(self, tx_id: str | None = None) -> list[Conflict]:
        return [c for c in self.store.all(Conflict) if tx_id is None or tx_id in (c.tx_a, c.tx_b)]

    def notifications(self, tx_id: str, unacknowledged_only: bool = True) -> list[Notification]:
        return [n for n in self.store.all(Notification)
                if n.tx_id == tx_id and not (unacknowledged_only and n.acknowledged)]

    def waiting_for(self, tx_id: str) -> list[str]:
        """The open transactions behind the last decision: those it waits for (deferred, escalated), or the approved one it
        has to adapt to once that has landed (needs_revision). Empty if the reason is its own work or the trunk."""
        if self.get(tx_id).state not in (*WAITING, TxState.NEEDS_REVISION):
            return []
        return [d for d in self._validation(tx_id).waiting_on if self.get(d).state not in TERMINAL]

    def acknowledge(self, notification_id: str) -> None:
        with self.store.atomic():
            n = self.store.get(Notification, notification_id)
            if n is None:
                raise KeyError(notification_id)
            n.acknowledged = True
            self.store.put(n)

    def trunk(self) -> str | None:
        """The branch transactions integrate into: the one checked out when the first of the currently
        active transactions was registered. None if HEAD was detached."""
        meta = self.store.get(Trunk, "trunk")
        return meta.branch if meta else self.git.branch()

    def trunk_head(self, branch: str | None = None) -> str:
        branch = branch or self.trunk()
        return gitops.branch_sha(self.git, branch) if branch else self.git.head()

    # ------------------------------------------------------------------ register, declare

    def register(self, agent_id: str, title: str, objective: str = "", base: str = "HEAD",
                 intended_writes: list[WriteEntry] | None = None, reads: list[ReadEntry] | None = None,
                 assumptions: list[Assumption] | None = None, validation_tests: list[str] | None = None,
                 depends_on: list[str] | None = None, priority: int = 0, create_worktree: bool = True) -> Transaction:
        if not agent_id.strip() or not title.strip():
            raise ValueError("a transaction needs an agent id and a title")
        for d in depends_on or []:
            self.get(d)
        self._tidy()
        sha, note = self._start_from(base)
        snap = self.engine.snapshot(sha)
        tx = Transaction(agent_id=agent_id, title=title, objective=objective, base_commit=sha, head_commit=sha,
                         validation_tests=validation_tests or [], depends_on=depends_on or [], priority=priority,
                         decision_reason=note)
        self._merge_declared(tx, snap, reads, intended_writes, assumptions)
        self._infer(tx, snap)
        gitops.exclude_state_dir(self.git)
        if create_worktree:
            tx.branch, path = f"rg/{tx.id}", self.state_dir / "worktrees" / tx.id
            path.parent.mkdir(parents=True, exist_ok=True)
            tx.worktree = str(path)
        try:
            if tx.worktree:
                self.git.worktree_add(tx.worktree, sha, tx.branch)
            with self.store.atomic():
                self.store.put(tx)
                self.store.put(Validation(id=tx.id, anchor=sha))
                self.store.emit("tx.registered", tx.id, agent=agent_id, title=title, base=sha)
        except BaseException:
            if tx.worktree and tx.branch:
                gitops.undo_add(self.git, tx.worktree, tx.branch)
            raise
        if note:
            self._notify(tx.id, "info", note, "Nothing to do if that is what you want.", key="base")
        if tx.intended_writes or tx.assumptions or tx.read_set:
            self._detect_peers(tx, None)
        return self.get(tx.id)

    def _start_from(self, base: str) -> tuple[str, str]:
        """The commit to start from and, if it is not the obvious one, why. It has to be on the trunk: whatever a
        transaction starts from and the trunk lacks would be published with it."""
        with self.store.atomic():
            if not self.list(active_only=True) or self.store.get(Trunk, "trunk") is None:
                self.store.put(Trunk(branch=self.git.branch()))
            branch = self.trunk()
        sha, trunk = self.git.resolve(base), self.trunk_head()
        if gitops.contains(self.git, trunk, sha):
            return sha, ""
        extra = self.git.run("rev-list", "--count", f"{trunk}..{sha}").strip()
        if base != "HEAD":
            raise ValueError(f"{base} has {extra} commit(s) that are not on '{branch}', and they would be published with this "
                             f"transaction. Start from '{branch}', or merge them into it first")
        return trunk, (f"The checked out {self.git.branch() or 'commit'} has {extra} commit(s) that are not on '{branch}'. This "
                       f"transaction goes to '{branch}', so it starts from there ({trunk[:12]}) and does not contain them.")

    def declare(self, tx_id: str, reads: list[ReadEntry] | None = None, writes: list[WriteEntry] | None = None,
                assumptions: list[Assumption] | None = None, constraints: list[str] | None = None,
                expected_behavior: list[str] | None = None) -> Transaction:
        """Add declarations. A new assumption about the same symbol and kind replaces the old one."""
        with self.store.atomic():
            tx = self._open(tx_id, "declare")
            snap = self.engine.snapshot(tx.base_commit)
            self._merge_declared(tx, snap, reads, writes, assumptions)
            self._infer(tx, snap)
            tx.constraints = list(dict.fromkeys([*tx.constraints, *(constraints or [])]))
            tx.expected_behavior = list(dict.fromkeys([*tx.expected_behavior, *(expected_behavior or [])]))
            if tx.state == TxState.REGISTERED:
                self._set_state(tx, TxState.ACTIVE, "")
            self._save(tx)
        self._detect_peers(tx, self._head_snapshot(tx))
        return self.get(tx_id)

    @staticmethod
    def _merge_declared(tx: Transaction, snap: Snapshot, reads, writes, assumptions) -> None:
        declared = {r.symbol_id: r for r in tx.read_set}
        for r in reads or []:
            node = snap.nodes.get(r.symbol_id)
            declared[r.symbol_id] = r.model_copy(update={
                "source": Source.DECLARED if r.source == Source.INFERRED else r.source,
                "sig_hash": r.sig_hash or (node.sig_hash if node else ""),
                "body_hash": r.body_hash or (node.body_hash if node else "")})
        tx.read_set = list(declared.values())
        intended = {w.symbol_id: w for w in tx.intended_writes}
        for w in writes or []:
            new = w.symbol_id not in snap.nodes and w.change is None
            intended[w.symbol_id] = w.model_copy(update={"change": ChangeKind.ADDED}) if new else w
        tx.intended_writes = list(intended.values())
        kept = {(a.symbol_id, a.kind, a.statement if a.kind in _PROSE else ""): a for a in tx.assumptions}
        for a in assumptions or []:
            node = snap.nodes.get(a.symbol_id)
            a = a.model_copy(update={"source": Source.DECLARED if a.source == Source.INFERRED else a.source,
                                     "expected": a.expected or _expected(a.kind, node)})
            if node is None and a.kind == AssumptionKind.EXISTS:
                a.status = "violated"
            kept[a.symbol_id, a.kind, a.statement if a.kind in _PROSE else ""] = a
        tx.assumptions = list(kept.values())

    def _infer(self, tx: Transaction, snap: Snapshot, written: Iterable[str] | None = None,
               view: Snapshot | None = None) -> None:
        """Reads and assumptions implied by the writes: whatever the written symbols depend on.

        ``snap`` is the base, whose versions are recorded; ``view`` is where dependencies are looked up.
        These stay INFERRED even when derived from written code: nobody saw the agent read them.
        """
        view = view or snap
        roots = [s for s in (written if written is not None else [w.symbol_id for w in tx.intended_writes])
                 if s in view.nodes]
        reads = [r for r in tx.read_set if r.source != Source.INFERRED]
        have = {r.symbol_id for r in reads}
        assumed = {(a.symbol_id, a.kind) for a in tx.assumptions if a.source != Source.INFERRED}
        assumptions = [a for a in tx.assumptions if a.source != Source.INFERRED]
        for item in self.engine.dependencies(view, roots, max_depth=2) if roots else []:
            node = snap.nodes.get(item.symbol_id)
            if node is None or item.symbol_id in roots or node.kind in (NodeKind.FILE, NodeKind.DIRECTORY):
                continue
            if node.id not in have:
                reads.append(ReadEntry(symbol_id=node.id, sig_hash=node.sig_hash, body_hash=node.body_hash,
                                       source=Source.INFERRED, confidence=round(item.confidence, 4)))
            made = _inferred_assumption(node, item.confidence) if item.distance == 1 else None
            if made and (made.symbol_id, made.kind) not in assumed:
                made.id = "asm_" + _digest(tx.id, made.symbol_id, made.kind.value)[:10]
                assumptions.append(made)
        tx.read_set, tx.assumptions = reads, assumptions

    # ------------------------------------------------------------------ observe

    def observe(self, tx_id: str, head: str | None = None) -> Transaction:
        """Re-read the worktree: actual writes, what they depend on, and any conflict this creates.

        ``head`` names a commit for transactions whose work happens elsewhere (no worktree).
        Nothing is recomputed while neither the files nor the trunk have changed.
        """
        self._tidy(tx_id)
        tx = self._landed(self._open(tx_id, "observe"))
        if tx.state in RUNNING or tx.state in TERMINAL:
            return tx  # its content is frozen in a commit and being judged
        if self._edited_since_approval(tx):
            tx = self._withdraw(tx_id)
        if head is not None:
            if tx.worktree:
                raise ValueError("this transaction has a worktree; its content is read from there")
            sha = self.git.resolve(head)
            with self.store.atomic():
                tx = self._open(tx_id, "observe")
                tx.head_commit = sha
                self._save(tx)
        snap = self._head_snapshot(tx)
        if snap is None:
            return tx
        trunk = self.trunk_head()
        digest = _digest(_content(snap), trunk, tx.base_commit)
        if self._validation(tx_id).digest == digest:
            return self.get(tx_id)
        tx = self._record_writes(tx_id, snap)
        known = any(TRUNK in (c.tx_a, c.tx_b) and c.status != ConflictStatus.RESOLVED for c in self._conflicts(tx_id))
        if self.config.forward_validation and (trunk != tx.base_commit or known) and tx.actual_writes:
            found = self._against_trunk(tx, trunk, snap)
            self._announce(found)
        self._detect_peers(tx, snap)
        self._update_validation(tx_id, digest=digest)
        return self.get(tx_id)

    def _edited_since_approval(self, tx: Transaction) -> bool:
        if tx.state != TxState.APPROVED or not tx.worktree or not Path(tx.worktree).is_dir():
            return False  # without a worktree there is only the approved commit
        trees = [self.git.run("rev-parse", "--verify", f"{ref}^{{tree}}", cwd=tx.worktree)
                 for ref in ("HEAD", self._validation(tx.id).tx_head)]
        return trees[0] != trees[1] or not gitops.is_clean(self.git, tx.worktree, untracked=True)

    def _withdraw(self, tx_id: str, reason: str = "changed after approval") -> Transaction:
        """An approval is about one content. Whoever was waiting for this transaction need not any more."""
        with self.store.atomic():
            tx = self.get(tx_id)
            if tx.state != TxState.APPROVED:
                return tx
            return self._move(tx_id, TxState.ACTIVE, reason)

    def _record_writes(self, tx_id: str, snap: Snapshot) -> Transaction:
        tx = self.get(tx_id)
        base = self.engine.snapshot(tx.base_commit)
        diff = self.engine.diff(base, snap)
        with self.store.atomic():
            tx = self._open(tx_id, "observe")
            tx.actual_writes = [WriteEntry(symbol_id=c.symbol_id, change=c.kind, source=Source.OBSERVED,
                                           note=c.detail, confidence=c.confidence) for c in diff.changes]
            touched = [c.new_symbol_id or c.symbol_id for c in diff.changes
                       if c.kind != ChangeKind.REMOVED and c.node_kind not in (NodeKind.FILE, NodeKind.DIRECTORY)]
            planned = [w.symbol_id for w in tx.intended_writes]
            self._infer(tx, base, [*touched, *planned], view=snap)
            if diff.changes and tx.state == TxState.REGISTERED:
                self._set_state(tx, TxState.ACTIVE, tx.decision_reason)
            self._save(tx)
        return tx

    def record_reads(self, tx_id: str, ids: Iterable[str]) -> Transaction:
        """Files or symbols an agent or its tooling reports as really read. Recorded as OBSERVED.

        A file is recorded as a file. It says nothing about which of its symbols matter, so it does not
        raise conflicts by itself.
        """
        with self.store.atomic():
            tx = self._open(tx_id, "record reads")
            self._add_observed(tx, self.engine.snapshot(tx.base_commit), {i: 1.0 for i in ids})
            self._save(tx)
        return tx

    def trace(self, tx_id: str, tests: list[str] | None = None) -> Transaction:
        """Run tests with tracing and record what the transaction's own code was seen calling.

        Not part of ``propose``, because it costs another test run. The observed calls also become RUNTIME
        edges for detection for as long as the content stays the same.
        """
        tx = self._open(tx_id, "trace")
        if self.verifier is None or not tx.worktree:
            raise ValueError("tracing needs a verifier and a worktree")
        snap = self.engine.snapshot_worktree(tx.worktree, label=tx_id)
        base = self.engine.snapshot(tx.base_commit)
        edited = {c.new_symbol_id or c.symbol_id for c in self.engine.diff(base, snap).changes}
        tests = tests or tx.validation_tests or self.engine.tests_for(snap, [s for s in edited if s in snap.nodes])
        if not tests:
            raise ValueError("no test covers this transaction; name some")
        calls = self.verifier.trace(tx.worktree, tests)
        if _content(self.engine.snapshot_worktree(tx.worktree, label=tx_id)) != _content(snap):
            raise ValueError("the worktree changed while tracing; try again")
        seen = self.engine.ingest_trace(snap, calls)
        reads = {e.dst: 1.0 for e in seen.edges if e.provenance == Provenance.RUNTIME and e.src in edited
                 and e.dst not in edited}
        with self.store.atomic():
            tx = self._open(tx_id, "trace")
            self._add_observed(tx, base, reads)
            self._save(tx)
            self.store.put(RuntimeTrace(id=tx_id, content=_content(snap), calls=calls))
            self._update_validation(tx_id, digest="")  # detection has something new to look at
        return tx

    @staticmethod
    def _add_observed(tx: Transaction, base: Snapshot, seen: dict[str, float]) -> None:
        by_id = {r.symbol_id: r for r in tx.read_set}
        for sid, conf in seen.items():
            node = base.nodes.get(sid)
            if node is None:
                continue  # its own new code, or nothing we know
            by_id[sid] = ReadEntry(symbol_id=sid, sig_hash=node.sig_hash, source=Source.OBSERVED, confidence=conf,
                                   body_hash=node.body_hash or base.file_hashes.get(sid, ""))
        tx.read_set = list(by_id.values())

    def _head_snapshot(self, tx: Transaction) -> Snapshot | None:
        """The content of a transaction. It may end at any moment, and ``tx`` may have been read before that: its
        worktree is closed then, perhaps while we read it, and its last commit is what counts."""
        if tx.worktree:
            # Proposed content is frozen in a commit; later edits are not part of what was judged.
            if tx.state in (*RUNNING, TxState.APPROVED) and tx.head_commit:
                return self._traced(tx, self.engine.snapshot(tx.head_commit))
            try:
                snap = self.engine.snapshot_worktree(tx.worktree, label=tx.id) if Path(tx.worktree).is_dir() else None
            except (GitError, OSError, ValueError):
                if Path(tx.worktree).is_dir():
                    raise
                snap = None
            if snap is not None and Path(tx.worktree).is_dir():  # still there, so it was read completely
                return self._traced(tx, snap)
            now = self.get(tx.id)
            if now.worktree:
                raise ValueError(f"the worktree of {tx.id} is gone: {tx.worktree}")
            tx = now
        if tx.head_commit and tx.head_commit != tx.base_commit:
            return self.engine.snapshot(tx.head_commit)
        return None

    def _has_code(self, tx: Transaction) -> bool:
        """Looks at the files: an agent may have written code that no ``observe`` has recorded yet."""
        if tx.actual_writes:
            return bool(tx.worktree or tx.head_commit)
        try:
            snap = self._head_snapshot(tx)
        except (ValueError, GitError, OSError):
            return False
        return snap is not None and snap.file_hashes != self.engine.snapshot(tx.base_commit).file_hashes

    def _traced(self, tx: Transaction, snap: Snapshot) -> Snapshot:
        trace = self.store.get(RuntimeTrace, tx.id)
        return self.engine.ingest_trace(snap, trace.calls) if trace and trace.content == _content(snap) else snap

    # ------------------------------------------------------------------ detection

    def _against_trunk(self, tx: Transaction, trunk: str, snap: Snapshot | None, record: bool = True) -> list[Conflict]:
        anchor = self._validation(tx.id).anchor
        found = self.detector.detect_against_trunk(
            tx, self.engine.snapshot(tx.base_commit), self.engine.snapshot(trunk), snap=snap,
            anchor=self.engine.snapshot(anchor) if anchor and anchor != tx.base_commit else None)
        content = _content(snap) if snap else ""
        return self._sync(TRUNK, tx.id, found, _digest(content, trunk), content) if record else found

    def _detect_peers(self, tx: Transaction, snap: Snapshot | None, only: Iterable[str] | None = None) -> dict[str, list[Conflict]]:
        out = {}
        for peer in self.list(active_only=True):
            if peer.id == tx.id or (only is not None and peer.id not in only):
                continue
            try:
                peer_snap = self._head_snapshot(peer)
            except (ValueError, GitError, OSError):
                continue  # its worktree disappeared; its own next call reports that
            snaps = {t.id: s for t, s in ((tx, snap), (peer, peer_snap)) if s is not None}
            found = self.detector.detect(tx, peer, snaps)
            digest = _digest(*sorted((_content(snap) if snap else tx.id, _content(peer_snap) if peer_snap else peer.id)))
            out[peer.id] = self._sync(tx.id, peer.id, found, digest)
            self._announce(out[peer.id])
        return out

    def _sync(self, x: str, y: str, found: list[Conflict], digest: str, content: str = "") -> list[Conflict]:
        """Store the current conflicts between two parties and close the ones that disappeared.

        A verified status survives while the content it was established for is unchanged. A certain or reproduced conflict
        with the trunk also survives a rebase: analysis compares with the base, so it does not see it any more, but as long
        as nobody edited anything nothing is settled. An edit or a passing run ends that.
        """
        with self.store.atomic():
            hit = (ConflictStatus.DETECTED, ConflictStatus.VERIFIED_REGRESSION)
            as_rebased = x == TRUNK and content != "" and self._validation(y).carried == content
            present = {c.id for c in found}
            said = {c.symbols[0] for c in found if c.symbols and c.status in hit}
            carried: set[str] = set()
            for c in self._conflicts(x):
                if {c.tx_a, c.tx_b} == {x, y} and c.id not in present and c.status != ConflictStatus.RESOLVED:
                    mark = self.store.get(ConflictMark, c.id)
                    if mark and mark.digest == digest and c.id.startswith("cf_run"):
                        found = [*found, c]  # found by running this very content, invisible to static analysis
                        continue
                    if as_rebased and c.status in hit and not (c.symbols and c.symbols[0] in said):
                        found, carried = [*found, c], {*carried, c.id}
                        continue
                    self._close(c)
            out = []
            for c in found:
                old = self.store.get(Conflict, c.id)
                mark = self.store.get(ConflictMark, c.id) or ConflictMark(id=c.id)
                if as_rebased and old is not None and old.status == ConflictStatus.VERIFIED_REGRESSION:
                    c = old
                mark.carried = c.id in carried
                if old is not None:
                    c.created_at = old.created_at
                    if old.status == ConflictStatus.RESOLVED:
                        mark.occurrence += 1
                    elif mark.digest == digest and old.status in _JUDGED:
                        c.status, c.explanation, c.suggested_tests = old.status, old.explanation, old.suggested_tests
                        c.cleared = old.cleared
                c.updated_at = time.time()
                mark.digest = digest
                if c.id.startswith("cf_run"):
                    c.first_seen_by = "run"  # also for those stored before this was recorded
                self.store.put(c)
                self.store.put(mark)
                if old is None or old.status == ConflictStatus.RESOLVED:
                    self.store.emit("conflict.detected", c.id, tx_a=c.tx_a, tx_b=c.tx_b, kind=c.kind.value,
                                    risk=c.risk, status=c.status.value)
                out.append(c)
            self._mark_assumptions(out)
        return out

    def _close(self, c: Conflict, why: str = "") -> None:
        c.status, c.updated_at = ConflictStatus.RESOLVED, time.time()
        self.store.put(c)
        self._withdraw_notices(c.id)
        self.store.emit("conflict.resolved", c.id, tx_a=c.tx_a, tx_b=c.tx_b, reason=why)

    def _mark_assumptions(self, conflicts: list[Conflict]) -> None:
        for c in conflicts:
            tx = self.store.get(Transaction, c.tx_b) if c.assumption_ids else None
            if tx is None or tx.state in TERMINAL:
                continue
            status = ("valid" if c.status in CLOSED else
                      "violated" if c.status in (ConflictStatus.DETECTED, ConflictStatus.VERIFIED_REGRESSION) else "suspect")
            hit = [a for a in tx.assumptions if a.id in c.assumption_ids and a.status != status]
            for a in hit:
                a.status = status
            if hit:
                self._save(tx)

    def _judge(self, x: str, y: str, conflicts: list[Conflict], report: VerificationReport, digest: str) -> list[Conflict]:
        """Write the result of a run into the conflicts of a pair."""
        v = report.verdict
        with self.store.atomic():
            conflicts = [self.store.get(Conflict, c.id) or c for c in conflicts]
            if v in ("verified_regression", "textual_conflict"):
                bad = report.regressions if v == "verified_regression" else report.textual_conflict_files
                said = (f"Verified by running: {_some(bad)} pass separately and fail with both changes." if
                        v == "verified_regression" else f"Git cannot merge the two changes to {_some(bad)}.")
                kind = ConflictKind.TEXTUAL if v == "textual_conflict" else ConflictKind.BEHAVIOR
                target = conflicts[0] if conflicts and v == "verified_regression" else None
                if target is None:
                    target = Conflict(
                        id="cf_run" + _digest(*sorted((x, y)), v)[:9], tx_a=x, tx_b=y, kind=kind, risk=1.0, first_seen_by="run",
                        symbols=[f for f in report.textual_conflict_files], explanation="",
                        signals=[Signal(name=v, value=1.0, weight=1.0, explanation=said)],
                        suggested_action="Rebase and resolve the overlapping edits." if kind == ConflictKind.TEXTUAL
                        else f"Make {_some(bad)} pass with both changes.")
                    old = self.store.get(Conflict, target.id)
                    mark = self.store.get(ConflictMark, target.id) or ConflictMark(id=target.id, occurrence=0)
                    if old is None or old.status == ConflictStatus.RESOLVED:
                        mark.occurrence += 1
                        self.store.emit("conflict.detected", target.id, tx_a=x, tx_b=y, kind=kind.value,
                                        risk=1.0, status="verified")
                    mark.digest = digest
                    self.store.put(mark)
                    conflicts = [target, *conflicts]
                # The run condemns the combination, not one cause, so only the best-supported one is marked.
                target.status = (ConflictStatus.VERIFIED_REGRESSION if v == "verified_regression"
                                 else ConflictStatus.DETECTED)
                target.cleared = ""
                if said not in target.explanation:
                    target.explanation = f"{target.explanation} {said}".strip()
                target.suggested_tests = list(dict.fromkeys([*report.regressions, *target.suggested_tests]))
            else:
                new = {"verified_compatible": ConflictStatus.VERIFIED_COMPATIBLE,
                       "unverified": ConflictStatus.UNVERIFIED}.get(v)
                kept = {c.id for c in conflicts if v == "verified_compatible" and not clears(self.config.clearing_rule, c, report)}
                for c in conflicts:
                    known = self.store.get(ConflictMark, c.id)
                    reproduced = c.status == ConflictStatus.VERIFIED_REGRESSION or c.id.startswith("cf_run")
                    ran = reproduced or (
                        known is not None and known.carried)
                    if v == "verified_compatible" and ran:
                        c.status = new  # it was only known from an earlier run of the same content
                    elif new and c.id not in kept and c.status in (ConflictStatus.SUSPECTED, ConflictStatus.UNVERIFIED):
                        c.status = new  # certain static findings stand: passing tests may simply not cover them
                    else:
                        continue
                    if v == "verified_compatible":
                        mark = self.store.get(ConflictMark, c.id) or ConflictMark(id=c.id, digest=digest)
                        exercised = reproduced or outcome(c, report.interactions) is Outcome.EXERCISED
                        mark.unexercised = not ran and not exercised
                        # A certain finding that a rebase carried along ends with any passing run. Whether that ran it is unknown.
                        c.cleared = "exercised" if exercised else "not_exercised" if mark.unexercised else ""
                        self.store.put(mark)
            for c in conflicts:
                c.updated_at = time.time()
                self.store.put(c)
            self._mark_assumptions(conflicts)
        return conflicts

    # INTERACTION COVERAGE. ``_to_trace`` says what the verifier should look for. Whether a passing run clears a suspicion
    # is decided in ``_judge`` by ``conflict.coverage.clears`` and ``config.clearing_rule``. The rule never touches
    # ``evidence``: what was cleared without a test that ran it is named as such in the approval (``_not_exercised``).
    # Asking for a test of an open interaction is designed (docs/CONTRACTS.md) but not built.

    def _not_exercised(self, tx_id: str) -> list[Conflict]:
        """Suspicions about this transaction, with the trunk or a peer, that a run cleared without executing them."""
        return [c for c in self._conflicts(tx_id) if c.status == ConflictStatus.VERIFIED_COMPATIBLE
                and (mark := self.store.get(ConflictMark, c.id)) and mark.unexercised]

    @staticmethod
    def _to_trace(conflicts: Iterable[Conflict]) -> list[InteractionCoverage]:
        """What to ask the verifier about."""
        return [i for c in conflicts if c.status in (ConflictStatus.SUSPECTED, ConflictStatus.UNVERIFIED)
                for i in interactions(c)]

    def _own_code(self, tx: Transaction, snap: Snapshot) -> list[InteractionCoverage]:
        """What a test has to execute to say anything about this change, as (changed symbol, code that runs it).

        A function counts when it runs, a constant or class when a direct user of it runs it. Changed tests do not count
        beside changed code, or a new test of something else would make any change "tested".
        """
        base = self.engine.snapshot(tx.base_commit)
        ids = dict.fromkeys(c.new_symbol_id or c.symbol_id for c in self.engine.diff(base, snap).changes
                            if c.kind != ChangeKind.REMOVED)
        nodes = [n for i in ids if (n := snap.nodes.get(i)) and "::" in i]
        nodes = [n for n in nodes if not is_test_path(n.path)] or nodes
        out = []
        for n in nodes:
            runs = (NodeKind.FUNCTION, NodeKind.METHOD, NodeKind.TEST)
            users = [n.id] if n.kind in runs else [
                u.symbol_id for u in self.engine.impact(snap, [n.id], max_depth=1)
                if u.symbol_id in snap.nodes and snap.nodes[u.symbol_id].kind in runs][:8]
            out += [InteractionCoverage(writer_tx=tx.id, reader_tx=tx.id, changed_symbol=n.id, reader_symbol=u) for u in users]
        return out[:60]

    def trace_targets(self, tx: Transaction, snap: Snapshot | None = None) -> list[InteractionCoverage]:
        """The changed code of ``tx``, for the ``interactions`` of a verification. Without them its report cannot say whether
        a passing test ran any of it. ``snap``: the content that is verified, if it is not what the transaction holds now."""
        at = snap or self._head_snapshot(tx)
        return self._own_code(tx, at) if at else []

    def rests_on(self, tx: Transaction, report: VerificationReport | None, snap: Snapshot | None = None) -> Basis:
        """What does this result rest on, and is changed code known to be unexercised?

        ``evidence`` and ``unexercised`` come from the report, which needs ``trace_targets``. ``has_code`` is False if nothing
        but documents changed; ``lacks_tests`` is the rule of ``require_tests``. ``tx`` need not be stored: its id and
        ``base_commit`` are used. ``snap`` is the verified content; without it the tested commit is looked up, then what the
        transaction holds now. If neither can be read the change counts as code."""
        said, dark = basis.evidence(tx.id, report)
        try:
            tested = report.subject_commits.get(tx.id) if report else None
            if snap is None and tested and self.git.run("cat-file", "-t", tested, check=False).strip() == "commit":
                snap = self.engine.snapshot(tested)
            snap = snap or self._head_snapshot(tx)
            old = self.engine.snapshot(tx.base_commit).file_hashes
        except (ValueError, GitError, OSError):
            snap = None
        if snap is None:
            return Basis(said, dark)
        new = snap.file_hashes
        return Basis(said, dark, basis.changes_code(p for p in {*old, *new} if old.get(p) != new.get(p)))

    _evidence = staticmethod(basis.evidence)  # until its callers use ``rests_on``

    # ------------------------------------------------------------------ propose

    def propose(self, tx_id: str, verify: bool = True) -> Transaction:
        """Freeze the content, detect, verify, decide. See the module docstring for the decisions."""
        out = self._propose(tx_id, verify)
        if self._witnesses:
            self._witnesses.kick()  # after the locks are free
        return out

    def _propose(self, tx_id: str, verify: bool) -> Transaction:
        with self._tx_lock(tx_id):
            self._tidy(tx_id)
            tx = self._recover(tx_id)
            if tx.state == TxState.COMMITTED:
                return tx  # an interrupted commit had landed it
            before = self._validation(tx_id)
            if tx.state == TxState.APPROVED:
                same = not self._edited_since_approval(tx)
                if same and before.trunk_head == self.trunk_head() and (tx.evidence != "untested" or not verify):
                    return tx  # nothing to decide again
                self._withdraw(tx_id, "proposed again" if same else "changed after approval")
            tx = self._move(tx_id, TxState.PROPOSED, "")
            try:
                if stuck := self._unresolved(tx):
                    return self._reject(tx_id, f"unresolved merge conflicts in {_some(stuck)}", _RESOLVE)
                head = self._freeze(tx)
                snap = self.engine.snapshot(head)
                tx = self._record_writes(tx_id, snap)
                if not self.git.changed_files(tx.base_commit, head):
                    raise ValueError(f"{tx_id} has no changes to propose")
                if before.outcome == TxState.NEEDS_REVISION.value and before.tx_head != head:
                    with self.store.atomic():
                        tx = self.get(tx_id)
                        tx.revision += 1
                        self._save(tx)
                return self._decide(tx_id, head, verify)
            except BaseException as e:
                self._give_back(tx_id, e)
                raise

    def _decide(self, tx_id: str, head: str, verify: bool, branch: str | None = None) -> Transaction:
        """Prerequisites, then validation. Starts over if something it relied on changed under it."""
        if self.get(tx_id).state == TxState.APPROVED:
            self._move(tx_id, TxState.VALIDATING, "")
        for _ in range(3):
            try:
                return self._prerequisites(self.get(tx_id), branch) or self._validate(tx_id, head, verify, branch)
            except LookAgain as e:
                why = str(e)
        return self._settle(tx_id, TxState.ACTIVE, f"{why}, and things keep changing; propose again")

    def _unresolved(self, tx: Transaction) -> list[str]:
        if not tx.worktree or not Path(tx.worktree).is_dir():
            return []
        return gitops.unresolved(self.git, tx.worktree, self._validation(tx.id).conflicts)

    def _freeze(self, tx: Transaction) -> str:
        """Commit the worktree; adopt a newer base if the agent merged or rebased by itself."""
        head = gitops.checkpoint(self.git, tx.worktree, tx.agent_id, tx.title, tx.branch) if tx.worktree else tx.head_commit
        if not head:
            raise ValueError(f"{tx.id} has no worktree and no commit; pass one to observe(head=...)")
        base = gitops.merge_base(self.git, head, self.trunk_head()) or tx.base_commit
        if base != tx.base_commit and tx.head_commit and tx.head_commit != head:
            # the agent rebased or merged by itself; keep what we last saw before
            ref = gitops.back_up(self.git, tx.id, tx.head_commit)
            self._notify(tx.id, "info", f"You moved your work to a newer base. How it was before is kept in {ref}.",
                         "Nothing to do.", key=f"backup:{ref}")
        with self.store.atomic():
            tx = self.get(tx.id)
            tx.head_commit = head
            if base != tx.base_commit and gitops.merge_base(self.git, tx.base_commit, base) == tx.base_commit:
                tx.base_commit = base
            self._save(tx)
        return head

    def _dead(self, tx: Transaction, branch: str | None = None) -> dict[str, str]:
        """Prerequisites that will not come: id -> why. One that landed on another branch counts, because nothing
        here knows whether that branch will ever be merged."""
        out, goal = {}, branch or self.trunk()
        for d in (self.get(i) for i in tx.depends_on):
            landed = self._validation(d.id).landed
            if d.state == TxState.ABORTED:
                out[d.id] = f"prerequisite '{d.title}' ({d.id}) was aborted"
            elif d.state == TxState.COMMITTED and landed not in ("", goal) and not gitops.contains(
                    self.git, self.trunk_head(branch), d.head_commit or ""):
                out[d.id] = f"prerequisite '{d.title}' ({d.id}) was committed to '{landed}' and is not on '{goal}'"
        return out

    def _prerequisites(self, tx: Transaction, branch: str | None = None) -> Transaction | None:
        dead = self._dead(tx, branch)
        if dead:
            return self._settle(tx.id, TxState.ESCALATED, "; ".join(dead.values()), tell=[_dead(i, w) for i, w in dead.items()])
        open_ = [d for d in tx.depends_on if self.get(d).state != TxState.COMMITTED]
        if open_:
            return self._settle(tx.id, TxState.DEFERRED, f"waiting for prerequisite {', '.join(open_)}", waiting_on=open_)
        return None

    def _validate(self, tx_id: str, head: str, verify: bool, branch: str | None = None) -> Transaction:
        """PROPOSED or APPROVED -> VALIDATING -> decision. The caller holds the transaction's lock."""
        tx = self.get(tx_id)
        if tx.state != TxState.VALIDATING:
            tx = self._move(tx_id, TxState.VALIDATING, "")
        branch = branch or self.trunk()
        trunk = self.trunk_head(branch)
        if not gitops.contains(self.git, trunk, tx.base_commit):
            why = (f"{tx.base_commit[:12]}, which this work started from, is no longer on '{branch}': its history was rewritten. "
                   "Merging now would bring back what was removed")
            return self._settle(tx_id, TxState.NEEDS_REVISION, why, tx_head=head, trunk_head=trunk, tell=[
                Tell(f"rewritten:{tx.base_commit}", why + ".", "Rebase: it carries over your own changes only. Then propose again.")])
        snap = self._traced(tx, self.engine.snapshot(head))
        strict = gitops.tests_required(self.git, trunk)
        # Conflicted merges leave no tree to approve; the checks below then reject the transaction.
        tree, clash = gitops.merge_tree(self.git, trunk, head)
        covered: dict = {"tx_head": head, "trunk_head": trunk, "branch": branch or "", "verified": verify,
                         "tree": "" if clash else tree, "unexercised": []}
        conflicts = self._against_trunk(tx, trunk, snap)
        report = None
        notes: list[str] = []
        if verify and self.verifier is not None:
            report = self.verifier.verify_against(self._pinned(tx, head), trunk, head=head,
                                                  interactions=[*self._own_code(tx, snap), *self._to_trace(conflicts)])
            if report.subject_commits.get(tx_id, head) != head or (report.target_commit or trunk) != trunk or (
                    report.verdict == "verified_compatible" and report.combined_tree != tree):
                raise GitError(f"report {report.id} is about another tree than the one that would be published")
            covered["report_id"] = report.id
            conflicts = self._judge(TRUNK, tx_id, conflicts, report, _digest(_content(snap), trunk))
        verdict = report.verdict if report else None
        bad: list[str] = []
        if verdict == "individual_failure" and report.blamed_tx != TRUNK:
            bad = _new_failures(report)
            conflicts, joint = self._interaction(tx, trunk, bad, conflicts)
            bad = [t for t in bad if t not in joint]
        blocking = [c for c in conflicts if c.status in (ConflictStatus.DETECTED, ConflictStatus.VERIFIED_REGRESSION)]
        own_fault = verdict == "individual_failure" and report.blamed_tx != TRUNK and (bool(bad) or not blocking)
        combined = [i for i in report.static_issues if i.startswith("[combined only]")] if report else []
        tell = []
        if blocking or own_fault or combined:
            if own_fault:
                tell.append(Tell("own:" + ",".join(sorted(bad)), f"This change fails on its own: {_some(bad) or 'see the report'}.",
                                 "Fix these tests, then propose again."))
            elif combined and not blocking:
                tell.append(Tell("static:" + "|".join(sorted(combined)), f"With the current trunk: {_some(combined, 3)}",
                                 "Rebase and correct these uses."))
            self._announce(blocking, "critical")
            why = "; ".join([blocking[0].explanation] if blocking else [])
            if own_fault:
                why += ("; also, " if why else "") + f"it fails on its own: {_some(bad) or 'see the report'}"
            why = why or combined[0]
            return self._settle(tx_id, TxState.NEEDS_REVISION, why, tell=tell, **covered)
        if verdict == "individual_failure":
            notes.append("the trunk already fails tests without this change")
        if clash:
            return self._settle(tx_id, TxState.NEEDS_REVISION, f"does not merge with the trunk: {_some(clash)}", tell=[
                Tell(f"clash:{trunk}:{','.join(clash)}", f"Git cannot merge this change with the trunk: {_some(clash)}.",
                     "Rebase and resolve the overlapping edits.")], **covered)
        rest = self.rests_on(tx, report, snap)
        evidence, dark = rest.evidence, rest.unexercised
        covered |= {"unexercised": dark, "no_code": not rest.has_code}
        unproven = [c for c in conflicts if c.status not in CLOSED and c.risk >= self.config.escalate_risk]
        if verify and self.verifier is not None and evidence == "untested" and unproven:
            self._announce(unproven, "critical")
            return self._settle(tx_id, TxState.ESCALATED,
                                f"a serious suspicion could not be checked by running tests: {unproven[0].explanation}",
                                **covered)
        if strict and rest.lacks_tests:
            detail = (f"no passing test runs {_some(dark)}" if dark else "; ".join(report.notes[-2:]) if report else
                      "no tests were run")
            return self._settle(tx_id, TxState.NEEDS_REVISION, f"require_tests is set and nothing was tested: {detail}", tell=[
                Tell("require_tests", f"This repository requires passing tests for an approval: {detail}",
                     "Add or repair tests that cover the change, then propose again.")], **covered)
        decision = self._weigh_peers(tx, snap, verify, covered)
        if decision is not None:
            return decision
        if report is None:
            notes.append("static checks only, no tests were run")
        elif verdict == "unverified":
            notes.append("tests could not confirm it: " + "; ".join(report.notes[-2:]))
        else:
            notes.append(f"{report.selected_tests} selected test(s) passed with trunk {trunk[:10]}")
            if evidence == "suite_only":
                notes.append("none of them is known to run any of the changed code")
            if dark:
                notes.append(f"no passing test runs {_some(dark)}")
        left = [c for c in conflicts if c.status not in CLOSED]
        if left:
            notes.append(f"{len(left)} unconfirmed suspicion(s) recorded")
        if silent := self._not_exercised(tx_id):
            what = _some(sorted({s for c in silent for s in c.symbols[:1]}))
            notes.append(f"{len(silent)} suspicion(s) cleared, not exercised: the tests passed, but none is known to run the "
                         f"suspected use of {what}")
        return self._settle(tx_id, TxState.APPROVED, "; ".join(notes), evidence=evidence, **covered)

    def _interaction(self, tx: Transaction, trunk: str, bad: list[str], conflicts: list[Conflict]
                     ) -> tuple[list[Conflict], set[str]]:
        """Which failures come from what landed since this work began, and not from the work itself?

        After a rebase the other change is part of the base, so testing the transaction "alone" already tests
        the combination, and a failure looks like its own. The state before the rebase tells them apart: a
        test that passes there and fails once the trunk is merged in is an interaction. That run is made
        here, only when there was a rebase and a failure.
        """
        anchor = self._validation(tx.id).anchor
        if not bad or not anchor or anchor == tx.base_commit:
            return conflicts, set()
        refs = self.git.run("for-each-ref", "--sort=-version:refname", "--format=%(objectname)",
                            f"refs/helix/backup/{tx.id}/").split()
        for old in refs[:2]:
            base = gitops.merge_base(self.git, old, trunk)
            if not base or base == trunk or not self.git.changed_files(base, old):
                continue
            before = self._pinned(tx, old).model_copy(update={"base_commit": base})
            report = self.verifier.verify_against(before, trunk, head=old, interactions=self._to_trace(conflicts))
            joint = set(bad) & set(report.regressions)
            if report.verdict != "verified_regression" or not joint:
                continue
            snap = self.engine.snapshot(old)
            found = self.detector.detect_against_trunk(before, self.engine.snapshot(base), self.engine.snapshot(trunk),
                                                       snap=snap)
            digest = _digest(_content(self.engine.snapshot(tx.head_commit or old)), trunk)
            known = {c.id for c in conflicts}
            both = self._sync(TRUNK, tx.id, [*conflicts, *(c for c in found if c.id not in known)], digest)
            both.sort(key=lambda c: -c.risk)
            return self._judge(TRUNK, tx.id, both, report, digest), joint
        return conflicts, set()

    def _pinned(self, tx: Transaction, head: str | None) -> Transaction:
        """What the verifier gets. With ``head`` it sees that commit and never the live worktree."""
        changes: dict = {"worktree": None, "head_commit": head} if head else {}
        if not self.config.contracts:
            changes["assumptions"] = []
        return tx.model_copy(update=changes)

    def _weigh_peers(self, tx: Transaction, snap: Snapshot, verify: bool, covered: dict) -> Transaction | None:
        """Conflicts with other open transactions. Only an approved peer can hold this one up."""
        found = self._detect_peers(tx, snap)
        ranked = sorted(((max(c.risk for c in cs), pid) for pid, cs in found.items() if cs), reverse=True)
        runs = 0
        for risk, pid in ranked:
            peer, conflicts = self.get(pid), found[pid]
            if peer.state in TERMINAL:
                raise LookAgain(f"{pid} ended meanwhile")
            report = None
            has_code = self._has_code(peer)
            certain = any(c.status == ConflictStatus.DETECTED for c in conflicts)
            if verify and self.verifier is not None and has_code and runs < self.config.max_pairs and (
                    certain or risk >= self._verify_risk):
                runs += 1
                approved = peer.state == TxState.APPROVED
                seen = self._look_at(peer)
                report = self.verifier.verify_pair(self._pinned(tx, covered["tx_head"]),
                                                   self._pinned(peer, peer.head_commit if approved else None),
                                                   interactions=self._to_trace(conflicts))
                if self.get(pid).state in TERMINAL:  # its worktree may have been closed while the verifier read it
                    raise LookAgain(f"{pid} ended meanwhile")
                after = self._look_at(peer)
                # A peer still at work may have edited meanwhile; then the result belongs to no known content.
                same = seen is not None and after is not None and _content(seen) == _content(after)
                digest = _digest(*sorted((_content(snap), _content(seen)))) if same and seen else ""
                conflicts = self._judge(tx.id, pid, conflicts, report, digest)
            hits = [c for c in conflicts if c.status in (ConflictStatus.DETECTED, ConflictStatus.VERIFIED_REGRESSION)]
            if not hits:
                continue
            if self.get(pid).state != TxState.APPROVED:
                self._announce(hits)
                continue
            why = f"conflicts with approved {peer.title!r} ({pid}): {hits[0].explanation}"
            if report is not None and report.blamed_tx == tx.id and report.verdict == "verified_regression":
                self._announce(hits, "critical")
                return self._settle(tx.id, TxState.NEEDS_REVISION, why, waiting_on=[pid], **covered)
            directional = any(c.kind not in (ConflictKind.BEHAVIOR, ConflictKind.WRITE_WRITE)
                              or any(s.name in _DIRECTED for s in c.signals) for c in hits)
            if directional or any(c.kind == ConflictKind.WRITE_WRITE for c in hits):
                self._announce(hits)
                return self._settle(tx.id, TxState.DEFERRED, f"waits for {pid}, then has to adapt: {hits[0].explanation}",
                                    waiting_on=[pid], **covered)
            return self._settle(tx.id, TxState.ESCALATED, f"neither side can be singled out; {why}", waiting_on=[pid], tell=[
                Tell(f"undecided:{hits[0].id}", f"Together with {peer.title!r} ({pid}), which is approved, tests fail and "
                     f"nothing shows which side is wrong. {hits[0].explanation}",
                     "Stop here and report this: a person has to decide which change gives way.", conflict=hits[0].id)], **covered)
        return None

    def _look_at(self, peer: Transaction) -> Snapshot | None:
        """The content of another transaction, which may end at any moment and take its worktree along."""
        try:
            return self._head_snapshot(peer)
        except (ValueError, GitError, OSError):
            if self.get(peer.id).state in TERMINAL:
                raise LookAgain(f"{peer.id} ended meanwhile") from None
            return None  # its worktree is gone; its own next call reports that

    # ------------------------------------------------------------------ commit

    def commit(self, tx_id: str, target_branch: str | None = None) -> Transaction:
        """Integrate an approved transaction as one commit, then validate the others against the result.

        If the trunk moved since the approval the transaction is validated again first; when that fails it
        comes back as needs_revision (or deferred, escalated) and nothing is integrated.
        """
        out = self._commit(tx_id, target_branch)
        if self._witnesses:
            self._witnesses.kick()  # after the locks are free
        return out

    def _commit(self, tx_id: str, target_branch: str | None) -> Transaction:
        self._require(tx_id, TxState.APPROVED, "commit")
        with self._tx_lock(tx_id), self._commit_lock():
            self._tidy(tx_id, strict=True, committing=True)
            tx = self._landed(self.get(tx_id))
            if tx.state != TxState.APPROVED:
                self._finish_pending()
                return tx  # an interrupted commit had landed it, or somebody else's sent it back while we waited
            branch = target_branch or self.trunk()
            if not branch:
                raise ValueError("HEAD is detached, so there is no trunk; pass target_branch")
            if branch != self.trunk():
                self._fits(tx, branch)
            gitops.require_clean(self.git, branch)
            for _ in range(5):
                trunk, seen = self.trunk_head(branch), self._validation(tx_id)
                if self._edited_since_approval(tx):
                    self._withdraw(tx_id)
                    raise ValueError(f"{tx_id} was changed after it was approved; propose it again")
                if Basis(tx.evidence, seen.unexercised, not seen.no_code).lacks_tests and gitops.tests_required(self.git, trunk):
                    raise ValueError("require_tests is set and this approval rests on no test of the change; propose again "
                                     "with verify")
                if trunk == seen.trunk_head and seen.tree == gitops.merge_tree(self.git, trunk, seen.tx_head)[0]:
                    try:
                        return self._integrate(tx, branch, trunk, seen)
                    except carry.Moved:
                        continue
                try:
                    tx = self._decide(tx_id, seen.tx_head, seen.verified, branch)
                except BaseException as e:
                    self._give_back(tx_id, e)
                    raise
                if tx.state != TxState.APPROVED:
                    return tx
            raise ValueError(f"'{branch}' keeps moving; try again")

    def _fits(self, tx: Transaction, branch: str) -> None:
        """A branch other than the trunk may lack what this work is based on. Nothing of that may slip in."""
        head = self.trunk_head(branch)
        if not gitops.contains(self.git, head, tx.base_commit):
            n = self.git.run("rev-list", "--count", f"{head}..{tx.base_commit}").strip()
            raise ValueError(f"'{branch}' lacks {n} commit(s) that {tx.id} is based on, and they would be published with it. "
                             f"Merge '{self.trunk()}' into it first; nothing was changed")
        missing = [d for d in tx.depends_on if not gitops.contains(self.git, head, self.get(d).head_commit or "")]
        if missing:
            raise ValueError(f"prerequisite {', '.join(missing)} is not on '{branch}'; nothing was changed")

    def _integrate(self, tx: Transaction, branch: str, trunk: str, seen: Validation) -> Transaction:
        """Publish the approved tree. Between the swap of the branch and ``forget`` the journal knows what is left."""
        with self._checkout_lock() as lock:
            checkout = gitops.require_clean(self.git, branch)
            if self.trunk_head(branch) != trunk:
                raise carry.Moved(f"'{branch}' moved")
            if self._edited_since_approval(tx):
                self._withdraw(tx.id)
                raise ValueError(f"{tx.id} was changed after it was approved; propose it again")
            new = gitops.publication(self.git, trunk, tx.id, tx.title, tx.objective, tx.agent_id, seen.tree)
            journal, told = carry.carry(
                self.git, self._area, kind="publish", tx_id=tx.id, ref=f"refs/heads/{branch}", old=trunk, new=new,
                tree=seen.tree, checkout=checkout, message=f"helix: {tx.id} {tx.title}", data={"branch": branch}, keep=(lock,))
            out = self._finish(tx, branch, trunk, new)
            self._say(tx.id, told)
            carry.forget(journal)
        self._finish_pending()
        return self.get(out.id)

    def _finish(self, tx: Transaction, branch: str, before: str, new: str, how: str = "") -> Transaction:
        """The branch has moved: record it. Everything else is left to ``_finish_pending``."""
        with self.store.atomic():
            tx = self.get(tx.id)
            if tx.state == TxState.COMMITTED:
                return tx
            seen = self._validation(tx.id)
            self.store.put(Pending(id=tx.id, worktree=tx.worktree, branch=tx.branch, known=self._tree(seen.tx_head),
                                   committed=True, target=branch, before=before, new=new))
            self._set_state(tx, TxState.COMMITTED, f"integrated into {branch} as {new[:12]}{how}")
            tx.head_commit, tx.worktree, tx.branch = new, None, None
            self._save(tx)
            self._update_validation(tx.id, landed=branch, waiting_on=[])
            for c in self._conflicts(tx.id):
                if c.status != ConflictStatus.RESOLVED:
                    self._close(c, "committed")
            self._withdraw_standing(tx.id, only=("", WITNESS))
            if self._witnesses:
                self._witnesses.prune()
        return tx

    def _finish_pending(self) -> None:
        """What follows the end of a transaction. The caller holds the commit lock. A step that fails is reported
        and does not stop the others; one that was interrupted is done again."""
        for p in self.store.all(Pending):
            tx = self.get(p.id)
            steps = [lambda: self._retire(p, tx)]
            if p.committed:
                self.store.emit("genome.updated", p.new, tx=p.id)
                steps.append(lambda: self._remember(tx, p.new))
                if self.config.contracts:
                    steps.append(lambda: self._publish(tx, p.before, p.new))
                steps.append(lambda: self._forward(tx, p.new) if p.target == self.trunk() else self._elsewhere(tx, p.target))
            for step in steps:
                try:
                    step()
                except Exception as e:  # noqa: BLE001 - reported; the integration itself is done
                    self.store.emit("commit.followup_failed", tx.id, error=f"{type(e).__name__}: {e}")
            self.store.delete(Pending, p.id)

    def _retire(self, p: Pending, tx: Transaction) -> None:
        with self._checkout_lock():
            r = gitops.retire(self.git, self.state_dir, p.id, p.worktree, p.branch, p.known)
        keep = self.config.trash_seconds_ignored if r.ignored else self.config.trash_seconds
        if r.trash:
            self.store.put(Trash(id=p.id, head=r.head, tree=r.tree, until=time.time() + keep))
        told = []
        if r.kept and p.committed:
            told.append(f"The worktree had changes that were not part of the approved content, so they were not published. "
                        f"They are kept in {r.kept}.")
        elif r.kept:
            told.append(f"The work is kept in {r.kept}.")
        if r.ignored:
            told.append(f"Files that Git ignores ({_some(r.ignored)}) stay in {r.trash} for {keep / 86400:.0f} days.")
        self._say(p.id, told, "warning" if p.committed else "info")

    def _elsewhere(self, done: Transaction, branch: str) -> None:
        """It landed, but not on the trunk, so whoever waited for that waits in vain."""
        with self.store.atomic():
            for other in self.list(active_only=True):
                if done.id in other.depends_on:
                    self._tell(other.id, _dead(done.id, f"prerequisite '{done.title}' ({done.id}) was committed to '{branch}' "
                                                        f"and is not on '{self.trunk()}'"))
                if done.id in self._validation(other.id).waiting_on and other.state in WAITING:
                    self._release(other, done, f"was committed to '{branch}', not to '{self.trunk()}'",
                                  tell=done.id not in other.depends_on)

    def _publish(self, tx: Transaction, before: str, new: str) -> None:
        snap = self.engine.snapshot(new)
        for c in self.engine.diff(self.engine.snapshot(before), snap).changes:
            node = snap.nodes.get(c.new_symbol_id or c.symbol_id)
            if node is None or not node.is_public or not (node.signature or node.fields) or c.kind == ChangeKind.BODY \
                    or node.kind == NodeKind.TEST:
                continue
            old = self.engine.snapshot(before).nodes.get(c.symbol_id)
            if old is not None and self.contracts.current(node.id) is None:
                self.contracts.publish(node.id, self.engine.snapshot(before))  # so there is something to compare with
            self.contracts.publish(node.id, snap, owner_tx=tx.id)

    def _remember(self, tx: Transaction, new: str) -> None:
        if self.memory is None:
            return
        snap = self.engine.snapshot(new)
        self.memory.refresh(snap)
        if tx.revision == 0:
            return
        # What this transaction had to be revised for is worth telling the next agent.
        seen = [c for c in self._conflicts(tx.id) if c.tx_b == tx.id and TRUNK in (c.tx_a, c.tx_b)
                and (c.signals and c.risk >= self.config.notify_risk)][:3]
        for c in seen:
            self.memory.add(MemoryEntry(
                kind=MemoryKind.FIX, title=f"Conflict resolved while integrating '{tx.title}'",
                body=f"{c.explanation} Resolved after {tx.revision} revision(s).", author=tx.agent_id, commit=new,
                evidence=[Evidence(kind="conflict", ref=c.id), Evidence(kind="commit", ref=new)],
                provenance=Provenance.AST,
                symbols={s: f"{n.sig_hash}:{n.body_hash}" for s in c.symbols if (n := snap.nodes.get(s))}))

    def _forward(self, done: Transaction, new: str) -> None:
        """Forward validation: which open transactions does the new trunk invalidate?

        Only a certain or reproduced conflict changes a state. Transactions being judged right now are
        skipped: their approval will name the old trunk, so commit validates them again.
        """
        for tx in self.list(active_only=True):
            if tx.id == done.id or tx.state in RUNNING:
                continue
            try:
                self._forward_one(tx, done, new)
            except (GitError, OSError, ValueError) as e:
                self.store.emit("commit.followup_failed", tx.id, error=f"{type(e).__name__}: {e}")
                self._let_go(tx.id, done, "was committed")

    def _forward_one(self, tx: Transaction, done: Transaction, new: str) -> None:
        if not self.config.forward_validation:
            self._let_go(tx.id, done, "was committed", tell=False)  # so that nothing stays blocked for ever
            return
        snap = self._head_snapshot(tx)
        found = self._against_trunk(tx, new, snap)
        hits = [c for c in found if c.status in (ConflictStatus.DETECTED, ConflictStatus.VERIFIED_REGRESSION)]
        doubtful = [c for c in found if c not in hits and c.status not in CLOSED]
        verified = self._validation(tx.id).verified or self._validation(tx.id).outcome == ""
        if not hits and tx.actual_writes and self.verifier is not None and verified and any(
                c.risk >= self._verify_risk for c in doubtful):
            report = self.verifier.verify_against(
                self._pinned(tx, tx.head_commit if tx.state == TxState.APPROVED else None), new,
                interactions=self._to_trace(doubtful))
            if self.get(tx.id).state in TERMINAL:
                return
            # Half-finished work may fail by itself; that says nothing about this commit.
            if report.verdict != "individual_failure":
                found = self._judge(TRUNK, tx.id, found, report, _digest(_content(snap) if snap else "", new))
            hits = [c for c in found if c.status in (ConflictStatus.DETECTED, ConflictStatus.VERIFIED_REGRESSION)]
            doubtful = [c for c in found if c not in hits and c.status not in CLOSED]
        self._announce([*hits, *(c for c in doubtful if c.risk >= self.config.notify_risk)])
        with self.store.atomic():
            tx = self.get(tx.id)
            waited = done.id in self._validation(tx.id).waiting_on
            stuck = tx.state == TxState.DEFERRED or (tx.state == TxState.ESCALATED and waited)
            if hits and tx.actual_writes and (tx.state in (TxState.ACTIVE, TxState.APPROVED) or stuck):
                self._set_state(tx, TxState.NEEDS_REVISION, hits[0].explanation)
                self._update_validation(tx.id, outcome=TxState.NEEDS_REVISION.value, waiting_on=[])
                self._withdraw_standing(tx.id)
                self._save(tx)
            elif waited and stuck:
                self._release(tx, done, "was committed")

    def _let_go(self, tx_id: str, other: Transaction, what: str, tell: bool = True) -> None:
        with self.store.atomic():
            tx = self.get(tx_id)
            if other.id in self._validation(tx_id).waiting_on and tx.state in WAITING:
                self._release(tx, other, what, tell)

    def _release(self, tx: Transaction, other: Transaction, what: str, tell: bool = True) -> None:
        left = [w for w in self._validation(tx.id).waiting_on if w != other.id]
        self._update_validation(tx.id, waiting_on=left)
        if not left:
            self._set_state(tx, TxState.ACTIVE, f"{other.id} {what}")
            self._save(tx)
            if not tell:
                return
            self._withdraw_standing(tx.id)
            self._tell(tx.id, Tell(f"free:{other.id}", f"'{other.title}' ({other.id}) {what}; nothing holds this transaction up now.",
                                   "Rebase if you need its changes, then propose again.", "info"))

    # ------------------------------------------------------------------ rebase, abort, reopen

    def rebase(self, tx_id: str) -> Transaction:
        """Carry the work over to the latest trunk and refresh the versions it was based on.

        Overlapping edits are left in the worktree with conflict markers and the state becomes
        needs_revision. The previous head stays reachable as ``refs/helix/backup/<tx>/<n>``.
        Assumptions take over the new versions; declared ones that moved are marked suspect, because only
        the agent can say whether the code still holds with them.
        """
        with self._tx_lock(tx_id):
            self._tidy(tx_id)
            tx = self._recover(tx_id)
            if tx.state in TERMINAL or tx.state == TxState.ESCALATED:
                raise IllegalTransition(tx_id, tx.state, "rebase")
            if not tx.worktree:
                raise ValueError(f"{tx_id} has no worktree; rebase its branch yourself and pass it to observe")
            for left in (2, 1, 0):
                if stuck := self._unresolved(tx):
                    raise ValueError(f"unresolved merge conflicts in {_some(stuck)}. {_RESOLVE}")
                try:
                    self._move_base(tx)
                    break
                except (carry.Edited, DirtyWorktree) as e:  # the agent saved something meanwhile: take that along
                    if not left:
                        raise ValueError(f"the worktree of {tx_id} is being edited all the time ({e}). Pause the agent and "
                                         "rebase again; nothing was changed") from e
        return self.observe(tx_id)

    def _move_base(self, tx: Transaction) -> None:
        trunk, head = self.trunk_head(), self._freeze(tx)
        tx = self.get(tx.id)
        if trunk == tx.base_commit:
            return self._rebased(tx.id, {"trunk": trunk, "conflicts": {}, "backup": "", "from": trunk})
        self.engine.snapshot(trunk)  # fails now rather than half-way
        ref = gitops.back_up(self.git, tx.id, head)
        tree, conflicted = gitops.replay(self.git, trunk, head, tx.base_commit)
        entries = gitops.conflict_entries(self.git, tree, conflicted)
        on = self.git.run("symbolic-ref", "-q", "HEAD", check=False, cwd=tx.worktree).strip() or "HEAD"
        with self._checkout_lock() as lock:
            self._open(tx.id, "rebase")
            journal, told = carry.carry(
                self.git, self._area, kind="rebase", tx_id=tx.id, ref=on, old=head, new=trunk, tree=tree, checkout=tx.worktree,
                message=f"helix: rebase {tx.id}", whole=False, keep=(lock,),
                unmerged=gitops.unmerged_records(self.git, tx.base_commit, trunk, head, conflicted),
                data={"trunk": trunk, "conflicts": entries, "backup": ref, "from": tx.base_commit, "tree": tree})
            self._rebased(tx.id, journal.data)
            self._say(tx.id, told)
            carry.forget(journal)

    def _rebased(self, tx_id: str, data: dict) -> None:
        """The worktree is on the new base: record it."""
        trunk, conflicts = data["trunk"], data["conflicts"]
        old, snap = self.engine.snapshot(data["from"]), self.engine.snapshot(trunk)
        with self.store.atomic():
            tx = self._open(tx_id, "rebase")
            if tx.base_commit == trunk and data["backup"]:
                return  # recorded before the interruption
            tx.base_commit = trunk
            moved = _refresh(tx, old, snap)
            note = f"rebased onto {trunk[:12]}"
            if data["backup"]:
                note += f" (the version before is kept in {data['backup']})"
            if moved:
                note += "; assumptions to re-check: " + "; ".join(moved)
            if conflicts:
                note += f"; resolve the conflicts in {_some(list(conflicts))}"
                if silent := [f for f, e in conflicts.items() if e != "text"]:
                    note += f" ({_some(silent)}: no markers, Git kept one side. {_RESOLVE})"
                if tx.state != TxState.NEEDS_REVISION:
                    if tx.state != TxState.ACTIVE:
                        self._set_state(tx, TxState.ACTIVE, "")
                    self._set_state(tx, TxState.NEEDS_REVISION, note)
            elif tx.state not in (TxState.REGISTERED, TxState.ACTIVE):
                self._set_state(tx, TxState.ACTIVE, note)
            tx.decision_reason = note
            self._save(tx)
            as_rebased = {"carried": _digest_files(self.git.ls_tree(data["tree"]))} if "tree" in data else {}
            self._update_validation(tx_id, waiting_on=[], digest="", conflicts=conflicts, **as_rebased)
            self._withdraw_standing(tx_id, only=("clash:", "static:", "rewritten:", "reject:", "free:"))
            self.store.emit("tx.rebased", tx_id, base=trunk, conflicts=list(conflicts))

    def digest(self, tx_id: str, sync: bool = True) -> str:
        """What the agent of this transaction has to know now, in a few lines; empty if there is nothing new.

        Work that has not landed gets one line per transaction, once, which asks for nothing. For what landed the worktree
        is rebased first, and only then is it explained what each landed transaction means, and no conflict twice. If the
        rebase is refused, or ``sync`` is off here or in the client's settings, the notices stay unread. Notices that do
        not belong to a conflict are not covered: the caller sees them in ``notifications``.
        """
        limit, line, may_sync = (self.client.notice_chars, self.client.early_line, self.client.sync_on_notice) if self.client \
            else (900, True, True)
        tx = self.observe(tx_id)
        # Before a rebase, which makes a new version of the content that the witnesses belong to.
        advice, seen = self._witnesses.digest(tx_id, limit) if self._witnesses and tx.state not in (*RUNNING, *TERMINAL) else ([], [])
        if tx.state not in (TxState.REGISTERED, TxState.ACTIVE, TxState.NEEDS_REVISION):
            self._read(seen)  # its content is approved or it waits, so there is nothing else for the agent to do now
            return "\n\n".join(advice)
        trunk, open_ = self._unread(tx_id)
        out = []
        if line and open_:
            out += self._early(tx_id, open_, limit)
        if trunk:
            before, reason, done = tx.base_commit, "", sync and may_sync
            if done:
                try:
                    tx = self.rebase(tx_id)
                except (ValueError, GitError, OSError) as e:
                    tx, reason = self.get(tx_id), str(e)
                    done = tx.base_commit != before  # then it is there, and only what follows it failed
            out += self._explain(tx, before, trunk, limit) if done else self._not_rebased(tx_id, reason, limit)
        self._read(seen)
        return "\n\n".join([*out, *advice])

    def _unread(self, tx_id: str) -> tuple[list[tuple[Conflict, Notification]], list[tuple[Conflict, Notification]]]:
        """Unread notices with their conflicts: about the trunk, and about open transactions."""
        known, trunk, open_ = {c.id: c for c in self._conflicts(tx_id)}, [], []
        advice = {m.notice for m in self.store.all(NoticeMark) if m.id.startswith(f"{tx_id}:{WITNESS}")}
        for n in self.notifications(tx_id):
            if n.id not in advice and (c := known.get(n.conflict_id or "")) and n.severity != "info":
                (trunk if TRUNK in (c.tx_a, c.tx_b) else open_).append((c, n))
        return trunk, open_

    def _read(self, notes: Iterable[Notification]) -> None:
        for n in notes:
            if self.store.get(Notification, n.id) is not None:  # not withdrawn meanwhile
                self.acknowledge(n.id)

    def _early(self, tx_id: str, notes: list[tuple[Conflict, Notification]], limit: int) -> list[str]:
        out = []
        with self.store.atomic():
            told = self.store.get(Digest, tx_id) or Digest(id=tx_id)
            by_peer: dict[str, list[tuple[Conflict, Notification]]] = {}
            for c, n in notes:
                by_peer.setdefault(c.tx_a if c.tx_b == tx_id else c.tx_b, []).append((c, n))
            for peer, about in by_peer.items():
                if peer not in told.peers:
                    told.peers.append(peer)
                    out.append(notices.early(self.get(peer).title, list(dict.fromkeys(c.symbols[0] for c, _ in about if c.symbols)), limit))
                    self._read(n for _, n in about)
            self.store.put(told)
        return out

    def _not_rebased(self, tx_id: str, reason: str, limit: int) -> list[str]:
        """Said once for each reason and trunk, or it would come back at every step of the agent."""
        with self.store.atomic():
            told = self.store.get(Digest, tx_id) or Digest(id=tx_id)
            key = _digest(self.trunk_head(), _stable(reason))
            if told.failed == key:
                return []
            told.failed = key
            self.store.put(told)
        return [notices.clip("A change that concerns you has landed. It is not in your worktree yet" + (
            f", because that was refused: {reason[:limit // 2]}." if reason else "."), limit)]  # how to get it, the caller knows

    def _explain(self, tx: Transaction, before: str, unread: list[tuple[Conflict, Notification]], limit: int) -> list[str]:
        """After a rebase from ``before``: one text per landed transaction, the strongest conflicts first."""
        now, _ = self._unread(tx.id)
        every = {c.id: c for c, _ in [*unread, *now]}
        known = (self.store.get(Digest, tx.id) or Digest(id=tx.id)).explained
        new = sorted((c for i, c in every.items() if i not in known), key=lambda c: (-_STRENGTH.get(c.status, 0), -c.risk, c.id))
        groups: dict[str, tuple[Transaction | None, list[Conflict]]] = {}
        for c in new:
            by = self._who_landed(tx, c)
            groups.setdefault(by.id if by else "", (by, []))[1].append(c)
        if not groups and tx.base_commit != before:
            groups[""] = (None, [])  # nothing to explain, but the files have changed
        out = []
        for by, conflicts in groups.values():
            sha = by.head_commit if by else tx.base_commit
            files = [f for _, f, _ in self.git.changed_files(f"{sha}^" if by else before, sha)]
            head = (f"\"{' '.join(by.title.split())[:80]}\"" if by else "A change on the trunk") + (
                f" has landed and is now in your worktree (it changed {_some(files, 4) or 'no file'}).")
            out.append(notices.landed(head, [(c, self._subject(c, tx, None), c.tx_b == tx.id) for c in conflicts], limit))
        if stuck := self._unresolved(tx):
            out.append(notices.clip(f"The rebase left conflicts in {_some(stuck)}. {_RESOLVE}", limit))
        with self.store.atomic():
            told = self.store.get(Digest, tx.id) or Digest(id=tx.id)
            told.explained, told.failed = [*told.explained, *(c.id for c in new)], ""
            self.store.put(told)
            self._read(n for _, n in [*unread, *now])
        return out

    def abort(self, tx_id: str, reason: str = "") -> Transaction:
        """Give the transaction up and close its worktree. What was in there is kept in a backup ref."""
        with self._commit_lock():  # not in the middle of integrating
            self._tidy(tx_id, committing=True)
            self._landed(self.get(tx_id))
            with self._checkout_lock(), self.store.atomic():
                tx = self.get(tx_id)
                self._set_state(tx, TxState.ABORTED, reason or "aborted")
                self.store.put(Pending(id=tx_id, worktree=tx.worktree, branch=tx.branch, known=self._tree(tx.base_commit)))
                tx.worktree = tx.branch = None
                self._save(tx)
                for c in self._conflicts(tx_id):
                    if c.status != ConflictStatus.RESOLVED:
                        self._close(c, "aborted")
                self._withdraw_standing(tx_id, only=("", WITNESS))
                if self._witnesses:
                    self._witnesses.prune()
            self._finish_pending()
        return self.get(tx_id)

    def reopen(self, tx_id: str, reason: str) -> Transaction:
        """A person decided how an escalated transaction goes on; it gets a fresh set of revisions. Prerequisites that
        will not come are dropped: going on means going on without them."""
        if not reason.strip():
            raise ValueError("say what was decided")
        self._tidy(tx_id)
        with self.store.atomic():
            tx = self._require(tx_id, TxState.ESCALATED, "reopen")
            dead = self._dead(tx)
            tx.depends_on = [d for d in tx.depends_on if d not in dead]
            self._set_state(tx, TxState.ACTIVE, reason + (f" (no longer depends on {', '.join(dead)})" if dead else ""))
            self._save(tx)
            self._update_validation(tx_id, failures=0, repeats=0, waiting_on=[], outcome="")
            self._withdraw_standing(tx_id)
        return tx

    # ------------------------------------------------------------------ what a dead process left behind

    def _tidy(self, tx_id: str = "", strict: bool = False, committing: bool = False) -> None:
        """Complete or undo interrupted operations and say so. The checkout lock is only ever held for moments, so if we
        get it, a journal that is still there belongs to nobody. Trouble with somebody else's is no reason to refuse this
        call, unless it needs the checkouts (``strict``). ``committing``: the caller holds the commit lock."""
        if self._area.is_dir() and any(self._area.iterdir()):
            with self._checkout_lock() as lock:
                for j in carry.pending(self._area):
                    try:
                        self._complete(j, lock)
                    except (GitError, OSError, ValueError) as e:
                        self.store.emit("recovery.failed", j.tx_id, error=f"{type(e).__name__}: {e}")
                        if strict or j.tx_id == tx_id:
                            raise type(e)(f"an interrupted {j.kind} of {j.tx_id} could not be cleared up yet: {e}") from e
        late = [t for t in self.store.all(Trash) if t.until < time.time()]
        if not (late or self.store.all(Pending)):
            return
        if not committing:
            try:
                with gitops.file_lock(self.state_dir / "locks" / "commit.lock", 0):
                    return self._tidy(tx_id, strict, committing=True)
            except gitops.LockTimeout:
                return  # whoever holds it is at it
        self._finish_pending()
        for t in late:
            try:
                kept = gitops.purge(self.git, self.state_dir, t.id, t.head, t.tree)
            except (GitError, OSError) as e:
                self.store.emit("recovery.failed", t.id, error=f"{type(e).__name__}: {e}")
                continue
            self.store.delete(Trash, t.id)
            if kept:
                self._say(t.id, [f"Something was written to the worktree after it was closed. It is kept in {kept}."], "warning")

    def _complete(self, j: carry.Journal, lock: int) -> None:
        done, told = carry.recover(self.git, j, (lock,))
        what = {"publish": "commit", "follow": "update of a checkout"}.get(j.kind, j.kind)
        tx = self.store.get(Transaction, j.tx_id)
        if done:
            if tx is not None and tx.state not in TERMINAL:
                if j.kind == "publish":
                    self._finish(tx, j.data["branch"], j.old, j.new, "; a call that was interrupted right after that is now complete")
                else:
                    self._rebased(j.tx_id, j.data)
            told = [f"A {what} was interrupted after '{j.name}' had moved, and has been completed.", *told]
            carry.forget(j)
        else:
            told = [f"A {what} was interrupted before anything had moved. "
                    + (f"{j.checkout} is as it was before." if j.checkout and not told else ""), *told]
        self.store.emit("recovered", j.tx_id, kind=j.kind, finished=done, details=told)
        if tx is not None:
            self._say(j.tx_id, told, "warning" if len(told) > 1 else "info")

    def _landed(self, tx: Transaction) -> Transaction:
        """An approved transaction may be on the branch already although nobody knows: the journal can be lost too."""
        seen = self._validation(tx.id)
        if tx.state != TxState.APPROVED or not seen.branch or self.trunk_head(seen.branch) == seen.trunk_head:
            return tx
        new = gitops.integrated_as(self.git, seen.branch, seen.trunk_head, seen.tree, tx.id)
        return self._finish(tx, seen.branch, seen.trunk_head, new, "; found there after an interrupted call") if new else tx

    def _tree(self, commit: str) -> str:
        return self.git.run("rev-parse", "--verify", "-q", f"{commit}^{{tree}}", check=False).strip() if commit else ""

    def _say(self, tx_id: str, told: list[str], severity: str = "warning") -> None:
        if told and self.store.get(Transaction, tx_id) is not None:
            text = " ".join(x.strip() for x in told)
            self._notify(tx_id, severity, text, "Check that nothing you need is missing.", key=f"told:{text}")

    # ------------------------------------------------------------------ notifications

    def _announce(self, conflicts: list[Conflict], severity: str | None = None) -> None:
        """Tell the one party that has to adapt, see ``notices``. The other one is left to its work.

        Severity follows evidence, not lifecycle. A conflict that is statically certain or was reproduced by
        a run is critical from the moment it is seen, also while both sides still work: clients lead with
        critical items only, and acting early is cheapest. A suspicion is a warning unless it decides the
        fate of the transaction (``severity``). Overlapping text stays a warning between open transactions,
        because it obliges only whoever commits second, and then to nothing more than a rebase.
        """
        for c in conflicts:
            hit = c.status in (ConflictStatus.DETECTED, ConflictStatus.VERIFIED_REGRESSION)
            if c.status in CLOSED or not (hit or severity == "critical" or c.risk >= self.config.notify_risk):
                continue
            who, other = self._second_and_first(c)
            self._withdraw_notices(c.id, keep=who.id)
            symbol = c.symbols[0] if c.symbols else "the shared files"
            reader = c.tx_b == who.id
            if other is None:
                landed = self._who_landed(who, c)
                stage, commit = "landed", landed.head_commit or "" if landed else self.trunk_head()
                name = f"'{landed.title}' ({landed.id})" if landed else "A change on the trunk"
            else:
                name, commit = f"'{other.title}' ({other.id})", ""
                stage = ("approved" if other.state == TxState.APPROVED else "scheduled" if self._scheduled(who, other)
                         and not self._has_code(other) else "working" if self._has_code(other) else "planned")
            mark = self.store.get(ConflictMark, c.id)
            says = sorted(_stable(x.explanation) for x in c.signals if x.name != "co_change")
            textual = c.kind == ConflictKind.TEXTUAL and other is not None
            nid = self._notify(
                who.id, "critical" if hit and not textual else severity or "warning",
                notices.message(c, stage, name, commit, self._subject(c, who, other), reader),
                notices.step(c, "current" if other is None and who.base_commit == self.trunk_head() else stage, name,
                             symbol, reader), conflict=c.id,
                key=f"{c.id}:{mark.occurrence if mark else 0}:{'|'.join(says)}")
            self._withdraw_notices(c.id, but=nid)  # one conflict, one notice: this one says what is true now

    def _second_and_first(self, c: Conflict) -> tuple[Transaction, Transaction | None]:
        """Who lands second and has to adapt, and who lands first (None: it is on the trunk already).

        In order: whoever is further along, a prerequisite, an adopted schedule, priority, the side whose
        change the other one uses, age. These are the scheduler's own criteria, so both agree by default.
        """
        if TRUNK in (c.tx_a, c.tx_b):
            return self.get(c.tx_b if c.tx_a == TRUNK else c.tx_a), None
        a, b = self.get(c.tx_a), self.get(c.tx_b)
        directed = any(s.name in _DIRECTED for s in c.signals)

        def rank(x: Transaction, y: Transaction) -> tuple:
            progress = 2 if x.state == TxState.APPROVED else 1 if x.state in RUNNING else 0
            return (-progress, x.id not in y.depends_on, self._scheduled(x, y), -x.priority, directed and x.id != c.tx_a, x.created_at, x.id)

        first, second = sorted((a, b), key=lambda t: rank(t, b if t is a else a))
        return second, first

    def _scheduled(self, tx: Transaction, other: Transaction) -> bool:
        """An adopted plan makes ``tx`` wait for ``other``."""
        order = self.store.get(ScheduleOrder, tx.id)
        return order is not None and other.id in order.after

    def adopt(self, plan: SchedulePlan) -> None:
        """Work in the order of this plan. Plans are only advice until they are adopted.

        Overlaps the order settles are no news for whoever goes first, so unread notices to that side are
        withdrawn; whoever waits is told what for.
        """
        ids = {t.tx_id for t in plan.tasks}
        with self.store.atomic():
            now = time.time()
            for t in plan.tasks:
                self.store.put(ScheduleOrder(id=t.tx_id, after=t.wait_for, adopted_at=now))
            self.store.emit("schedule.adopted", orders={t.tx_id: t.wait_for for t in plan.tasks})
        for c in self._conflicts():
            if c.status not in CLOSED and {c.tx_a, c.tx_b} <= ids:
                self._withdraw_notices(c.id)
                self._announce([c])

    def adopted_orders(self) -> list[ScheduleOrder]:
        """The orders from adopted plans for transactions that are still active: whom each of them waits for, and since when."""
        active = {t.id for t in self.list(active_only=True)}
        return [o for o in self.store.all(ScheduleOrder) if o.id in active]

    def _withdraw_notices(self, conflict_id: str, keep: str | None = None, but: str | None = None) -> None:
        """Unread notices that no longer describe what their reader should do."""
        with self.store.atomic():
            standing = {m.notice for m in self.store.all(NoticeMark)}
            for n in self.store.all(Notification):
                if n.conflict_id == conflict_id and n.tx_id != keep and n.id != but and n.id not in standing \
                        and not n.acknowledged:
                    self.store.delete(Notification, n.id)
                    self.store.emit("notification.withdrawn", n.id, tx=n.tx_id, conflict=conflict_id)

    def _who_landed(self, tx: Transaction, c: Conflict) -> Transaction | None:
        """The committed transaction behind a conflict with the trunk: the last one since ``tx`` started that changed
        its subject, or else the code that uses the subject, which is what landed if ``tx`` made the change."""
        anchor = self._validation(tx.id).anchor or tx.base_commit
        shas = self.git.run("rev-list", f"{anchor}..{self.trunk_head()}", check=False).split()
        done = {t.head_commit: {x for w in t.actual_writes for x in (w.symbol_id, w.symbol_id.split("::")[0])}
                for t in self.store.all(Transaction) if t.state == TxState.COMMITTED}
        users = {s for i in c.affected for s in i.path}
        for wanted in ({*c.symbols[:1]}, {*c.symbols}, users):
            for sha in shas:
                if done.get(sha, set()) & wanted:
                    return next(t for t in self.store.all(Transaction) if t.head_commit == sha and t.state == TxState.COMMITTED)
        return None

    def _subject(self, c: Conflict, who: Transaction, other: Transaction | None) -> notices.Subject | None:
        """The symbol before and after the other side's change, as far as there is code to show."""
        sid = c.symbols[0] if c.symbols else ""
        if other is None:
            before, after = self._validation(who.id).anchor or who.base_commit, self.trunk_head()
            old, new = self.engine.snapshot(before), self.engine.snapshot(after)
        else:
            if not self._has_code(other):
                return None
            before, new = other.base_commit, self._head_snapshot(other)
            if new is None:
                return None
            old = self.engine.snapshot(before)
            after = other.worktree if new.ref.startswith("worktree:") else new.ref
        a = old.nodes.get(sid)
        b = new.nodes.get(sid) or next((new.nodes[s] for s in c.symbols[1:2] if s in new.nodes and s not in old.nodes
                                        and c.kind == ConflictKind.REMOVED_OR_RENAMED), None)
        if a is None and b is None:
            return None

        def source(where, node: Node | None) -> str:
            try:
                return self.engine.source(where, node) if node and node.path else ""
            except (OSError, KeyError, ValueError, GitError):
                return ""

        return notices.Subject(sid, a, b, source(before, a), source(after, b))

    def _tell(self, tx_id: str, t: Tell) -> None:
        """A notice that holds until it is withdrawn. If the same comes back after that, it is news again."""
        with self.store.atomic():
            mark = self.store.get(NoticeMark, f"{tx_id}:{t.key}")
            if mark is None:
                mark = NoticeMark(id=f"{tx_id}:{t.key}", tx_id=tx_id)
            elif not mark.holds:
                mark.holds, mark.occurrence = True, mark.occurrence + 1
            mark.notice = self._notify(tx_id, t.severity, t.message, t.action, f"{t.key}#{mark.occurrence}", t.conflict)
            self.store.put(mark)

    def _withdraw_standing(self, tx_id: str, keep: Iterable[str] = (), only: tuple[str, ...] = ("",)) -> None:
        """The notices about the state of a transaction that stop being true, except those with a key in ``keep``. Those of
        the witness check do not depend on the state and stay unless ``only`` names them."""
        every = any(x.startswith(WITNESS) for x in only)
        with self.store.atomic():
            for m in self.store.all(NoticeMark):
                key = m.id.partition(":")[2]
                if m.tx_id != tx_id or not m.holds or key in set(keep) or not key.startswith(only) or (
                        key.startswith(WITNESS) and not every):
                    continue
                m.holds = False
                self.store.put(m)
                n = self.store.get(Notification, m.notice)
                if n is not None and not n.acknowledged:
                    self.store.delete(Notification, n.id)
                    self.store.emit("notification.withdrawn", n.id, tx=tx_id, conflict=n.conflict_id)

    def _notify(self, tx_id: str, severity: str, message: str, action: str, key: str, conflict: str | None = None) -> str:
        """Once per key. A repeat is sent only when it became more serious than what was said before."""
        nid = "ntf_" + _digest(tx_id, key)[:12]
        with self.store.atomic():
            old = self.store.get(Notification, nid)
            if old is not None and _LEVELS.index(old.severity) >= _LEVELS.index(severity):
                if not old.acknowledged and (old.message, old.action, old.conflict_id) != (message, action, conflict):
                    old.message, old.action, old.conflict_id = message, action, conflict  # still unread, so let it say what is true now
                    self.store.put(old)
                return nid
            self.store.put(Notification(id=nid, tx_id=tx_id, conflict_id=conflict, severity=severity, message=message,
                                        action=action))
            self.store.emit("notification", nid, tx=tx_id, severity=severity, conflict=conflict)
        return nid

    # ------------------------------------------------------------------ state

    def _tx_lock(self, tx_id: str):
        self.get(tx_id)  # an id that exists is safe to use in a file name
        return gitops.file_lock(self.state_dir / "locks" / f"{tx_id}.lock", self.config.lock_timeout)

    def _commit_lock(self):
        return gitops.file_lock(self.state_dir / "locks" / "commit.lock", self.config.lock_timeout)

    def _checkout_lock(self):
        """Held while the files of a checkout or worktree change, which takes moments, never while tests run."""
        return gitops.file_lock(self.state_dir / "locks" / "checkout.lock", self.config.lock_timeout)

    def _open(self, tx_id: str, what: str) -> Transaction:
        tx = self.get(tx_id)
        if tx.state in TERMINAL:
            raise IllegalTransition(tx_id, tx.state, what)
        return tx

    def _require(self, tx_id: str, state: TxState, what: str) -> Transaction:
        tx = self.get(tx_id)
        if tx.state != state:
            raise IllegalTransition(tx_id, tx.state, what)
        return tx

    def _recover(self, tx_id: str) -> Transaction:
        """We hold the lock, so a running state was left behind by a process that died."""
        tx = self._landed(self.get(tx_id))
        return self._move(tx_id, TxState.ACTIVE, "an earlier validation was interrupted") if tx.state in RUNNING else tx

    def _give_back(self, tx_id: str, error: BaseException) -> None:
        with self.store.atomic():
            if self.get(tx_id).state in RUNNING:
                self._move(tx_id, TxState.ACTIVE, f"validation did not finish: {type(error).__name__}: {error}")

    def _set_state(self, tx: Transaction, state: TxState, reason: str) -> None:
        """The only place where a state changes. The caller saves, inside ``atomic``.

        Whoever waits for an approved transaction to land is released here when it will not, whatever the reason.
        """
        if state not in TRANSITIONS[tx.state]:
            raise IllegalTransition(tx.id, tx.state, state)
        old, tx.state, tx.decision_reason = tx.state, state, reason
        if state not in (TxState.APPROVED, TxState.COMMITTED):
            tx.evidence = ""
        self.store.emit("tx.state", tx.id, old=old.value, new=state.value, reason=reason)
        if state in (*RUNNING, TxState.APPROVED, TxState.COMMITTED) or old not in (*RUNNING, TxState.APPROVED) \
                and state != TxState.ABORTED:
            return
        for other in self.list(active_only=True):
            if other.id == tx.id:
                continue
            needs, waits = tx.id in other.depends_on, tx.id in self._validation(other.id).waiting_on
            if needs and state == TxState.ABORTED:
                self._tell(other.id, _dead(tx.id, f"prerequisite '{tx.title}' ({tx.id}) was aborted"))
            if waits and other.state in WAITING and (not needs or state == TxState.ABORTED):
                self._release(other, tx, "was aborted" if state == TxState.ABORTED else "is no longer approved", tell=not needs)

    def _move(self, tx_id: str, state: TxState, reason: str) -> Transaction:
        with self.store.atomic():
            tx = self.get(tx_id)
            self._set_state(tx, state, reason)
            self._save(tx)
        return tx

    def _awaited(self, tx: Transaction, other: str) -> bool:
        """Can what ``tx`` wants to wait for still happen?"""
        state = self.get(other).state
        return state not in TERMINAL if other in tx.depends_on else state in (TxState.APPROVED, TxState.VALIDATING)

    def _settle(self, tx_id: str, state: TxState, reason: str, evidence: str = "", tell: Iterable[Tell] = (),
                **covered) -> Transaction:
        """Write a decision with the notices that belong to it, unless the transaction was aborted meanwhile."""
        with self.store.atomic():
            tx, rec = self.get(tx_id), self._validation(tx_id)
            if tx.state in TERMINAL:
                return tx
            for other in covered.get("waiting_on", ()):
                if not self._awaited(tx, other):
                    raise LookAgain(f"{other} is {self.get(other).state.value} now")
            failures, repeats, tell = rec.failures, rec.repeats, list(tell)
            if state == TxState.NEEDS_REVISION:
                if rec.outcome != state.value or rec.tx_head != covered.get("tx_head", rec.tx_head):
                    failures, repeats = failures + 1, 0
                else:
                    repeats += 1
                if failures > self.config.max_failures or repeats > self.config.max_repeats:
                    state = TxState.ESCALATED
                    reason = (f"{failures - 1} revisions did not solve it: {reason}" if failures > self.config.max_failures else
                              f"proposed {repeats + 1} times without a change: {reason}")
                    covered = {**covered, "waiting_on": []}  # for a person, not for the peer
            elif state == TxState.APPROVED:
                failures = repeats = 0
            self._set_state(tx, state, reason)
            tx.evidence = evidence
            self._save(tx)
            self._update_validation(tx_id, **{"waiting_on": [], **covered, "failures": failures, "repeats": repeats,
                                              "outcome": state.value})
            self._withdraw_standing(tx_id, keep=[t.key for t in tell])
            for t in tell:
                self._tell(tx_id, t)
        return tx

    def _reject(self, tx_id: str, reason: str, action: str) -> Transaction:
        """Without looking at the content."""
        return self._settle(tx_id, TxState.NEEDS_REVISION, reason, tell=[
            Tell(f"reject:{reason}", reason[0].upper() + reason[1:] + ".", action)])

    def _save(self, tx: Transaction) -> None:
        tx.updated_at = time.time()
        self.store.put(tx)

    def _validation(self, tx_id: str) -> Validation:
        return self.store.get(Validation, tx_id) or Validation(id=tx_id)

    def _update_validation(self, tx_id: str, **changes) -> None:
        with self.store.atomic():
            self.store.put(self._validation(tx_id).model_copy(update={**changes, "at": time.time()}))


# ---------------------------------------------------------------------- helpers

_RESOLVE = ("Edit the files until no conflict markers are left. Where there are none, Git kept one side: change the file, or "
            "settle it with 'git add <file>' (keep it as it is) or 'git rm <file>' in the worktree. Then propose again.")
_PROSE = (AssumptionKind.BEHAVIOR, AssumptionKind.INVARIANT)
_LEVELS = ("info", "warning", "critical")
_STRENGTH = {ConflictStatus.VERIFIED_REGRESSION: 3, ConflictStatus.DETECTED: 2, ConflictStatus.SUSPECTED: 1, ConflictStatus.UNVERIFIED: 1}
_JUDGED = (ConflictStatus.VERIFIED_REGRESSION, ConflictStatus.VERIFIED_COMPATIBLE, ConflictStatus.UNVERIFIED)
# Signals that say which side depends on which. The rest describe the pair as a whole.
_DIRECTED = frozenset({
    "removed_symbol_used", "call_incompatible", "removed_field_used", "async_changed", "assumption_violated",
    "assumption_at_risk", "argument_meaning_changed", "return_changed", "default_changed", "value_changed",
    "schema_or_config_changed", "interface_changed", "intended_overlap", "read_version_mismatch",
    "runtime_dependency", "transitive_dependency",
})


def _new_failures(report: VerificationReport) -> list[str]:
    """Tests that fail with the transaction alone and did not fail on its base."""
    runs = {r.label: {o.node_id for o in r.outcomes if o.outcome in ("failed", "error", "timeout")} for r in report.runs}
    return sorted(runs.get("a", set()) - runs.get("base", set()))


def _dead(other: str, why: str) -> Tell:
    return Tell(f"dead:{other}", why[0].upper() + why[1:] + ".",
                "Decide whether this work still makes sense without it. If so, a person can reopen this transaction, which "
                "drops the prerequisite; if not, abort it.")


def _lacks_tests(evidence: str, unexercised: list[str]) -> bool:
    """Until its callers use ``TransactionManager.rests_on``."""
    return Basis(evidence, unexercised).lacks_tests


def _digest(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()


def _content(snap: Snapshot) -> str:
    return _digest_files(snap.file_hashes)


def _digest_files(files: dict[str, str]) -> str:
    return _digest(*(f"{p}={h}" for p, h in sorted(files.items())))


def _stable(text: str) -> str:
    """Line numbers move with unrelated edits and do not make a finding new."""
    return re.sub(r":\d+\b", "", text)


def _some(items: list[str], limit: int = 5) -> str:
    return ", ".join(items[:limit]) + (f" and {len(items) - limit} more" if len(items) > limit else "")


def _expected(kind: AssumptionKind, node: Node | None) -> str:
    if node is None:
        return ""
    if kind == AssumptionKind.VALUE:
        return node.value or ""
    return node.body_hash if kind in _PROSE else node.sig_hash


def _inferred_assumption(node: Node, confidence: float) -> Assumption | None:
    if node.value is not None:
        kind, says = AssumptionKind.VALUE, f"{node.name} is {node.value[:80]}"
    elif node.fields:
        kind, says = AssumptionKind.FIELDS, f"{node.name} has {', '.join(list(node.fields)[:12])}"
    elif node.signature is not None:
        kind, says = AssumptionKind.SIGNATURE, f"{node.name} can be called as today"
    else:
        return None
    return Assumption(symbol_id=node.id, kind=kind, statement=says, expected=_expected(kind, node),
                      confidence=round(confidence, 4))


def _refresh(tx: Transaction, old: Snapshot, new: Snapshot) -> list[str]:
    """Adopt the versions of ``new``. Returns the declared assumptions whose subject changed."""
    for r in tx.read_set:
        if node := new.nodes.get(r.symbol_id):
            r.sig_hash, r.body_hash = node.sig_hash, node.body_hash
    moved = []
    for a in tx.assumptions:
        before, now = old.nodes.get(a.symbol_id), new.nodes.get(a.symbol_id)
        if now is None:
            if before is not None:
                a.status = "violated"
                moved.append(f"{a.statement} (`{a.symbol_id}` is gone)")
            continue
        want = _expected(a.kind, now)
        if before is not None and want != _expected(a.kind, before):
            if a.source != Source.INFERRED:
                a.status = "suspect"
                moved.append(a.statement)
            a.expected = want
    return moved
