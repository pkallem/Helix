"""``helix ci check``: compare branches without registering or storing anything."""

from __future__ import annotations

import re
from fnmatch import fnmatchcase
from typing import Any

from pydantic import BaseModel, Field

from ..conflict import coverage
from ..core.gitio import GitError
from ..core.models import Conflict, ConflictStatus, Transaction, TxState, VerificationReport
from ..sdk.errors import HelixError
from ..sdk.local import LocalClient, to_trace
from ..sdk.views import basis, interaction_evidence, said_little
from ..transactions.basis import Basis
from ..transactions.gitops import tests_required
from .output import clean, say

LEVELS = ("regression", "detected", "suspected", "never")
PR = "pr"  # the id of the change under test in reports
FAILED = ("verified_regression", "textual_conflict", "individual_failure")


class Comparison(BaseModel):
    ref: str
    sha: str
    role: str  # base | branch
    conflicts: list[Conflict] = Field(default_factory=list)
    report: VerificationReport | None = None
    evidence: dict[str, str] = Field(default_factory=dict)  # suspicion -> exercised, open or undecided in that run
    rests_on: Basis = Basis("untested")  # what the report says about the pull request's own change
    clearing: dict[str, str] = Field(default_factory=dict)  # suspicion -> why the rule did or did not clear it


class Result(BaseModel):
    head: str
    base: str
    merge_base: str
    comparisons: list[Comparison] = Field(default_factory=list)
    skipped: dict[str, str] = Field(default_factory=dict)  # branch -> why
    clearing_rule: str = ""  # when a passing run clears a suspicion, see conflict.coverage.clears
    tests_required: bool = False  # --verify was given, or require_tests is set in the base's .helix.yml

    @property
    def tested(self) -> bool:
        """In every comparison the selected checks passed, and one of them ran changed code."""
        return all(c.rests_on.evidence == "tested" for c in self.comparisons)

    @property
    def lacks_tests(self) -> bool:
        """Is this too little where tests are required? The rule is the manager's."""
        return any(c.rests_on.lacks_tests for c in self.comparisons)

    @property
    def code_changed(self) -> bool:
        return any(c.rests_on.has_code for c in self.comparisons)


def _resolve(git, ref: str) -> str:
    try:
        return git.resolve(ref)
    except GitError as e:
        raise HelixError(f"cannot resolve {ref!r}; in CI, check out with full history (fetch-depth: 0)") from e


def _merge_base(git, a: str, b: str) -> str:
    try:
        return git.merge_base(a, b)
    except GitError as e:
        raise HelixError(f"no common ancestor of {a[:12]} and {b[:12]}; is this a shallow clone?") from e


def _tx(id: str, title: str, base: str, head: str, order: float) -> Transaction:
    # PROPOSED: judge the code as it is, with no declared intentions
    return Transaction(id=id, agent_id="ci", title=title, base_commit=base, head_commit=head, branch=title,
                       state=TxState.PROPOSED, created_at=order)


def _branches(git, patterns: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    fmt = "--format=%(objectname) %(refname:short)"
    for line in git.run("for-each-ref", fmt, "refs/heads", "refs/remotes").splitlines():
        sha, _, name = line.partition(" ")
        if any(fnmatchcase(name, p) for p in patterns) and sha not in out.values():
            out[name] = sha  # a local branch and its remote copy count once
    return out


def check(rg: LocalClient, base: str, head: str, patterns: list[str], verify: bool = False) -> Result:
    git, det = rg.ws.git, rg.ws.detector
    base_sha, head_sha = _resolve(git, base), _resolve(git, head)
    fork = _merge_base(git, base_sha, head_sha)
    # The rule is read from the base: a pull request cannot switch it off for itself.
    rule = rg.ws.manager.config.clearing_rule  # the same as for transactions
    result = Result(clearing_rule=rule, head=head_sha, base=base_sha, merge_base=fork,
                    tests_required=verify or tests_required(git, base_sha))
    snap = rg.snapshot(head_sha)
    mine = _tx(PR, head, fork, head_sha, 0)

    def add(ref: str, sha: str, role: str, conflicts: list[Conflict], run, *args) -> None:
        trace = to_trace(conflicts) + rg.ws.manager.trace_targets(mine, snap) if verify else []
        report = run(*args, interactions=trace) if verify else None
        suspicions = [c for c in conflicts if c.status in (ConflictStatus.SUSPECTED, ConflictStatus.UNVERIFIED)]
        evidence = {c.id: coverage.outcome(c, report.interactions).value for c in suspicions} if report else {}
        why = {}
        for c in suspicions if report else []:
            decision = coverage.clearing(rule, c, report)
            why[c.id] = ("cleared: " if decision.cleared else "not cleared: ") + decision.reason
            if decision.cleared:
                c.status = ConflictStatus.VERIFIED_COMPATIBLE
            elif report.verdict == "unverified":
                c.status = ConflictStatus.UNVERIFIED
        result.comparisons.append(Comparison(ref=ref, sha=sha, role=role, conflicts=conflicts, report=report,
                                             evidence=evidence, clearing=why,
                                             rests_on=rg.ws.manager.rests_on(mine, report, snap)))

    add(base, base_sha, "base", det.detect_against_trunk(mine, rg.snapshot(fork), rg.snapshot(base_sha), snap),
        rg.ws.verifier.verify_against, mine, base_sha)

    for name, sha in sorted(_branches(git, patterns).items()):
        if sha == head_sha:
            continue
        if git.merge_base(sha, base_sha) == sha:
            result.skipped[name] = "already in the base"
            continue
        meet = _merge_base(git, sha, head_sha)
        if meet in (sha, head_sha):
            result.skipped[name] = "one contains the other"
            continue
        theirs = _tx(f"branch:{name}", name, _merge_base(git, sha, base_sha), sha, 1)
        snaps = {mine.id: snap, theirs.id: rg.snapshot(sha), mine.base_commit: rg.snapshot(mine.base_commit),
                 theirs.base_commit: rg.snapshot(theirs.base_commit)}
        add(name, sha, "branch", det.detect(mine, theirs, snaps),
            rg.ws.verifier.verify_pair, mine, theirs)
    return result


def exit_code(r: Result, fail_on: str) -> int:
    """0 clean, 1 a finding at or above ``fail_on``, 3 changed code that is not tested although tests were
    asked for or required."""
    if fail_on == "never":
        return 0
    bad = {ConflictStatus.VERIFIED_REGRESSION}
    if fail_on != "regression":
        bad.add(ConflictStatus.DETECTED)
    if fail_on == "suspected":
        bad |= {ConflictStatus.SUSPECTED, ConflictStatus.UNVERIFIED}
    reports = [c.report for c in r.comparisons if c.report]
    if any(x.status in bad for c in r.comparisons for x in c.conflicts) or any(
            x.verdict in FAILED for x in reports):
        return 1
    return 3 if r.tests_required and r.lacks_tests else 0


def _evidence(r: Result) -> str:
    if r.tested:
        return "Tested: the selected checks passed for every combination."
    if any(c.report and c.report.verdict in FAILED for c in r.comparisons):
        return "Tested: at least one combination failed."
    if not r.code_changed:
        return "No code changed, no test needed."
    weak = [c for c in r.comparisons if c.rests_on.evidence == "suite_only"]
    if weak and all(c.report and c.report.verdict == "verified_compatible" for c in r.comparisons):
        worst = max(weak, key=lambda c: len(c.rests_on.unexercised))
        return f"{'Not tested' if r.lacks_tests else 'Note'}: with {worst.ref}, {said_little(worst.rests_on.unexercised)}."
    if any(c.report for c in r.comparisons):
        return "Not tested: at least one combination reached no verdict."
    return "Not tested: static analysis only." + (
        " The base requires tests; run with --verify." if r.tests_required else "")


def _status(c: Comparison, x: Conflict) -> str:
    return x.status.value + (f" [{c.evidence[x.id]}]" if x.id in c.evidence else "")


def _rule(r: Result) -> str:
    """Empty when nothing ran, because the rule then decided nothing."""
    return f"Clearing rule for suspicions: {r.clearing_rule}." if any(c.report for c in r.comparisons) else ""


def show(r: Result) -> None:
    say(f"head {r.head[:12]}, base {r.base[:12]}, fork point {r.merge_base[:12]}", "dim")
    for c in r.comparisons:
        verdict = f", checks: {c.report.verdict}" if c.report else ""
        say(f"\n{c.role} {c.ref}: {len(c.conflicts)} findings{verdict}", "bold")
        if c.report:
            say(f"  {basis(c.report)}")
        for x in sorted(c.conflicts, key=lambda x: -x.risk):
            say(f"  {_status(c, x)} {x.kind.value} (risk {x.risk:.2f}): {x.explanation}",
                "red" if x.status in (ConflictStatus.DETECTED, ConflictStatus.VERIFIED_REGRESSION) else None)
            if x.suggested_action:
                say(f"    {x.suggested_action}", "dim")
            if x.id in c.clearing:
                say(f"    {c.clearing[x.id]}", "dim")
        for t in c.report.regressions if c.report else []:
            say(f"  fails only when combined: {t}", "red")
        for g in interaction_evidence(c.report) if c.report else []:
            say(f"  suspected interaction: {g}")
        for n in c.report.notes if c.report else []:
            if n != basis(c.report):
                say(f"  note: {n}", "dim")
    say(f"\n{_evidence(r)}", "green" if r.tested or not r.lacks_tests else "yellow")
    if _rule(r):
        say(_rule(r), "dim")
    for name, why in r.skipped.items():
        say(f"skipped {name}: {why}", "dim")


def _md(v: Any) -> str:
    """Branch names and code come from the pull request: no HTML, links, mentions or table breaks."""
    s = clean(v).replace("\n", " ").replace("\\", "\\\\").replace("&", "&amp;").replace("<", "&lt;")
    for ch in "|`*_[]":
        s = s.replace(ch, "\\" + ch)
    s = re.sub(r"(?i)(https?|ftp):(?=//)|(www)(?=\.)", lambda m: m[0] + "\u200b", s)  # GitHub links bare addresses
    return s.replace("@", "@\u200b")


def markdown(r: Result) -> str:
    lines = ["## Helix", "", f"Head {r.head[:12]} against base {r.base[:12]}.", ""]
    rows = [(c, x) for c in r.comparisons for x in sorted(c.conflicts, key=lambda x: -x.risk)]
    if rows:
        lines += ["| Compared with | Status | Kind | Risk | Finding |", "|---|---|---|---|---|"]
        lines += [f"| {_md(c.ref)} | {_md(_status(c, x))} | {x.kind.value} | {x.risk:.2f} | {_md(x.explanation)} |"
                  for c, x in rows]
    else:
        lines.append("No semantic conflicts found.")
    for c in r.comparisons:
        if c.report:
            lines += ["", f"Checks with {_md(c.ref)}: **{c.report.verdict}** "
                          f"({c.report.selected_tests} of {c.report.total_tests} tests selected); "
                          f"{_md(basis(c.report))}"]
            lines += [f"- fails only when combined: {_md(t)}" for t in c.report.regressions]
            lines += [f"- {_md(x.explanation)}: {_md(c.clearing[x.id])}" for x in c.conflicts if x.id in c.clearing]
            lines += [f"- suspected interaction: {_md(g)}" for g in interaction_evidence(c.report)]
    lines += ["", f"{_md(_evidence(r))} {_md(_rule(r))}".strip(), "", "Risk ranks findings; it is not a probability. Passing checks are evidence, not proof.", ""]
    return "\n".join(lines)
