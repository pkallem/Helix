"""What a result rests on: did a passing test run the changed code, and is there code in the change at all?"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from ..core.models import VerificationReport


@dataclass(frozen=True)
class Basis:
    """What a verification says about one change. ``TransactionManager.rests_on`` makes it."""

    evidence: str  # as Transaction.evidence: "tested" | "suite_only" | "untested"
    unexercised: list[str] = field(default_factory=list)  # changed code that certainly no passing test ran
    has_code: bool = True  # False only if nothing but documents changed

    @property
    def lacks_tests(self) -> bool:
        """Is this too little where tests are required? Documents need none. A change that no test can be seen to run,
        such as configuration, SQL or data, passes with the suite, but not without it. Code that is known not to be run by
        any passing test does not pass."""
        return self.has_code and (self.evidence == "untested" or (self.evidence == "suite_only" and bool(self.unexercised)))


def evidence(tx_id: str, report: VerificationReport | None) -> tuple[str, list[str]]:
    """(what an approval by this run rests on, changed code that certainly no passing test executed)."""
    if report is None or report.verdict != "verified_compatible":
        return "untested", []
    seen: dict[str, set] = {}
    for i in report.interactions:
        if i.writer_tx == i.reader_tx == tx_id:
            seen.setdefault(i.changed_symbol, set()).add(i.covered)
    return "tested" if any(True in s for s in seen.values()) else "suite_only", [k for k, s in seen.items() if s == {False}]


def changes_code(paths: Iterable[str]) -> bool:
    """Everything but documents can change behaviour. The distinction is the verifier's, which selects tests by it."""
    from ..verify.engine import PROSE

    return any(not PROSE.search(p) for p in paths)
