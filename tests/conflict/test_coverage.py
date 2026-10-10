import random

import pytest

from helix.conflict.coverage import RULES, Outcome, clearing, clears, interactions, outcome
from helix.core.models import Conflict, ConflictKind, ConflictStatus, ImpactItem, VerificationReport
from helix.workspace import WorkspaceConfig

USE, OTHER, TEST = "app.py::use", "app.py::other", "tests/test_app.py::check"
BLIND = dict(covered=None)
IDLE = dict(covered=False, changed_lines=[4, 5])
CALLED = dict(covered=True, tests=["t"], changed_lines=[4, 5], lines_run=[4])
RAN = dict(covered=True, tests=["t"], changed_lines=[4, 5], lines_run=[4, 5])


def conflict(*readers, changed="lib.py::f", status="suspected"):
    return Conflict(id="c1", tx_a="w", tx_b="r", kind=ConflictKind.BEHAVIOR, status=ConflictStatus(status), affected=[
        ImpactItem(symbol_id=s, distance=1, confidence=1, path=[s, changed]) for s in readers])


def run(c, evidence, verdict="verified_compatible"):
    """The report of a run; ``evidence`` maps a reader to what the trace showed. Missing readers were not reported on."""
    return VerificationReport(tx_ids=["w", "r"], verdict=verdict, interactions=[
        p.model_copy(update=evidence[p.reader_symbol]) for p in interactions(c) if p.reader_symbol in evidence])


def cleared_by(c, evidence):
    return {r for r in RULES if clears(r, c, run(c, evidence))}


@pytest.mark.parametrize("evidence, rules", [
    (BLIND, {"always"}), (IDLE, {"always"}), (CALLED, {"always", "pair"}),
    (RAN, {"always", "pair", "lines_under_reader"}),
    # a value or a class has no line of its own that could run
    (dict(covered=True, tests=["t"]), {"always", "pair"}),
])
def test_one_pair(evidence, rules):
    c = conflict(USE)
    assert cleared_by(c, {USE: evidence}) == rules


def test_every_pair_has_to_satisfy_the_rule():
    c = conflict(USE, OTHER)
    assert cleared_by(c, {USE: RAN, OTHER: RAN}) == {"always", "pair", "lines_under_reader"}
    assert cleared_by(c, {USE: RAN, OTHER: CALLED}) == {"always", "pair"}
    # not judged is not satisfied: untraceable, or missing from the report
    for evidence in ({USE: RAN, OTHER: IDLE}, {USE: RAN, OTHER: BLIND}, {USE: RAN}, {}):
        assert cleared_by(c, evidence) == {"always"}
    assert "app.py::other -> lib.py::f: it could not be traced" in clearing("pair", c, run(c, {USE: RAN, OTHER: BLIND})).reason


def test_pairs_in_tests_neither_clear_nor_block():
    both = conflict(USE, TEST)
    assert "pair" in cleared_by(both, {USE: RAN, TEST: IDLE}) and "pair" not in cleared_by(both, {USE: IDLE, TEST: RAN})
    for c in (conflict(TEST), conflict(USE, changed="tests/test_app.py::helper"), conflict()):
        assert cleared_by(c, {TEST: RAN, USE: RAN}) == {"always"}
        assert "no code outside tests" in clearing("pair", c, run(c, {TEST: RAN, USE: RAN})).reason


def test_rules_without_evidence_say_so():
    c = conflict(USE)
    for rule, word in (("changed_lines", "both sides"), ("exposure", "outcomes"), ("never", "nothing"), ("best", "unknown")):
        got = clearing(rule, c, run(c, {USE: RAN}))
        assert not got.cleared and word in got.reason


@pytest.mark.parametrize("rule", RULES)
def test_only_suspicions_and_only_compatible_runs(rule):
    c = conflict(USE)
    for verdict in ("unverified", "verified_regression", "individual_failure", "textual_conflict"):
        assert not clears(rule, c, run(c, {USE: RAN}, verdict))
    for status in ("detected", "verified_regression", "resolved"):
        c = conflict(USE, status=status)
        assert not clears(rule, c, run(c, {USE: RAN}))


def test_more_evidence_never_opens_and_reasons_never_say_compatible():
    rnd, levels = random.Random(7), [BLIND, IDLE, CALLED, RAN]
    for _ in range(300):
        c = conflict(*rnd.sample([USE, OTHER, TEST], rnd.randint(0, 3)))
        low = {p.reader_symbol: rnd.randrange(4) for p in interactions(c)}
        high = {k: rnd.randint(v, 3) for k, v in low.items()}
        less, more = (cleared_by(c, {k: levels[v] for k, v in x.items()}) for x in (low, high))
        assert less <= more
        for rule in RULES:
            assert "compatible" not in clearing(rule, c, run(c, {k: levels[v] for k, v in low.items()})).reason


def test_outcome_for_display():
    c = conflict(USE, TEST)
    assert outcome(c, run(c, {TEST: RAN, USE: IDLE}).interactions) is Outcome.OPEN
    assert outcome(c, run(c, {TEST: IDLE, USE: RAN}).interactions) is Outcome.EXERCISED
    assert outcome(conflict(), []) is outcome(c, []) is Outcome.UNDECIDED


def test_ablation():
    assert WorkspaceConfig().manager.clearing_rule in RULES
    off = WorkspaceConfig.ablate("interaction_coverage").manager
    assert (off.clearing_rule, off.test_requests) == ("always", False)
