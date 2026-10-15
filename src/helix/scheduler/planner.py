"""Which transactions should start together, which should talk to each other, and which should wait.

Every pair (i, j) without a prerequisite between them gets the cheapest of three modes. ``i`` is the one
that would go first, ``p`` the predicted conflict risk of the pair, ``d`` a transaction's own effort,
``v`` its validation cost::

    rework(j)       = redo * d_j + v_j                   redo part of j, then validate it again
    C(optimistic)   = p * rework(j)
    C(coordinated)  = overhead * (d_i + d_j) + (1 - avoided) * p * rework(j)
    C(sequenced)    = wait * (d_i + v_i)                 j starts only when i has landed

So a pair is sequenced exactly when the rework still expected under coordination, plus the cost of
coordinating, exceeds the weighted serial delay. High risk alone is not enough: if j is small compared
with i, redoing j is cheaper than waiting for i.

The four constants (``SchedulerConfig``) are stated assumptions, not measurements. ``wait`` is below 1
because waiting costs time only, while rework costs time and tokens. ``p`` is a ranking score, so costs
order alternatives; they do not predict minutes.

``avoided``, the share of conflicts that sharing contracts prevents, is the least certain: whether notices
prevent conflicts at all is an open research question. The default choice IS sensitive to it. For two
equal tasks (d = 1, v = 0.05) a pair is coordinated from risk 0.27 and sequenced from 0.72. If notices
prevent nothing, coordination is never worth it and pairs are sequenced above 0.49; if they prevent
everything, nothing is sequenced. So the decision not to wait is robust below risk 0.49 and hangs on the
assumption above it. A plan names every pair whose decision would flip, and at which value.
``d`` is ``estimated_scope`` when given, otherwise a relative figure from the
complexity and number of the symbols to be written.

What is known is not weighed
----------------------------
The costs above are for predictions. Three things take precedence, whatever the policy:

- prerequisites (``depends_on``) and waits that already exist (a deferred transaction waiting for another);
- a verified regression or a statically certain conflict between two transactions, stored or found now: the
  combination is broken, so the second one is sequenced and has to be revised on top of the first;
- a passed run multiplies the risk of a suspected conflict by ``missed`` (by default 1, no effect), for exactly the
  contents that were run and only if a passing test ran the reader's code into the changed symbol. A run that
  never touched the suspicion says nothing about it. A certain conflict stands even then.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from ..conflict.coverage import Outcome, outcome
from ..core.gitio import GitError
from ..core.models import (
    Conflict,
    ConflictStatus,
    NodeKind,
    ScheduledTask,
    SchedulePlan,
    Snapshot,
    Transaction,
    TxState,
    VerificationReport,
)
from ..transactions.states import TERMINAL, ScheduleOrder, Validation

POLICIES = ("optimistic", "adaptive", "sequential")
KNOWN = {ConflictStatus.VERIFIED_REGRESSION: "verified regression", ConflictStatus.DETECTED: "certain conflict"}
WAITING = (TxState.DEFERRED, TxState.ESCALATED)
PROGRESS = {TxState.APPROVED: 2, TxState.PROPOSED: 1, TxState.VALIDATING: 1}


@dataclass
class SchedulerConfig:
    redo: float = 0.7  # share of a transaction's effort that is redone after a conflict
    avoided: float = 0.5  # ASSUMED share of conflicts that sharing contracts up front prevents
    overhead: float = 0.05  # effort spent on coordinating, relative to the work of both
    wait: float = 0.35  # price of an idle hour relative to an hour of work
    test_cost: float = 0.02  # validation cost per affected test, in units of effort
    min_validation: float = 0.05
    # Factor on the risk of a suspicion that passing tests exercised. 1: such a run changes nothing. That is the
    # default because on development data true conflicts were exercised by passing tests too.
    missed: float = 1.0

    def __post_init__(self) -> None:
        if not 0 <= self.avoided <= 1 or not 0 <= self.missed <= 1 or min(vars(self).values()) < 0:
            raise ValueError("scheduler parameters must not be negative, and avoided and missed lie in [0, 1]")


@dataclass
class Pair:
    first: str
    second: str
    risk: float
    mode: str
    cost: dict[str, float]
    why: str
    known: str = ""  # an established conflict, in words; empty for a prediction
    flips_at: float | None = None  # waiting pays below this value of ``avoided`` and not above it


@dataclass
class Risk:
    value: float
    writer: str
    why: str
    known: str = ""


class Scheduler:
    def __init__(self, detector, engine, config: SchedulerConfig | None = None, store=None):
        """``store`` holds the conflicts, waits and runs that are known already; without it all is prediction."""
        self.detector, self.engine, self.store = detector, engine, store
        self.config = config or SchedulerConfig()

    def plan(self, txs: list[Transaction], max_parallel: int = 4, policy: str = "adaptive") -> SchedulePlan:
        """Waves of transactions. ``wait_for`` lists real reasons to wait; a later wave without any only
        means that ``max_parallel`` was reached. Raises ValueError for a prerequisite cycle."""
        if policy not in POLICIES:
            raise ValueError(f"unknown policy {policy!r}; use one of {', '.join(POLICIES)}")
        if max_parallel < 1:
            raise ValueError("max_parallel must be at least 1")
        txs = list({t.id: t for t in txs}.values())
        by_id = {t.id: t for t in txs}
        notes = []
        for t in txs:
            for d in t.depends_on:
                if d not in by_id and t.state != TxState.COMMITTED:
                    notes.append(f"{t.id} also needs {d}, which is not part of this plan")
        before = _prerequisites(by_id)
        waiting = self._waits(by_id, before, notes)
        bases = {t.base_commit: self.engine.snapshot(t.base_commit) for t in txs}
        effort = {t.id: self._effort(t, bases[t.base_commit]) for t in txs}
        check = {t.id: self._validation(t, bases[t.base_commit]) for t in txs}
        if any(t.estimated_scope is None for t in txs) and txs:
            notes.append("efforts without estimated_scope are relative figures derived from the planned writes")

        risks = self._risks(txs, bases, notes, predict=policy != "sequential")
        order = _order(txs, before, risks, self._adopted(by_id))
        rank = {t: i for i, t in enumerate(order)}
        pairs: list[Pair] = []
        for (a, b), found in risks.items():
            if a in before[b] or b in before[a]:
                continue
            i, j = sorted((a, b), key=rank.__getitem__)
            k, risk = self.config, found.value
            rework = k.redo * effort[j] + check[j]
            overhead = k.overhead * (effort[i] + effort[j])
            cost = {"optimistic": risk * rework,
                    "coordinated": overhead + (1 - k.avoided) * risk * rework,
                    "sequenced": k.wait * (effort[i] + check[i])}
            mode = ("sequenced" if found.known else "optimistic" if policy == "optimistic"
                    else min(cost, key=cost.__getitem__))
            pairs.append(Pair(i, j, risk, mode, cost, found.why, found.known))
            if not found.known and cost["optimistic"] > cost["sequenced"]:
                flip = 1 - (cost["sequenced"] - overhead) / (risk * rework)
                pairs[-1].flips_at = flip if 0 < flip < 1 else None
        if policy == "adaptive" and pairs:
            notes += [f"{p.second} waits for {p.first} only if coordination prevents less than {p.flips_at:.0%} of conflicts "
                      f"(assumed: {self.config.avoided:.0%}, not measured)" for p in pairs if p.flips_at is not None]

        wait: dict[str, set[str]] = {t.id: {d for d in t.depends_on if d in by_id} | waiting[t.id] for t in txs}
        if policy == "sequential":
            for a, b in zip(order, order[1:], strict=False):
                wait[b].add(a)
        for p in pairs:
            if p.mode == "sequenced":
                wait[p.second].add(p.first)

        waves: dict[str, int] = {}
        used: dict[int, int] = {}
        for t in order:  # ``order`` respects every wait, so predecessors are placed already
            w = max((waves[d] + 1 for d in wait[t]), default=0)
            while used.get(w, 0) >= max_parallel:
                w += 1
            waves[t], used[w] = w, used.get(w, 0) + 1

        duration = {t: effort[t] + check[t] for t in by_id}
        for p in pairs:  # overlapping work carries its expected cost; charged to the one that adapts
            if p.mode != "sequenced" and waves[p.first] == waves[p.second]:
                duration[p.second] += p.cost[p.mode]
        settled = {pair: x.known for pair, x in risks.items() if x.known}
        trunk = self._broken_on_trunk(by_id)
        tasks = [self._task(t, waves[t], wait[t], by_id[t], pairs, policy, waiting[t], settled, trunk.get(t, ""))
                 for t in order]
        if tasks:
            notes.append("est_makespan is the output of a cost model, not a measurement"
                         + (f"; it assumes that coordination prevents {self.config.avoided:.0%} of conflicts"
                            if any(p.mode == "coordinated" for p in pairs) else ""))
        return SchedulePlan(
            tasks=sorted(tasks, key=lambda t: t.wave), waves=max(waves.values(), default=-1) + 1,
            max_parallel=max(used.values(), default=0), est_makespan=round(_simulate(order, wait, duration, max_parallel), 3),
            est_sequential=round(sum(effort[t] + check[t] for t in by_id), 3), notes=notes)

    @staticmethod
    def _task(t: str, wave: int, wait: set[str], tx: Transaction, pairs: list[Pair], policy: str, waiting: set[str],
              settled: dict[tuple[str, str], str], trunk: str) -> ScheduledTask:
        mine = [p for p in pairs if t in (p.first, p.second)]
        held = [p for p in mine if p.second == t and p.mode == "sequenced"]
        talk = [p for p in mine if p.mode == "coordinated"]
        needs = [d for d in tx.depends_on if d in wait]
        reasons = []
        if needs:
            reasons.append(f"needs {', '.join(needs)}")
        for d in sorted(waiting):
            known = settled.get((d, t)) or settled.get((t, d))
            reasons.append(f"already waits for {d}" + (f" ({known}) and has to be revised on top of it" if known else ""))
        for p in held:
            if p.known:
                reasons.append(f"waits for {p.first} and has to be revised on top of it: {p.known}")
                continue
            reasons.append(f"waits for {p.first}: risk {p.risk:.2f}, waiting costs {p.cost['sequenced']:.2f}, running "
                           f"together {min(p.cost['optimistic'], p.cost['coordinated']):.2f} ({p.why})")
        for p in talk:
            other = p.first if p.second == t else p.second
            reasons.append(f"share contracts with {other}: risk {p.risk:.2f} ({p.why})")
        if trunk:
            reasons.append(f"has to be revised: {trunk}")
        if policy == "sequential" and wait - waiting and not needs and not held:
            reasons.append("sequential policy")
        mode = "sequenced" if wait else "coordinated" if talk else "optimistic"
        return ScheduledTask(tx_id=t, wave=wave, mode=mode, wait_for=sorted(wait),
                             reason="; ".join(reasons) or "no known or predicted conflict worth acting on")

    # ------------------------------------------------------------------ what is known

    def _all(self, model) -> list:
        return self.store.all(model) if self.store is not None else []

    def _waits(self, by_id: dict[str, Transaction], before: dict[str, set[str]], notes: list[str]) -> dict[str, set[str]]:
        """Existing waits between transactions of the plan, added to ``before``."""
        out: dict[str, set[str]] = {t: set() for t in by_id}
        if self.store is None:
            return out
        for t, tx in by_id.items():
            v = self.store.get(Validation, t) if tx.state in WAITING else None
            for d in v.waiting_on if v else ():
                if d in tx.depends_on:
                    continue
                other = by_id.get(d) or self.store.get(Transaction, d)
                if other is None or other.state in TERMINAL:
                    continue
                if d not in by_id:
                    notes.append(f"{t} also waits for {d}, which is not part of this plan")
                elif t == d or t in before[d]:
                    notes.append(f"{t} waits for {d}, which itself has to come after {t}; the wait is not planned")
                else:
                    out[t].add(d)
                    gained = {d} | before[d]
                    for x in by_id:
                        if x == t or t in before[x]:
                            before[x] |= gained
        return out

    def _adopted(self, by_id: dict[str, Transaction]) -> dict[str, set[str]]:
        """The order of a plan adopted earlier: a preference, so that planning again does not turn it round."""
        return {o.id: set(o.after) & by_id.keys() for o in self._all(ScheduleOrder) if o.id in by_id}

    def _broken_on_trunk(self, by_id: dict[str, Transaction]) -> dict[str, str]:
        out: dict[str, str] = {}
        for c in self._all(Conflict):
            if c.status in KNOWN and len(mine := {c.tx_a, c.tx_b} & by_id.keys()) == 1 and "main" in (c.tx_a, c.tx_b):
                out.setdefault(mine.pop(), f"{KNOWN[c.status]} with the trunk ({c.explanation[:160]})")
        return out

    def _passed(self, a: str, b: str, snaps: dict[str, Snapshot], reports: list[VerificationReport]
                ) -> VerificationReport | None:
        """The last run of these exact contents together, if it passed. A run of other contents says nothing."""
        for r in reports:
            if a in r.subject_commits and b in r.subject_commits:
                try:
                    same = all(t in snaps and self.engine.snapshot(r.subject_commits[t]).file_hashes
                               == snaps[t].file_hashes for t in (a, b))
                except (GitError, ValueError, KeyError):
                    continue
                if same and r.verdict != "unverified":
                    return r if r.verdict == "verified_compatible" else None
        return None

    # ------------------------------------------------------------------ estimates

    def _risks(self, txs: list[Transaction], bases: dict[str, Snapshot], notes: list[str], predict: bool = True
               ) -> dict[tuple[str, str], Risk]:
        """What stands between each pair: an established conflict if there is one, otherwise the predicted risk.
        Uses worktree contents where they exist."""
        known: dict[frozenset[str], list[Conflict]] = {}
        for c in self._all(Conflict):
            if c.status in KNOWN:
                known.setdefault(frozenset((c.tx_a, c.tx_b)), []).append(c)
        reports = sorted(self._all(VerificationReport), key=lambda r: -r.created_at)
        snaps = dict(bases)
        for t in txs if predict else ():
            if t.actual_writes and t.worktree:
                snaps[t.id] = self.engine.snapshot_worktree(t.worktree, label=t.id)
            elif t.actual_writes and t.head_commit:
                snaps[t.id] = self.engine.snapshot(t.head_commit)
        out: dict[tuple[str, str], Risk] = {}
        for i, a in enumerate(txs):
            for b in txs[i + 1:]:
                found = self.detector.detect(a, b, snaps) if predict else []
                certain = known.get(frozenset((a.id, b.id)), []) + [c for c in found if c.status in KNOWN]
                if certain:
                    top = max(certain, key=lambda c: (c.status == ConflictStatus.VERIFIED_REGRESSION, c.risk))
                    out[a.id, b.id] = Risk(1.0, top.tx_a, top.explanation[:200],
                                           f"{KNOWN[top.status]}, {top.explanation[:200]}")
                    continue
                if found:
                    run = self._passed(a.id, b.id, snaps, reports)
                    seen = [c for c in found if run and self.config.missed < 1 and outcome(c, run.interactions) is Outcome.EXERCISED]
                    risk = 1 - math.prod(1 - min(c.risk, 0.99) * (self.config.missed if c in seen else 1) for c in found)
                    top = max(found, key=lambda c: c.risk)
                    why = top.explanation[:200]
                    if seen:
                        why = f"{len(seen)} of {len(found)} suspicions exercised by passing tests; {why}"
                        notes.append(f"{a.id} and {b.id}: risk lowered to {risk:.2f}, passing tests exercised {len(seen)} of "
                                     f"{len(found)} suspected interactions with exactly these versions")
                    out[a.id, b.id] = Risk(round(risk, 4), top.tx_a, why)
        return out

    def _written(self, tx: Transaction, base: Snapshot) -> list[str]:
        out = []
        for w in tx.intended_writes or tx.actual_writes:
            node = base.nodes.get(w.symbol_id)
            if node is not None and node.kind == NodeKind.FILE:
                out += [n.id for n in base.nodes.values() if n.path == node.id and n.id != node.id]
            else:
                out.append(w.symbol_id)
        return list(dict.fromkeys(out))

    def _effort(self, tx: Transaction, base: Snapshot) -> float:
        if tx.estimated_scope is not None:
            return max(0.0, tx.estimated_scope)
        size = sum(1 + 0.1 * (base.nodes[s].complexity if s in base.nodes else 1) for s in self._written(tx, base))
        return max(1.0, math.sqrt(size))  # the tenth symbol of a change adds less than the first

    def _validation(self, tx: Transaction, base: Snapshot) -> float:
        known = [s for s in self._written(tx, base) if s in base.nodes]
        tests = set(tx.validation_tests) | set(self.engine.tests_for(base, known) if known else [])
        return self.config.min_validation + self.config.test_cost * len(tests)


def _prerequisites(by_id: dict[str, Transaction]) -> dict[str, set[str]]:
    """Transitive prerequisites within the plan."""
    done: dict[str, set[str]] = {}

    def visit(t: str, trail: list[str]) -> set[str]:
        if t in trail:
            loop = [*trail[trail.index(t):], t]
            raise ValueError("prerequisite cycle: " + " -> ".join(loop))
        if t not in done:
            direct = [d for d in by_id[t].depends_on if d in by_id]
            done[t] = set(direct).union(*(visit(d, [*trail, t]) for d in direct))
        return done[t]

    for t in by_id:
        visit(t, [])
    return done


def _order(txs: list[Transaction], before: dict[str, set[str]], risks: dict[tuple[str, str], Risk],
           adopted: dict[str, set[str]]) -> list[str]:
    """One total order that all waiting follows, which is why sequencing can never create a cycle:
    prerequisites and existing waits, then who is about to land, an order adopted earlier, priority, those whose
    changes endanger others, age. The transaction manager decides who has to adapt by the same criteria."""
    endangers = {t.id: 0.0 for t in txs}
    for r in risks.values():
        if r.writer in endangers:
            endangers[r.writer] += r.value
    left = sorted(txs, key=lambda t: (-PROGRESS.get(t.state, 0), -t.priority, -endangers[t.id], t.created_at, t.id))
    out: list[str] = []
    while left:
        ready = [t for t in left if before[t.id] <= set(out)]
        top = [t for t in ready if PROGRESS.get(t.state, 0) == PROGRESS.get(ready[0].state, 0)]
        open_ = {t.id for t in left}
        pick = next((t for t in top if not adopted.get(t.id, set()) & open_), ready[0])
        out.append(pick.id)
        left.remove(pick)
    return out


def _simulate(order: list[str], wait: dict[str, set[str]], duration: dict[str, float], slots: int) -> float:
    """Finish time when a transaction starts as soon as a slot is free and nothing holds it."""
    free, end = [0.0] * slots, {}
    left = list(order)
    while left:
        def start(t: str) -> float:
            return max([min(free), *(end[d] for d in wait[t])])

        ready = [t for t in left if wait[t] <= end.keys()]
        t = min(ready, key=start)  # ties keep the planned order
        end[t] = start(t) + duration[t]
        free[free.index(min(free))] = end[t]
        left.remove(t)
    return max(end.values(), default=0.0)
