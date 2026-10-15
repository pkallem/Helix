import random

import pytest

from helix.core.models import (
    Conflict,
    ConflictKind,
    ConflictStatus,
    ImpactItem,
    InteractionCoverage,
    Node,
    NodeKind,
    Snapshot,
    Transaction,
    TxState,
    VerificationReport,
    WriteEntry,
)
from helix.core.store import Store
from helix.scheduler.planner import Scheduler, SchedulerConfig
from helix.transactions.states import ScheduleOrder, Validation


class Engine:
    def snapshot(self, ref="HEAD"):
        return Snapshot(ref=ref, nodes={"m.py::f": Node(id="m.py::f", kind=NodeKind.FUNCTION, name="f", path="m.py")})

    def tests_for(self, snap, ids):
        return []


class Detector:
    def __init__(self, risks=None):
        self.risks = risks or {}  # (writer, reader) -> risk

    def detect(self, a, b, snaps):
        return [Conflict(tx_a=x, tx_b=y, kind=ConflictKind.INTERFACE, risk=r, explanation="why",
                         affected=[ImpactItem(symbol_id="m.py::g", distance=1, confidence=1, path=["m.py::g", "m.py::f"])])
                for (x, y), r in self.risks.items() if {x, y} == {a.id, b.id}]


def tx(i, **kw):
    return Transaction(id=i, agent_id=i, title=i, base_commit="c", estimated_scope=kw.pop("scope", 1.0),
                       created_at=kw.pop("at", ord(i[0])), **kw)


K = SchedulerConfig()


def plan(txs, risks=None, config=None, **kw):
    p = Scheduler(Detector(risks), Engine(), config).plan(txs, **kw)
    return p, {t.tx_id: t for t in p.tasks}


def test_independent_work_runs_together():
    p, _ = plan([tx("a"), tx("b"), tx("c")])
    assert p.waves == 1 and p.max_parallel == 3
    assert {t.mode for t in p.tasks} == {"optimistic"}
    assert p.est_makespan < p.est_sequential


def test_modes_by_risk():
    low, med, high = (plan([tx("a"), tx("b")], {("a", "b"): r})[1]["b"] for r in (0.1, 0.5, 0.98))
    assert (low.mode, med.mode, high.mode) == ("optimistic", "coordinated", "sequenced")
    assert med.wave == 0 and high.wave == 1 and high.wait_for == ["a"]


def test_high_risk_alone_does_not_justify_waiting():
    # redoing the small task is cheaper than waiting for the big one
    _, t = plan([tx("a", scope=10, priority=1), tx("b", scope=0.5)], {("a", "b"): 0.98})
    assert t["b"].wait_for == []
    _, t = plan([tx("a", scope=0.5, priority=1), tx("b", scope=10)], {("a", "b"): 0.98})
    assert t["b"].wait_for == ["a"]


def test_choice_is_the_documented_minimum():
    rnd = random.Random(3)
    for _ in range(200):
        di, dj, p = rnd.uniform(0.1, 9), rnd.uniform(0.1, 9), rnd.random()
        v, rework = 0.05, K.redo * dj + 0.05
        cost = {"optimistic": p * rework, "coordinated": K.overhead * (di + dj) + (1 - K.avoided) * p * rework,
                "sequenced": K.wait * (di + v)}
        p = round(p, 4)
        got = plan([tx("a", scope=di, priority=1), tx("b", scope=dj)], {("a", "b"): min(p, 0.99)})[1]["b"].mode
        best = sorted(cost, key=cost.get)
        assert got == best[0] or cost[best[1]] - cost[best[0]] < 1e-2


def test_the_writer_goes_first():
    p, t = plan([tx("a"), tx("b")], {("b", "a"): 0.98})
    assert [x.tx_id for x in p.tasks] == ["b", "a"] and t["a"].wait_for == ["b"]


def test_policies_and_limits():
    txs = [tx(c) for c in "abcde"]
    p, t = plan(txs, policy="sequential")
    assert p.waves == 5 and p.est_makespan == pytest.approx(p.est_sequential)
    p, t = plan(txs, {("a", "b"): 0.99}, policy="optimistic", max_parallel=2)
    assert p.waves == 3 and all(not x.wait_for for x in p.tasks) and p.max_parallel == 2
    for bad in ({"policy": "magic"}, {"max_parallel": 0}):
        with pytest.raises(ValueError):
            plan(txs, **bad)
    assert plan([])[0].waves == 0


def test_prerequisites():
    p, t = plan([tx("a", depends_on=["b"], priority=9), tx("b", depends_on=["zz"])], {("a", "b"): 0.99})
    assert t["a"].wait_for == ["b"] and "zz" in p.notes[0]
    with pytest.raises(ValueError, match="a -> b -> c -> a"):
        plan([tx("a", depends_on=["b"]), tx("b", depends_on=["c"]), tx("c", depends_on=["a"])])


def test_random_plans_are_consistent():
    rnd = random.Random(5)
    for _ in range(60):
        ids = "abcdefgh"[: rnd.randint(1, 8)]
        txs = [tx(c, scope=rnd.uniform(0.2, 5), priority=rnd.randint(0, 2),
                  depends_on=[d for d in ids[:i] if rnd.random() < 0.2]) for i, c in enumerate(ids)]
        risks = {(x, y): rnd.random() for x in ids for y in ids if x != y and rnd.random() < 0.3}
        k = rnd.randint(1, 4)
        p, t = plan(txs, risks, max_parallel=k)
        assert len(p.tasks) == len(ids)
        for x in p.tasks:
            assert all(t[d].wave < x.wave for d in x.wait_for)
        for w in range(p.waves):
            assert 1 <= sum(x.wave == w for x in p.tasks) <= k


def test_effort_from_planned_writes():
    s = Scheduler(Detector(), Engine())
    few, many = (Transaction(agent_id="a", title="t", base_commit="c",
                             intended_writes=[WriteEntry(symbol_id=f"m.py::n{i}") for i in range(n)]) for n in (1, 40))
    p = s.plan([few, many])
    assert any("relative" in n for n in p.notes)
    assert s._effort(few, s.engine.snapshot("c")) < s._effort(many, s.engine.snapshot("c"))


def switch_points(avoided):
    """Lowest risk at which two equal tasks are coordinated, and sequenced."""
    first = {}
    for i in range(1, 100):
        mode = plan([tx("a"), tx("b")], {("a", "b"): i / 100}, SchedulerConfig(avoided=avoided))[1]["b"].mode
        first.setdefault(mode, i / 100)
    return first.get("coordinated"), first.get("sequenced")


def test_sensitivity_to_the_assumed_effect_of_coordination():
    # These are the numbers the module docstring states.
    assert switch_points(0.5) == (0.27, 0.72)
    assert switch_points(0.0) == (None, 0.5)  # the costs tie at exactly 0.49
    assert switch_points(1.0)[1] is None


def test_plan_discloses_the_assumption():
    pair = [tx("a"), tx("b")]
    notes = " ".join(plan(pair, {("a", "b"): 0.9})[0].notes)
    assert "not a measurement" in notes and "b waits for a only if coordination prevents less than" in notes
    at = float(notes.split("less than ")[1].split("%")[0]) / 100
    modes = [plan(pair, {("a", "b"): 0.9}, SchedulerConfig(avoided=x))[1]["b"].mode for x in (at - 0.02, at + 0.02)]
    assert modes == ["sequenced", "coordinated"]
    assert not any("only if" in n for n in plan(pair, {("a", "b"): 0.3})[0].notes)
    with pytest.raises(ValueError):
        SchedulerConfig(avoided=1.5)


# ---------------------------------------------------------------- what is known already


class Versions(Engine):
    """Content is the commit name, so equal names are equal versions."""

    def snapshot(self, ref="HEAD"):
        s = super().snapshot(ref)
        s.file_hashes = {"m.py": ref}
        return s


def known(txs, docs, risks=None, config=None, **kw):
    store = Store()
    for d in [*txs, *docs]:
        store.put(d)
    p = Scheduler(Detector(risks), Versions(), config, store).plan(txs, **kw)
    return p, {t.tx_id: t for t in p.tasks}


def conflict(a, b, status, **kw):
    return Conflict(tx_a=a, tx_b=b, kind=ConflictKind.BEHAVIOR, status=status, explanation="t fails", **kw)


@pytest.mark.parametrize("status", [ConflictStatus.VERIFIED_REGRESSION, ConflictStatus.DETECTED])
@pytest.mark.parametrize("policy", ["adaptive", "optimistic", "sequential"])
def test_an_established_conflict_is_sequenced_whatever_it_costs(status, policy):
    # b is tiny, so for a prediction of any height redoing it would beat waiting for a
    txs = [tx("a", scope=10, priority=1), tx("b", scope=0.1)]
    p, t = known(txs, [conflict("a", "b", status, risk=0.34)], {("a", "b"): 0.34}, policy=policy)
    assert t["b"].wait_for == ["a"] and t["b"].wave == 1 and "revised" in t["b"].reason
    assert not any("only if" in n for n in p.notes)


def test_closed_and_suspected_conflicts_are_not_established():
    for status in (ConflictStatus.RESOLVED, ConflictStatus.SUSPECTED, ConflictStatus.VERIFIED_COMPATIBLE):
        _, t = known([tx("a"), tx("b")], [conflict("a", "b", status, risk=1.0)])
        assert t["b"].wait_for == []


def test_existing_wait_decides_the_order():
    # by priority and age a would go first
    txs = [tx("a", priority=5, state=TxState.DEFERRED), tx("b")]
    docs = [Validation(id="a", waiting_on=["b"]), conflict("a", "b", ConflictStatus.VERIFIED_REGRESSION)]
    for extra in (docs, docs[:1]):
        _, t = known(txs, extra, {("a", "b"): 0.34})
        assert t["a"].wait_for == ["b"] and t["b"].wait_for == [] and "already waits for b" in t["a"].reason


def test_waits_that_no_longer_hold():
    wait = Validation(id="a", waiting_on=["b", "z"])
    # no longer deferred: the record is history
    assert known([tx("a"), tx("b")], [wait])[1]["a"].wait_for == []
    p, t = known([tx("a", state=TxState.DEFERRED), tx("b", depends_on=["a"])], [wait, tx("z")])
    assert t["a"].wait_for == [] and t["b"].wait_for == ["a"]
    assert any("not planned" in n for n in p.notes) and any("z, which is not part" in n for n in p.notes)
    done = tx("z", state=TxState.COMMITTED)
    assert not any("not part" in n for n in known([tx("a", state=TxState.DEFERRED)], [wait, done])[0].notes)


def test_trunk_conflict_asks_for_a_revision():
    _, t = known([tx("a")], [conflict("main", "a", ConflictStatus.DETECTED)])
    assert t["a"].wait_for == [] and "has to be revised" in t["a"].reason


def test_passed_checks_count_only_for_the_tested_versions():
    def tested(verdict, at=1, covered=True, **subjects):
        pair = InteractionCoverage(writer_tx="a", reader_tx="b", changed_symbol="m.py::f", reader_symbol="m.py::g",
                                   covered=covered, tests=["t"] if covered else [])
        return VerificationReport(tx_ids=list(subjects), subject_commits=subjects, verdict=verdict, created_at=at,
                                  interactions=[pair])

    written = [WriteEntry(symbol_id="m.py::f")]
    txs = [tx("a", head_commit="a1", actual_writes=written), tx("b", head_commit="b1", actual_writes=written)]
    risk = {("a", "b"): 0.9}
    same, stale = tested("verified_compatible", a="a1", b="b1"), tested("verified_compatible", a="a1", b="b0")
    low = SchedulerConfig(missed=0.2)
    assert known(txs, [], risk, low)[1]["b"].mode == "sequenced"
    assert known(txs, [stale], risk, low)[1]["b"].mode == "sequenced"
    assert known(txs, [same], risk, low)[1]["b"].mode == "optimistic"
    # a run that never touched the suspicion, or could not tell, says nothing
    for covered in (False, None):
        assert known(txs, [tested("verified_compatible", covered=covered, a="a1", b="b1")], risk, low)[1]["b"].mode == "sequenced"
    # a later run of the same versions counts more, and a certain conflict stands in spite of passing checks
    assert known(txs, [same, tested("verified_regression", 2, a="a1", b="b1")], risk, low)[1]["b"].mode == "sequenced"
    assert known(txs, [same, conflict("a", "b", ConflictStatus.DETECTED)], risk, low)[1]["b"].wait_for == ["a"]
    # by default a passing run is no reason to expect less
    assert known(txs, [same], risk)[1]["b"].mode == "sequenced"


def test_approved_first_and_adopted_order_is_kept():
    c = conflict("a", "b", ConflictStatus.DETECTED)
    assert known([tx("a", priority=9), tx("b", state=TxState.APPROVED)], [c])[1]["a"].wait_for == ["b"]
    assert known([tx("a", priority=9), tx("b")], [c, ScheduleOrder(id="a", after=["b"])])[1]["a"].wait_for == ["b"]


def test_random_known_facts_never_make_a_cycle():
    rnd = random.Random(11)
    for _ in range(80):
        ids = "abcdef"[: rnd.randint(2, 6)]
        txs = [tx(c, scope=rnd.uniform(0.2, 5), priority=rnd.randint(0, 2), state=rnd.choice(
            [TxState.ACTIVE, TxState.DEFERRED, TxState.APPROVED])) for c in ids]
        pairs = [(x, y) for x in ids for y in ids if x != y]
        docs = [Validation(id=x, waiting_on=[y for y in ids if y != x and rnd.random() < 0.3]) for x in ids]
        docs += [ScheduleOrder(id=x, after=[y for y in ids if y != x and rnd.random() < 0.3]) for x in ids]
        docs += [conflict(x, y, ConflictStatus.DETECTED) for x, y in pairs if rnd.random() < 0.2]
        p, t = known(txs, docs, {q: rnd.random() for q in pairs if rnd.random() < 0.3})
        assert len(p.tasks) == len(ids) and all(t[d].wave < x.wave for x in p.tasks for d in x.wait_for)
        for d in docs:
            if isinstance(d, Conflict):
                assert t[d.tx_a].wave != t[d.tx_b].wave
