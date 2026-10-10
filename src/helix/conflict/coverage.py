"""What a passing run says about a suspected conflict. Pure functions: no store, no Git, no clock.

``interactions`` names the pairs a run has to trace, ``outcome`` says what the trace showed (for display), and ``clears``
is the only place that decides whether a compatible run clears a suspicion.

Outcomes of a (changed symbol, reader symbol) pair:

- **exercised**: a passing test ran the reader into the changed symbol. Never call it compatible: a test can run an
  interaction without triggering the changed behaviour, and on development data passing tests often did.
- **open**: the run was traced and no passing test did.
- **undecided**: it could not be traced (another process or language, not a call, no code known to rely on it).

Rules, each for one pair, given a compatible run:

- ``always``: nothing further is asked.
- ``changed_lines``: every executable changed line of both sides ran in a passing test. Reports do not say this yet.
- ``pair``: the pair is exercised.
- ``lines_under_reader``: the changed symbol has executable changed lines, and passing tests ran all of them while the
  reader was on the call stack.
- ``exposure``: a test that passes on the reader's branch and on the merge saw another outcome of the changed symbol,
  called below the reader. Reports do not say this yet.
- ``never``: nothing is cleared.

Convention for a conflict with several pairs
--------------------------------------------
Pairs whose reader or changed symbol is in a test file are left out. The conflict is cleared only if at least one pair
remains and the rule holds for EVERY remaining pair. A pair that the run could not judge does not satisfy the rule, so
it keeps the conflict open. ``always`` and ``never`` do not look at pairs.

A lenient reading ("every pair that could be judged") was rejected: one untraceable use may be the one that breaks,
and it would clear more, the less a run can see. It would also differ from the study in ``research/protocol.md``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import Enum

from ..core.models import Conflict, ConflictStatus, InteractionCoverage, VerificationReport
from ..genome.linker import is_test_path

RULES = ("always", "changed_lines", "pair", "lines_under_reader", "exposure", "never")
_UNRECORDED = {
    "changed_lines": "the report does not record which changed lines of both sides ran in any test",
    "exposure": "the report does not record the outcomes of the changed symbol on the branch and on the merge",
}


class Outcome(str, Enum):
    EXERCISED = "exercised"
    OPEN = "open"
    UNDECIDED = "undecided"


@dataclass(frozen=True)
class Clearing:
    cleared: bool
    reason: str


def interactions(c: Conflict) -> list[InteractionCoverage]:
    """What a test has to execute to say anything about this conflict: (changed symbol, reader symbol) pairs.

    ``reader_symbol`` is code of ``c.tx_b`` and ``changed_symbol`` what ``c.tx_a`` changed, as they are called in the
    combined code. For two edits of one function both are that function. ``covered`` is left open: only a run can
    tell. An empty list means that no code relying on the change is known (a declared assumption without a use, or
    the import graph), so no test run can clear the conflict.
    """
    return [InteractionCoverage(conflict_id=c.id, writer_tx=c.tx_a, reader_tx=c.tx_b, changed_symbol=i.path[-1],
                                reader_symbol=i.path[0]) for i in c.affected if len(i.path) > 1]


def _key(p: InteractionCoverage) -> tuple[str, str, str, str]:
    return p.writer_tx, p.reader_tx, p.changed_symbol, p.reader_symbol


def _in_test(p: InteractionCoverage) -> bool:
    return any(is_test_path(x.split("::")[0]) for x in (p.reader_symbol, p.changed_symbol))


def _of(p: InteractionCoverage) -> Outcome:
    return Outcome.UNDECIDED if p.covered is None else Outcome.EXERCISED if p.covered else Outcome.OPEN


def _overall(pairs: Iterable[InteractionCoverage]) -> Outcome:
    pairs = list(pairs)
    seen = {_of(p) for p in [p for p in pairs if not _in_test(p)] or pairs}  # code decides where there is any
    if not seen or Outcome.UNDECIDED in seen and Outcome.OPEN not in seen:
        return Outcome.UNDECIDED
    return Outcome.OPEN if Outcome.OPEN in seen else Outcome.EXERCISED


def outcome(c: Conflict, coverage: Iterable[InteractionCoverage]) -> Outcome:
    """What a run that filled in ``coverage`` says about one conflict. Pairs it did not report on are undecided."""
    known = {_key(p): p for p in coverage}
    return _overall(known.get(_key(p), p) for p in interactions(c))


def clears(rule: str, conflict: Conflict, report: VerificationReport) -> bool:
    """Does this run clear the suspicion? An unknown rule, or missing evidence, does not. See ``clearing`` for why."""
    return clearing(rule, conflict, report).cleared


def clearing(rule: str, conflict: Conflict, report: VerificationReport) -> Clearing:
    """``clears`` with its reason, in words fit for an approval. ``report`` must be a run that merged both sides."""
    if rule not in RULES:
        return Clearing(False, f"unknown clearing rule {rule!r}")
    if conflict.status not in (ConflictStatus.SUSPECTED, ConflictStatus.UNVERIFIED):
        return Clearing(False, f"not a suspicion: its status is {conflict.status.value}")
    if report.verdict != "verified_compatible":
        return Clearing(False, f"the verdict of the run is {report.verdict}")
    if rule == "never":
        return Clearing(False, "the rule clears nothing")
    if rule == "always":
        return Clearing(True, "the selected checks passed; what they executed was not considered")
    if rule in _UNRECORDED:
        return Clearing(False, _UNRECORDED[rule])
    pairs = [p for p in interactions(conflict) if not _in_test(p)]
    if not pairs:
        return Clearing(False, "no code outside tests is known to rely on the change")
    known = {_key(p): p for p in report.interactions}
    judge = _JUDGES[rule]
    for p in pairs:
        if why := judge(known.get(_key(p), p)):
            return Clearing(False, f"{p.reader_symbol} -> {p.changed_symbol}: {why}")
    return Clearing(True, f"rule {rule!r} holds for {len(pairs)} of {len(pairs)} suspected interactions")


def _pair(p: InteractionCoverage) -> str:
    """Why the rule does not hold; empty if it does."""
    return {Outcome.EXERCISED: "", Outcome.OPEN: "no passing test ran it",
            Outcome.UNDECIDED: "it could not be traced"}[_of(p)]


def _lines_under_reader(p: InteractionCoverage) -> str:
    if not p.changed_lines:
        return "no executable changed line is recorded for the changed symbol"
    left = set(p.changed_lines) - set(p.lines_run)
    return f"{len(left)} of {len(set(p.changed_lines))} changed lines did not run under the reader" if left else ""


_JUDGES: dict[str, Callable[[InteractionCoverage], str]] = {"pair": _pair, "lines_under_reader": _lines_under_reader}
