"""Connects the optional witness check (``helix.witness``) with the transactions. Exists only if the check is enabled.

ADVICE ONLY. What is found is kept in documents of its own and laid over the conflicts when somebody reads them
(``overlay``). Detection, validation, scheduling and commits read the stored conflicts and never see any of it.

NEVER IN THE WAY. ``kick`` starts a background thread after ``propose`` or ``commit`` has given its locks back. A round
takes only a lock of its own, so a request may take minutes or fail and nobody waits. What is left to do is worked out from
the store each time; a round that dies with its process is made up for by the next one.

ONE REQUEST FOR MANY CHANGES. A round first waits ``ManagerConfig.witness_delay`` seconds for more proposals; those that
arrive while it runs share the next one. In a round:

1. Known witnesses run again wherever a version changed. That needs no model.
2. Pairs without a standing witness that were not examined in their present versions are put to the checker together. It
   recognises a pair by its two patches, so landing or rebasing a change asks nothing again.
3. The result counts only if both versions are still the present ones. Otherwise the witness is kept without telling
   anybody, and step 1 of the next round tries it first.
"""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Iterable
from itertools import combinations
from typing import TYPE_CHECKING

from ..conflict.detector import TRUNK
from ..core.gitio import GitError
from ..core.models import Conflict, ConflictKind, ConflictStatus, ConflictWitness, Notification, Signal, Transaction, TxState
from . import gitops, notices
from .states import TERMINAL, Examined, Finding, NoticeMark, Tell

if TYPE_CHECKING:
    from ..witness import WitnessChecker, WitnessReport
    from .manager import TransactionManager

KEY = "witness:"  # begins the key of every notice made here
_CLOSED = (ConflictStatus.RESOLVED, ConflictStatus.VERIFIED_COMPATIBLE)
_BUSY = (TxState.PROPOSED, TxState.VALIDATING)


def _id(prefix: str, *parts: str) -> str:
    return prefix + hashlib.sha256("\x1f".join(parts).encode()).hexdigest()[:12]


class Witnesses:
    def __init__(self, manager: TransactionManager, checker: WitnessChecker):
        self.m, self.checker, self.store, self.git = manager, checker, manager.store, manager.git
        self._guard, self._stop = threading.Lock(), threading.Event()
        self._wanted, self._worker = False, None

    # ------------------------------------------------------------------ when

    def kick(self) -> None:
        """Something was proposed or has landed. Returns at once and never raises."""
        with self._guard:
            self._wanted = True
            if self._worker is not None or self._stop.is_set():
                return
            self._worker = threading.Thread(target=self._work, name="helix-witness", daemon=True)
            try:
                self._worker.start()
            except RuntimeError:  # no more threads: the next event tries again
                self._worker = None

    def _work(self) -> None:
        while not self._stop.wait(self.m.config.witness_delay):
            with self._guard:
                self._wanted = False
            try:
                self.round()
            except Exception as e:  # noqa: BLE001 - advice must not disturb anybody
                try:
                    self.store.emit("witness.failed", error=f"{type(e).__name__}: {e}")
                except Exception:  # noqa: BLE001 - the store was closed
                    return
            with self._guard:
                if not self._wanted:
                    self._worker = None
                    return

    def close(self, timeout: float) -> None:
        self._stop.set()
        if (worker := self._worker) is not None:
            worker.join(timeout)

    def round(self) -> list[WitnessReport]:
        reports: list[WitnessReport] = []
        with gitops.file_lock(self.m.state_dir / "locks" / "witness-round.lock", self.m.config.lock_timeout):
            for _ in range(3):
                trunk = self.m.trunk_head()
                self.prune()
                self._run_again(trunk)
                new = self._examine(trunk)
                reports += new
                if self.m.trunk_head() == trunk or any(r.status != "done" for r in new):
                    break
        return reports

    # ------------------------------------------------------------------ versions

    def _landed(self, side: str, f: Finding | None = None) -> str:
        """The commit on the trunk that brought this side there, if it has landed."""
        if side == TRUNK:
            return f.landed if f else ""
        tx = self.store.get(Transaction, side)
        here = tx is not None and tx.state == TxState.COMMITTED and self.m._validation(side).landed in ("", self.m.trunk())
        return (tx.head_commit or "") if tx and here else ""

    def _open(self, side: str) -> Transaction | None:
        tx = self.store.get(Transaction, side) if side != TRUNK else None
        return tx if tx is not None and tx.state not in TERMINAL else None

    def _untouched(self, tx: Transaction, head: str) -> bool:
        """Is ``head`` still all there is to this transaction?"""
        if tx.head_commit != head:
            return False
        if not tx.worktree:
            return True
        try:
            tree = [self.git.run("rev-parse", "--verify", f"{ref}^{{tree}}", cwd=tx.worktree) for ref in ("HEAD", head)]
            return tree[0] == tree[1] and gitops.is_clean(self.git, tx.worktree, untracked=True)
        except (GitError, OSError):
            return False

    def _present(self, side: str, head: str, trunk: str) -> bool:
        """Is what was examined still the present version, or has exactly that landed meanwhile?"""
        if side == TRUNK:
            return self.m.trunk_head() == trunk
        if tx := self._open(side):
            return self._untouched(tx, head)
        return bool(self._landed(side)) and self.m._validation(side).tx_head == head

    def _frozen(self) -> dict[str, Transaction]:
        """The open transactions whose present content is the one that was proposed."""
        return {t.id: t for t in self.m.list(active_only=True) if t.state not in _BUSY and t.head_commit
                and self.m._validation(t.id).tx_head == t.head_commit and self._untouched(t, t.head_commit)}

    # ------------------------------------------------------------------ step 1: what is known already

    def _run_again(self, trunk: str) -> None:
        from ..verify.sandbox import IsolationUnavailable, Sandbox
        from ..verify.trees import Trees
        from ..witness.rules import Bench

        frozen, todo = self._frozen(), []
        for f in self.store.all(Finding):
            if all(s in frozen or self._landed(s, f) for s in f.sides):  # otherwise somebody is at work on it
                now = {s: frozen[s].head_commit or "" for s in f.sides if s in frozen}
                if f.versions != [trunk, *sorted(now.values())]:
                    todo.append((f, now))
        if not todo:
            return
        config = self.checker.config
        try:
            sandbox = Sandbox.select(config.limits, require_isolation=True)
        except IsolationUnavailable as e:
            self.store.emit("witness.failed", error=str(e))
            return
        trees = Trees(self.m.root)
        try:
            bench = Bench(trees, sandbox, self.m.root, config.python)
            for f, now in todo:
                try:
                    states = self._again(trees, bench, f, now, trunk)
                except (GitError, OSError, ValueError) as e:
                    self.store.emit("witness.failed", f.id, error=f"{type(e).__name__}: {e}")
                    continue
                if not all(self._present(s, h, trunk) for s, h in now.items()):
                    continue
                with self.store.atomic():
                    if (f := self.store.get(Finding, f.id)) is None:
                        continue
                    f.holds, f.outcomes = states is not None, states or f.outcomes
                    f.heads, f.versions = {**f.heads, **now}, [trunk, *sorted(now.values())]
                    self.store.put(f)
                    self._publish(f.sides)
        finally:
            trees.close()

    def _again(self, trees, bench, f: Finding, heads: dict[str, str], trunk: str) -> dict[str, str] | None:
        """The outcome on each side if the test is still a witness, by the rules of ``witness.rules``."""
        from ..witness.report import Outcome
        from ..witness.rules import functions, verdict

        def on(ours: str, theirs: str) -> str | None:
            tree, clash = trees.merge(ours, theirs)
            return None if clash else trees.commit(tree, ours, theirs)

        placed = {s: on(trunk, h) for s, h in heads.items()}
        both = on(*(placed[s] or "" for s in f.sides)) if len(heads) == 2 and all(placed.values()) else \
            next(iter(placed.values())) if len(heads) == 1 else None
        names = functions(f.test)
        if both is None or not names:
            return None
        combined = bench.run(both, f.test, names)
        if all(o.state != "fails" for o, _ in combined.values()):
            return None
        sides = []
        for s in f.sides:
            if s not in heads:
                sides.append(bench.run(trunk, f.test, names, both))
            elif len(heads) == 2:
                sides.append(bench.run(placed[s], f.test, names, both))
            elif not gitops.contains(self.git, heads[s], self._landed(next(x for x in f.sides if x != s), f)):
                sides.append(bench.run(heads[s], f.test, names, both))
            else:  # rebased onto the other side: it does not exist alone any more, so what was seen before stands
                sides.append(dict.fromkeys(names, (Outcome(state=f.outcomes.get(s, "passes")), {})))
        for n in names:
            if not verdict(combined[n], [side[n] for side in sides]):
                return {s: side[n][0].state for s, side in zip(f.sides, sides, strict=True)}
        return None

    # ------------------------------------------------------------------ step 2: what nobody has looked at

    def _examine(self, trunk: str) -> list[WitnessReport]:
        from ..witness import Change

        # Rejected work will change, and would be paid for again; it takes part once it is proposed anew.
        frozen = {i: t for i, t in self._frozen().items() if t.state != TxState.NEEDS_REVISION}
        heads = {i: t.head_commit or "" for i, t in frozen.items()}
        standing = [f for f in self.store.all(Finding) if f.holds]
        pairs = {frozenset(p) for p in combinations(frozen, 2) if self.store.get(Examined, self._pair(heads, *p)) is None}
        pairs -= {frozenset(f.sides) for f in standing}
        since: dict[str, list[str]] = {}  # where the work began -> transactions that have not been seen with what landed since
        for i, head in heads.items():
            base = gitops.merge_base(self.git, trunk, head)
            if not base or base == trunk or self.store.get(Examined, self._pair({**heads, TRUNK: trunk}, TRUNK, i)):
                continue
            known = {self._landed(s, f) for f in standing if i in f.sides for s in f.sides if s != i and s != TRUNK}
            if set(self._log(base, trunk)) - known:
                since.setdefault(base, []).append(i)

        def change(i: str) -> Change:
            t = frozen[i]
            return Change(i, commit=heads[i], title=t.title, task="\n".join(x for x in (t.objective, *t.expected_behavior) if x))

        reports = []
        for base, members in since.items():
            log = [c for c in self.git.log(f"{base}..{trunk}", first_parent=True)][::-1]
            landed = Change(TRUNK, commit=trunk, title="What has landed since the other changes began",
                            task="\n".join(f"- {c.subject}" for c in log), parts=tuple(c.sha for c in log))
            reports.append(self._check(base, [landed, *map(change, members)], {**heads, TRUNK: trunk}, trunk))
            pairs -= {frozenset(p) for p in combinations(members, 2)}
        if pairs:
            members = sorted(set().union(*pairs), key=lambda i: (frozen[i].created_at, i))
            reports.append(self._check(trunk, list(map(change, members)), heads, trunk))
        return reports

    def _log(self, base: str, trunk: str) -> list[str]:
        return self.git.run("rev-list", "--first-parent", f"{base}..{trunk}").split()

    @staticmethod
    def _pair(heads: dict[str, str], a: str, b: str) -> str:
        return _id("wx_", *sorted((heads[a], heads[b])))

    def _check(self, base: str, changes: list, heads: dict[str, str], trunk: str) -> WitnessReport:
        report = self.checker.check(base, changes)
        ids = [c.id for c in changes]
        if report.status != "done":
            return report  # it says why; the pairs count as not examined
        present = {i: self._present(i, heads[i], trunk) for i in ids}
        with self.store.atomic():
            for a, b in combinations(ids, 2):
                self.store.put(Examined(id=self._pair(heads, a, b), changes=[a, b]))
            touched = {}
            for d in report.dropped:
                if d.pair and (f := self.store.get(Finding, self._finding(self._sides(d.pair, d.test, base, trunk), d.test))) and f.holds:
                    f.holds = False  # it was one before
                    self.store.put(f)
                    touched[f.sides] = None
            for w in report.witnesses:
                sides = self._sides(w.pair, w.test, base, trunk)
                f = self.store.get(Finding, self._finding(sides, w.test)) or Finding(id=self._finding(sides, w.test), sides=sides, test=w.test)
                named = dict(zip(w.pair, sides, strict=True)) if self._matches(w.pair, sides) else dict(zip(w.pair, sides[::-1], strict=True))
                f.reason, f.landed = w.reason, trunk if TRUNK in sides else ""
                f.outcomes = {named[i]: w.outcomes[i].state for i in w.pair}
                f.heads = {**f.heads, **{i: heads[i] for i in w.pair if i != TRUNK}}
                f.versions = [base if TRUNK not in w.pair else trunk, *sorted(heads[i] for i in w.pair if i != TRUNK)]
                f.holds = all(present[i] and (i == TRUNK or self._same(i, heads[i])) for i in w.pair)
                self.store.put(f)
                touched[f.sides] = None
            self.prune()
            for sides in touched:
                self._publish(sides)
        return report

    def _same(self, side: str, head: str) -> bool:
        """The cheap part of ``_present``, for use inside a database transaction."""
        tx = self._open(side)
        return tx.head_commit == head if tx else bool(self._landed(side))

    @staticmethod
    def _matches(pair: tuple[str, str], sides: tuple[str, str]) -> bool:
        return any(p == s != TRUNK for p, s in zip(pair, sides, strict=True))

    @staticmethod
    def _finding(sides: Iterable[str], test: str) -> str:
        return _id("wf_", *sorted(sides), test)

    def _sides(self, pair: tuple[str, str], test: str, base: str, trunk: str) -> tuple[str, str]:
        """Who a pair with the trunk is really about: whoever the same test already named, or the only one that landed."""
        if TRUNK not in pair:
            return min(pair), max(pair)
        mine = next(i for i in pair if i != TRUNK)
        for f in self.store.all(Finding):
            if f.test == test and mine in f.sides and all(s == mine or self._landed(s, f) for s in f.sides):
                return f.sides
        log = self._log(base, trunk)
        only = [t.id for t in self.m.list() if t.state == TxState.COMMITTED and t.head_commit in log] if len(log) == 1 else []
        other = only[0] if only else TRUNK
        return min(other, mine), max(other, mine)

    # ------------------------------------------------------------------ telling

    def prune(self) -> None:
        """Forget what nobody can use any more: one side was given up, or both have landed."""
        with self.store.atomic():
            for f in self.store.all(Finding):
                live = [self._open(s) for s in f.sides]
                if not any(live) or not all(t or self._landed(s, f) for t, s in zip(live, f.sides, strict=True)):
                    self._withdraw(f)
                    self.store.delete(Finding, f.id)
            for x in self.store.all(Examined):
                if not all(s == TRUNK or self._open(s) for s in x.changes):
                    self.store.delete(Examined, x.id)

    def _withdraw(self, f: Finding) -> None:
        for s in f.sides:
            if s != TRUNK:
                self.m._withdraw_standing(s, only=(KEY + f.id,))

    def _of(self, sides: Iterable[str]) -> list[Finding]:
        """The standing witnesses of a pair; whoever was told about one goes on with that one."""
        found = [f for f in self.store.all(Finding) if set(f.sides) == set(sides) and f.holds]
        return sorted(found, key=lambda f: (not f.told, f.created_at, f.id))

    def _publish(self, sides: tuple[str, str]) -> None:
        """One notice per pair and reader, about the first standing witness. The others are counted."""
        standing = self._of(sides)
        for f in self.store.all(Finding):
            if set(f.sides) == set(sides) and f.told and f not in standing[:1]:
                self._withdraw(f)
                f.told = {}
                self.store.put(f)
        if not standing:
            return
        f = standing[0]
        for s in f.sides:
            if (tx := self._open(s)) is None:
                continue
            other = next(x for x in f.sides if x != s)
            key, head, read = KEY + f.id, f.heads.get(s, ""), False
            if f.told.get(s, head) != head:
                mark = self.store.get(NoticeMark, f"{tx.id}:{key}")
                note = self.store.get(Notification, mark.notice) if mark else None
                read = note is not None and note.acknowledged
            text = notices.witness(self._name(other), bool(self._landed(other, f)), f.outcomes.get(s, ""), f.outcomes.get(other, ""),
                                   f.reason, f.test, len(standing) - 1, still=read)
            if read:  # it was told about an earlier version, and silence would now look like success
                self.m._withdraw_standing(s, only=(f"{key}:",))
                key += f":{head[:12]}"
            if read or f.told.get(s) != head or not self._was_read(s, key):
                self.m._tell(s, Tell(key, text, notices.WITNESS_STEP, "warning", self._conflict(f, self.m._conflicts(s)).id))
            f.told[s] = head
        self.store.put(f)

    def _was_read(self, tx_id: str, key: str) -> bool:
        mark = self.store.get(NoticeMark, f"{tx_id}:{key}")
        note = self.store.get(Notification, mark.notice) if mark and mark.holds else None
        return note is not None and note.acknowledged

    def _name(self, side: str) -> str:
        tx = self.store.get(Transaction, side) if side != TRUNK else None
        return tx.title if tx else ""

    def digest(self, tx_id: str, limit: int) -> tuple[list[str], list[Notification]]:
        """Texts for the agent of this transaction, and the notices that are read with them."""
        texts, read, tx = [], [], self.m.get(tx_id)
        standing = {f.id: f for f in self.store.all(Finding) if f.holds and f.heads.get(tx_id) == tx.head_commit}
        for m in self.store.all(NoticeMark):
            key = m.id.partition(":")[2]
            if m.tx_id != tx_id or not m.holds or not key.startswith(KEY) or key.split(":")[1] not in standing:
                continue
            n = self.store.get(Notification, m.notice)
            if n is not None and not n.acknowledged:
                texts.append(notices.clip(n.message, max(limit - len(n.action) - 1, 80)) + "\n" + n.action)
                read.append(n)
        return texts, read

    # ------------------------------------------------------------------ evidence on conflicts, for whoever reads them

    def overlay(self, conflicts: list[Conflict], tx_id: str | None) -> list[Conflict]:
        """``conflicts`` with the witnesses on them, and a suspicion for each pair that had no open conflict."""
        out = list(conflicts)
        for f in self.store.all(Finding):
            live = {s: t for s in f.sides if (t := self._open(s))}
            if f.holds and live and tx_id in (None, *live) and all(f.heads.get(s) == t.head_commit for s, t in live.items()):
                c = self._conflict(f, out)
                if not any(x is c for x in out):
                    out.append(c)
                c.signals.append(Signal(name="witness", value=1.0, weight=0.0, explanation=notices.witness_fact(
                    *map(self._name, f.sides), *(f.outcomes.get(s, "") for s in f.sides))))
                c.witnesses.append(ConflictWitness(reason=f.reason, test=f.test, one_sided=f.one_sided))
        return out

    def conflict(self, conflict_id: str) -> Conflict | None:
        return next((c for c in self.overlay(self.m._conflicts(), None) if c.id == conflict_id), None)

    def _conflict(self, f: Finding, among: list[Conflict]) -> Conflict:
        """The open conflict this is evidence for. A new one is only a suspicion: a model wrote the test."""
        a, b = sorted((TRUNK if self._landed(s, f) else s for s in f.sides), key=lambda s: s != TRUNK)
        known = [c for c in among if {c.tx_a, c.tx_b} == {a, b} and c.status not in _CLOSED]
        if known:
            return max(known, key=lambda c: (c.status in (ConflictStatus.DETECTED, ConflictStatus.VERIFIED_REGRESSION), c.risk, c.id))
        return Conflict(id=_id("cf_wit", *sorted((a, b))), tx_a=a, tx_b=b, kind=ConflictKind.BEHAVIOR, status=ConflictStatus.SUSPECTED,
                        risk=self.m.config.notify_risk, first_seen_by="witness", created_at=f.created_at, updated_at=f.created_at,
                        explanation=notices.witness_fact(*map(self._name, f.sides), *(f.outcomes.get(s, "") for s in f.sides)),
                        suggested_action=notices.WITNESS_STEP)


__all__ = ["KEY", "Witnesses"]
