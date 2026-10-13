"""Decide by execution whether two changes work together.

Four trees are compared: the common base, base+A, base+B and base+A+B. Transactions may start from
different commits. If one base is an ancestor of the other, the newer one is the common base, so trunk
commits that only one side has seen are not blamed on that side; otherwise it is the merge base.

How one test is judged
----------------------
Each test has a status in each tree: passed, failed, or absent. "Newly fails" means it fails on a side and
did not fail on the base.

* It newly fails with A alone or B alone: an individual failure of that side. A side that adds a test which
  fails in its own tree is included, because the base has no such test to excuse it.
* It fails combined, no side newly fails it, and it passes on at least one side: a regression. This covers
  a test present everywhere, a test only one side has (the other side has no opinion; its tree is not
  asked), and a test that failed on the base, was fixed by one side, and fails again combined.
* It fails combined, passes on neither side, and failed on the base or on a side: an old failure. Reported
  in the notes, blamed on nobody.
* It fails combined and exists or fails nowhere else (for example a test parametrised over a registry that
  both sides extended): a regression.
* It passes or is skipped combined, or disappeared because a side deleted it: no finding.

An ``Assumption.check`` belongs to the transaction that made the assumption, exactly like a test that only
this side has. If B assumes something A changes, the check fails on base+A too; that is noted, but it is
an interaction and not a defect of A alone. ``extra_checks`` have no owner and run everywhere.

A module that fails to import fails all of its tests. New failures run a second time; if the second run
passes, the test is reported as flaky and decides nothing. ``individual_failure`` takes precedence over
``verified_regression``, since the latter states that each side alone passed; ``regressions`` still lists
the interactions that were found.

Which tests run is decided by ``VerifyConfig.policy``, and the report's "basis" note says what was done. A
passing run on an incomplete selection is ``unverified``: static links were measured to miss more than half
of the relevant tests, so their silence says little, while a failure they do find is as real as any other.

A test file that a side added or changed also runs when the ordinary run did not reach it, for example because
of ``testpaths``: see ``_reach``. What the repository excludes stays excluded and is named in the notes.

"verified_compatible" means the selected tests passed on the combined tree. It is not a proof.
"""

from __future__ import annotations

import ast
import hashlib
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from fnmatch import fnmatch
from pathlib import Path

from ..core.gitio import Git, GitError
from ..core.models import (
    EdgeKind,
    InteractionCoverage,
    RunResult,
    TestOutcome,
    Transaction,
    VerificationReport,
)
from .coverage import CoverageMap, Recorded
from .interactions import Locator, Watch, changed_lines
from .runner import CHECK_PREFIX, FAILED, Plan, Runner, Settings, Variant, is_python_test
from .sandbox import ALLOW_UNSANDBOXED, IsolationUnavailable, Limits, Sandbox
from .static import Issue, StaticChecker
from .trees import Trees

_CODE = re.compile(r"\.(py|pyi|js|jsx|mjs|cjs|ts|tsx|mts|cts)$")
PROSE = re.compile(r"(\.(md|rst|adoc)|(^|/)(LICENSE|CHANGELOG|AUTHORS|\.gitignore|CODEOWNERS)[^/]*)$", re.IGNORECASE)
_PY_TEST = re.compile(r"(^|/)(test_[^/]*|[^/]*_test)\.py$")
_JS_TEST = re.compile(r"(\.(test|spec)\.[mc]?[jt]sx?$)|((^|/)(__tests__|tests?)/.*\.[mc]?[jt]sx?$)")
# Named as a test, not only stored in a directory of tests, where helpers live too.
_JS_TEST_NAME = re.compile(r"((^|[._/-])(test|spec)\.[mc]?[jt]sx?$)|((^|/)__tests__/[^/]*\.[mc]?[jt]sx?$)")


@dataclass
class VerifyConfig:
    """Set by the person running Helix. Nothing in a repository can change these."""

    # Without a working sandbox nothing runs, unless the user agrees to run repository code unprotected.
    # None: only if HELIX_ALLOW_UNSANDBOXED=1 is in the user's environment. True: yes. False: never.
    allow_unsandboxed: bool | None = None
    limits: Limits = field(default_factory=Limits)
    max_parallel: int = max(1, min(4, (os.cpu_count() or 2) // 2))
    python: str | None = None  # interpreter for tests; default: the repository's venv, else ours
    # auto: the full suite if one run of it fits in full_suite_seconds, else selective
    # selective: always select    full: always run everything
    policy: str = "auto"
    full_suite_seconds: float = 60.0
    always_full: bool = False  # the same as policy="full"
    # Runs that record coverage also record who calls whom, and the genome engine adds these calls to its graph.
    record_calls: bool = False

    def __post_init__(self) -> None:
        if self.always_full:
            self.policy = "full"
        if self.policy not in ("auto", "selective", "full"):
            raise ValueError(f"unknown verification policy {self.policy!r}")
        if self.allow_unsandboxed is not None and type(self.allow_unsandboxed) is not bool:  # the text "false" would count as true
            raise ValueError(f"allow_unsandboxed must be True, False or None, not {self.allow_unsandboxed!r}")

    def consent(self) -> str:
        """Who agreed to run without a sandbox; empty if nobody did."""
        if self.allow_unsandboxed is None:
            return f"{ALLOW_UNSANDBOXED}=1 is set" if os.environ.get(ALLOW_UNSANDBOXED) == "1" else ""
        return "VerifyConfig.allow_unsandboxed is True" if self.allow_unsandboxed else ""


@dataclass
class _Side:
    id: str
    commit: str
    tx: Transaction | None = None


@dataclass
class _Selection:
    python: list[str] | None
    other: list[str] | None
    notes: list[str]
    collected: list[str] = field(default_factory=list)  # every test id of the combined tree, if it was listed
    complete: bool = True


@dataclass
class _Reached:
    """Changed test files that the ordinary run of one tree left out."""

    ran: dict[str, str] = field(default_factory=dict)  # file -> why the ordinary run left it out
    excluded: dict[str, str] = field(default_factory=dict)  # file -> how the repository excludes it
    dead: dict[str, str] = field(default_factory=dict)  # file -> why its tests could not run (completely)
    unclear: list[str] = field(default_factory=list)  # the configured command does not say whether it ran


class Verifier:
    def __init__(self, root, store, engine, config: VerifyConfig | None = None):
        self.root = Path(root).resolve()
        self.store, self.engine = store, engine
        self.config = config or VerifyConfig()
        self._lock = threading.Lock()
        self._trees: Trees | None = None
        self._sandbox: Sandbox | None = None
        self._genome = None
        self._maps: dict[tuple, CoverageMap] = {}
        self.calls_note = ""  # what became of the calls recorded last
        if self.config.record_calls and engine is not None:
            engine.use_runtime_links()

    @property
    def trees(self) -> Trees:
        with self._lock:
            if self._trees is None:
                self._trees = Trees(self.root)
            return self._trees

    @property
    def sandbox(self) -> Sandbox:
        with self._lock:
            if self._sandbox is None:
                try:
                    self._sandbox = Sandbox.select(self.config.limits, require_isolation=not self.config.consent())
                except IsolationUnavailable as e:
                    if self.config.consent():
                        raise
                    raise IsolationUnavailable(
                        f"{e} To run without a sandbox anyway, set {ALLOW_UNSANDBOXED}=1 in your own environment; "
                        "the repository's code can then read and change your files and use the network.") from None
            return self._sandbox

    def _private_genome(self):
        """The same analysis over our private repository, where the merged commits exist. It reads Git
        objects and shares the parse cache, so unchanged files are not parsed again."""
        trees = self.trees
        with self._lock:
            if self._genome is None:
                self._genome = type(self.engine)(trees.gitdir, self.engine.store, self.engine.registry)
                if self.config.record_calls:
                    self._genome.use_runtime_links()
            return self._genome

    def close(self) -> None:
        if self._trees:
            self._trees.close()
            self._trees = self._genome = None
            self._maps = {}

    # ------------------------------------------------------------------------ public API

    def verify_pair(self, a: Transaction, b: Transaction, extra_checks: list[str] | None = None,
                    heads: dict[str, str] | None = None,
                    interactions: list[InteractionCoverage] | None = None) -> VerificationReport:  # fmt: skip
        """``heads`` (tx id -> sha, for both) names the exact commits to test; worktrees are then not read.
        ``interactions`` are suspected pairs; the report has copies with ``covered`` and ``tests`` filled in."""

        def sides() -> tuple[str, _Side, _Side]:
            t = self.trees
            if heads is not None and not (heads.get(a.id) and heads.get(b.id)):
                raise ValueError("heads must name a commit for both transactions")
            pin = heads or {}
            one, two = (_Side(x.id, self._commit_of(x, pin.get(x.id)), x) for x in (a, b))
            x, y = t.resolve(a.base_commit), t.resolve(b.base_commit)
            base = t.merge_base(x, y)
            if not base:
                raise GitError("the transactions have no common ancestor")
            base = y if base == x else x if base == y else base
            return base, one, two

        return self._guarded([a.id, b.id], sides, extra_checks, interactions)

    def verify_against(self, tx: Transaction, target: str = "HEAD", head: str | None = None,
                       interactions: list[InteractionCoverage] | None = None) -> VerificationReport:  # fmt: skip
        """Does the transaction work on ``target``? The target's own commits play the part of side B, so a
        failure is either the transaction's own or an interaction with what landed since it branched.
        ``head`` names the exact commit to test; the worktree is then not read."""

        def sides() -> tuple[str, _Side, _Side]:
            t = self.trees
            # refs such as HEAD live in the user's repository, not in ours
            goal, mine = Git(self.root).resolve(target), self._commit_of(tx, head)
            base = t.merge_base(mine, goal) or t.resolve(tx.base_commit)
            return base, _Side(tx.id, mine, tx), _Side("main", goal)

        return self._guarded([tx.id], sides, None, interactions)

    def run_tests(self, cwd, tests: list[str] | None, label: str, extra_checks=None) -> RunResult:
        """Run tests against a copy of ``cwd`` (uncommitted files included). ``cwd`` itself is not written to.
        None runs everything."""
        trees = self.trees
        commit = trees.snapshot(cwd)
        settings, _ = self._settings(commit)
        checks, other_ids = _check_files(extra_checks or [])
        python, other = _split(None if tests is None else [*tests, *other_ids])
        plan = Plan(python, other, checks, build=tests is None)
        return self._execute(self._runner(settings), commit, label, plan).result

    def trace(self, cwd, tests: list[str]) -> list[tuple[str, str]]:
        """Calls between repository functions observed while running ``tests``: (caller id, callee id).

        Calls that pass through library code, such as a decorator, connect the nearest repository functions.
        Python only, in-process only: subprocesses started by a test are not seen."""
        trees = self.trees
        commit = trees.snapshot(cwd)
        settings, _ = self._settings(commit)
        plan = Plan(_split(tests)[0], [], trace=True)
        return self._execute(self._runner(settings), commit, "trace", plan).edges

    # -------------------------------------------------------------------------- plumbing

    def _guarded(self, tx_ids: list[str], sides, extra: list[str] | None, interactions) -> VerificationReport:
        start = time.monotonic()
        blank: dict = {"covered": None, "tests": [], "changed_lines": [], "lines_run": []}
        report = VerificationReport(tx_ids=tx_ids, verdict="unverified",
                                    interactions=[w.model_copy(update=blank) for w in interactions or []])  # fmt: skip
        try:
            base, a, b = sides()
            self._verify(report, base, a, b, extra or [])
        except (GitError, IsolationUnavailable, OSError, ValueError) as e:
            report.verdict = "unverified"
            report.notes.append(f"could not verify: {e}")
        report.seconds = round(time.monotonic() - start, 3)
        if self.store is not None:
            self.store.put(report)
            self.store.emit("verify.finished", report.id, verdict=report.verdict, tx_ids=tx_ids, seconds=report.seconds)
        return report

    def _commit_of(self, tx: Transaction, head: str | None = None) -> str:
        if head is not None:
            return self.trees.resolve(head)
        if tx.worktree and Path(tx.worktree).is_dir():
            return self.trees.snapshot(tx.worktree)
        if tx.head_commit:
            return self.trees.resolve(tx.head_commit)
        raise ValueError(f"{tx.id} has neither a worktree nor a head commit")

    def _settings(self, commit: str) -> tuple[Settings, list[str]]:
        sha = self.trees.files(commit).get(".helix.yml")
        if not sha:
            return Settings(), []
        try:
            return Settings.parse(self.trees.blobs([sha])[sha]), []
        except ValueError as e:
            return Settings(), [f"ignored verification settings: {e}"]

    def _runner(self, settings: Settings) -> Runner:
        return Runner(self.root, self.sandbox, settings, self.config.python)

    def _execute(self, runner: Runner, commit: str, label: str, plan: Plan) -> Variant:
        with self.trees.box(commit) as box:
            return runner.run(box, label, plan, self.trees.files(commit))

    def _run(self, runner: Runner, commit: str, label: str, plan: Plan, changed: set[str]) -> tuple[Variant, _Reached]:
        v = self._execute(runner, commit, label, plan)
        return v, self._reach(runner, commit, label, plan, v, changed)

    def _reach(self, runner: Runner, commit: str, label: str, plan: Plan, v: Variant, changed: set[str]) -> _Reached:
        """Run the test files among ``changed`` that ``v`` did not reach, and add their results to ``v``.

        They run in a process of their own: a broken conftest or a second module of the same name must not
        damage the ordinary run. For the same reason files that share a name are kept apart."""
        out = _Reached()
        if v.crashed:
            return out
        files = self.trees.files(commit)
        reached = _files([*v.collected, *v.status])
        here = sorted(p for p in changed if p in files and p not in reached)
        ini = {k: [str(x) for x in v.facts.get(k) or d] for k, d in _PYTEST_DEFAULTS.items()}
        python = [p for p in here if p.endswith(".py") and not p.endswith("conftest.py")]
        blobs = self.trees.blobs([files[p] for p in python]) if python else {}
        apparent = {p: _has_tests(blobs[files[p]], ini) for p in python}
        python = [p for p in python if _PY_TEST.search(p) or (apparent[p] and _matches(p, ini["python_files"]))]
        batches: list[dict[str, str]] = []
        for p in python:
            name = p.rsplit("/", 1)[-1]
            batch = next((b for b in batches if name not in b), None)
            if batch is None:
                batches.append(batch := {})
            batch[name] = p
        groups = [list(b.values()) for b in batches]
        while groups:
            group = groups.pop(0)
            x = self._execute(runner, commit, label, Plan(group, [], added=True, timeout=plan.timeout))
            if x.crashed and len(group) > 1:  # one file must not take the others with it
                groups += [[p] for p in group]
                continue
            keep = {t: s for t, s in x.status.items() if t.split("::")[0] in group}
            for p in group:
                own = [t for t in keep if t.startswith(p + "::")]
                if p in x.facts.get("excluded", ()):
                    out.excluded[p] = "ignored"
                    continue
                if x.crashed:
                    why = _last_line(x.result.log_tail)
                    out.dead[p] = f"the run did not finish: {why}"
                    if not own:
                        keep[p] = "timeout" if x.timed_out else "error"
                        x.result.outcomes.append(TestOutcome(node_id=p, outcome=keep[p], message=why))
                elif keep.get(p) in FAILED:
                    said = next((o.message for o in x.result.outcomes if o.node_id == p and o.message), "")
                    out.dead[p] = f"it does not load: {_last_line(said)}"
                elif not own and p not in keep:
                    if p in x.facts.get("deselected", ()):
                        out.excluded[p] = "deselected"
                        continue
                    if not apparent[p]:
                        continue  # a helper that is only named like a test
                    rules = ", ".join(f"{k}={' '.join(ini[k])}" for k in ("python_functions", "python_classes"))
                    out.dead[p] = f"pytest finds no test in it ({rules})"
                out.ran[p] = _why_missed(p, ini)
            _merge(v, x, keep)
        for p in here:
            if _JS_TEST_NAME.search(p):
                self._reach_other(runner, commit, label, plan, v, p, out)
        return out

    def _reach_other(self, runner: Runner, commit: str, label: str, plan: Plan, v: Variant, path: str, out: _Reached) -> None:
        """The same for one file of the configured command, whose rules we do not know."""

        def labels(status) -> set[str]:
            """The files that the results name, if they name files at all."""
            tests = [t for t in status if not is_python_test(t) and not t.startswith(("command:", "build:"))]
            return {x for x in _files(tests) if _CODE.search(x)}

        def named(status) -> bool:
            return any(path == x or path.endswith("/" + x) for x in labels(status))

        command = runner.settings.command
        if named(v.status):
            return
        if not command:
            out.dead[path] = "no verify.command is configured to run it"
            return
        if "{tests}" not in command or (plan.other is not None and path in plan.other):
            if labels(v.status):
                out.dead[path] = "the configured command does not report any test of it"
            elif "{tests}" not in command:
                out.unclear.append(path)
            return
        x = self._execute(runner, commit, label, Plan([], [path], timeout=plan.timeout))
        cases = {t: s for t, s in x.status.items() if not t.startswith("command:")}
        whole = next((s for t, s in x.status.items() if t.startswith("command:")), None)
        out.ran[path] = "the results of the full run do not name it"
        if any("{junit}" in a for a in command):
            keep = cases if not labels(cases) or named(cases) else {}
            if not keep:
                out.dead[path] = "the configured command runs no test of it (excluded, or outside its patterns)"
        else:  # one command, one result
            keep = {f"{path}::command": whole or "error"}
            for o in x.result.outcomes:
                o.node_id = f"{path}::command"
        if keep and whole in FAILED:
            out.dead[path] = f"the configured command fails on it: {_last_line(x.result.log_tail)}"
        _merge(v, x, keep)

    # -------------------------------------------------------------------------- the verdict

    def _verify(self, report: VerificationReport, base: str, a: _Side, b: _Side, extra: list[str]) -> None:
        """Nothing that feeds the verdict is traced; tracing happens in runs of its own."""
        trees, notes = self.trees, report.notes
        report.base_commit = base
        # For a dirty worktree without a pinned head this is a private snapshot commit, unknown to the user's repository.
        report.subject_commits = {s.id: s.commit for s in (a, b) if s.tx}
        report.target_commit = "" if b.tx else b.commit
        commits = {"base": base}
        for label, side in (("a", a), ("b", b)):
            if trees.merge_base(base, side.commit) == base:
                commits[label] = side.commit
                continue
            tree, conflicts = trees.merge(base, side.commit)
            if conflicts:
                report.verdict, report.textual_conflict_files = "textual_conflict", conflicts
                report.blamed_tx = side.id
                notes.append(f"{side.id} does not merge with the newer base {base[:10]}; it needs a rebase")
                return
            commits[label] = trees.commit(tree, base, side.commit)
        tree, conflicts = trees.merge(commits["b"], commits["a"])  # the trunk, if there is one, is "ours"
        if conflicts:
            report.verdict, report.textual_conflict_files = "textual_conflict", conflicts
            return
        commits["combined"] = trees.commit(tree, commits["b"], commits["a"])
        report.combined_tree = tree  # empty when the merge conflicts: then there is no tree to test or publish

        settings, problems = self._settings(base)
        notes += problems
        runner = self._runner(settings)
        notes.append(f"isolation: {self.sandbox.describe()}")
        if not self.sandbox.isolated:
            notes.append(f"nothing was isolated: the repository's code ran as an ordinary process that could read and change "
                         f"your files and use the network, because {self.config.consent()}")  # fmt: skip

        # Static findings, by the commit that shows them first.
        issues = StaticChecker(trees, list(settings.python_path)).check(commits)
        fresh = {k: v - issues["base"] for k, v in issues.items()}
        interaction = sorted(fresh["combined"] - fresh["a"] - fresh["b"], key=str)
        for label, side in (("a", a), ("b", b)):
            report.static_issues += [f"[{side.id} alone] {i}" for i in sorted(fresh[label], key=str)]

        owned: dict[str, str] = {}  # check file -> side label
        checks: dict[str, str] = {}
        python_ids: list[str] = []
        sources: list[tuple[str | None, list[str]]] = [(None, extra)]
        for label, side in (("b", b), ("a", a)):
            asserted = [x.check for x in side.tx.assumptions if x.check] if side.tx else []
            sources.append((label, asserted))
        changed = {k: set(trees.changed(base, commits[k])) for k in ("a", "b")}
        for issue in interaction:
            owner = next((k for k in "ab" if issue.path in changed[k] and issue.path not in changed["ab".replace(k, "")]), None)
            sources.append((owner, [issue.check] if issue.check else []))
        for owner, texts in sources:
            files, ids = _check_files(texts)
            checks |= files
            python_ids += ids
            if owner:
                owned |= dict.fromkeys(files, owner)

        full, why = self._policy(runner, base)
        sides = (("a", a), ("b", b))
        selection, engine_issues = self._select(full, why, runner, commits, sides, changed, python_ids)
        notes += selection.notes
        report.static_issues += [f"[combined only] {i}" for i in [*interaction, *engine_issues]]

        def plan(python=selection.python, other=selection.other, build=True, skip_owner=None) -> Plan:
            use = {f: s for f, s in checks.items() if not skip_owner or owned.get(f) != skip_owner}
            return Plan(python, other, use, build)

        with ThreadPoolExecutor(self.config.max_parallel) as pool:

            def start(label: str, commit: str, p: Plan, touched: set[str]):
                return pool.submit(self._run, runner, commit, label, p, touched)

            # Trees that are identical run once.
            first: dict[str, str] = {}
            jobs = {}
            same_as = {label: first.setdefault(trees.tree(c), label) for label, c in commits.items()}
            for label, commit in commits.items():
                same = same_as[label]
                if same == label:
                    jobs[label] = start(label, commit, plan(), changed["a"] | changed["b"])
            v: dict[str, Variant] = {}
            reached: dict[str, _Reached] = {}
            for label, same in same_as.items():
                got, reached[label] = jobs[same].result()
                if same != label:
                    said = f"same tree as {same}; not run twice\n{got.result.log_tail}"
                    copy = got.result.model_copy(update={"label": label, "log_tail": said})
                    got = Variant(copy, dict(got.status), got.crashed)
                v[label] = got
                report.runs.append(got.result)
                notes += got.notes
            self._learn(runner, commits["combined"], v["combined"], full=selection.python is None)
            unreached = _settle(v, reached, notes)

            individual, regressions, old = _judge(v, owned)
            suspects = {"combined": regressions + [t for t in _all(individual) if v["combined"].of(t) in FAILED],
                        "a": individual["a"], "b": individual["b"]}  # fmt: skip

            # Second wave: repeat what failed, and take each side out of the combination again.
            again, reverted = {}, {}
            for label, tests in suspects.items():
                if tests:
                    name = "replay:combined" if label == "combined" else f"{label}:rerun"
                    again[label] = start(name, commits[label], self._replay_plan(plan, tests, checks), _files(tests))
            if suspects["combined"]:
                for label, side in (("a", a), ("b", b)):
                    tree, conflicts = trees.without(commits["combined"], commits[label], base)
                    if conflicts:
                        notes.append(f"{side.id} could not be reverted on its own: {', '.join(conflicts)}")
                        continue
                    p = self._replay_plan(plan, suspects["combined"], checks, skip_owner=label)
                    reverted[label] = start(f"revert:{side.id}", trees.commit(tree), p, _files(suspects["combined"]))
            for label, job in again.items():
                second, _ = job.result()
                report.runs.append(second.result)
                flaky = [t for t in suspects[label] if second.of(t) == "passed"]
                for t in flaky:
                    v[label].status[t] = "flaky"
                    notes.append(f"flaky on {label}: {t} failed, then passed when repeated; not counted")
            if again:
                individual, regressions, old = _judge(v, owned)
            decisive = {}
            failing = [t for t in suspects["combined"] if v["combined"].of(t) in FAILED]
            for label, job in reverted.items():
                run, _ = job.result()
                report.runs.append(run.result)
                if failing:
                    decisive[label] = not any(run.of(t) in FAILED for t in failing)
                    gone = [t for t in failing if run.of(t) is None]
                    if gone:
                        side = a if label == "a" else b
                        notes.append(f"taking out {side.id} also takes out its own tests, so they say nothing there: {_some(gone)}")

        report.regressions = regressions
        ids = [t for t in v["combined"].status if t.split("::")[0] not in checks]
        report.selected_tests = len(ids)
        others = [t for t in ids if not is_python_test(t)]
        report.total_tests = max(len(selection.collected) + len(others), len(ids))
        if others and selection.other is not None:
            notes.append("the total does not include unselected tests of the configured command")
        self._explain(report, a, b, individual, decisive, old, v, owned)

        combined = v["combined"]
        passed = [t for t, s in combined.status.items() if s == "passed"]
        if individual["a"] or individual["b"]:
            report.verdict = "individual_failure"
        elif regressions:
            report.verdict = "verified_regression"
        elif combined.crashed:
            notes.append("the combined run did not finish")
        elif not passed:
            tail = combined.result.log_tail.strip()[-500:]
            notes.append("no test ran on the combined tree" + (f": {tail}" if tail else ""))
        elif interaction or engine_issues:
            notes.append("tests passed, but static analysis found problems they do not exercise; not calling it compatible")
        elif unreached:
            notes.append("the tests that ran passed, but test files of these changes could not run; not calling it compatible")
        elif not selection.complete:
            notes.append("the selected tests passed, but the selection may have missed tests that matter; not calling it compatible")
        else:
            report.verdict = "verified_compatible"
            notes.append("the selected checks passed on the combined tree; this is evidence, not proof")

        # After a merge with the trunk the combined tree is likely to be the next trunk: keep its coverage fresh.
        refresh = selection.python is not None and b.tx is None
        try:
            self._trace_combined(runner, base, commits["combined"], report.interactions, selection, combined, checks, refresh, notes)
        except Exception as e:  # the verdict stands whatever happens in here
            for w in report.interactions:
                w.covered, w.tests, w.changed_lines, w.lines_run = None, [], [], []
            notes.append(f"tracing failed ({type(e).__name__}: {e})")

    @staticmethod
    def _replay_plan(plan, tests: list[str], checks: dict[str, str], skip_owner: str | None = None) -> Plan:
        rest = [t for t in tests if t.split("::")[0] not in checks]
        python = [t for t in rest if t.split("::")[0].endswith(".py")]
        other: list[str] | None = None if any(t not in python and not t.startswith("build:") for t in rest) else []
        p = plan(python, other, any(t.startswith("build:") for t in rest), skip_owner)
        needed = {t.split("::")[0] for t in tests}
        p.checks = {f: s for f, s in p.checks.items() if f in needed}
        return p

    @staticmethod
    def _explain(report, a: _Side, b: _Side, individual, decisive, old, v, owned) -> None:
        notes = report.notes
        for label, side in (("a", a), ("b", b)):
            if individual[label]:
                notes.append(f"{side.id} fails without the other change: {_some(individual[label])}")
                healed = [t for t in individual[label] if v["combined"].of(t) == "passed"]
                if healed:
                    notes.append(f"{side.id} appears to depend on the other change; these pass combined: {_some(healed)}")
        if old:
            notes.append(f"already failing before either change, not counted: {_some(old)}")
        for f, owner in owned.items():
            rival, name = ("b", b.id) if owner == "a" else ("a", a.id)
            broken = [t for t, s in v[rival].status.items() if t.split("::")[0] == f and s in FAILED]
            if broken and any(v[owner].of(t) == "passed" for t in broken):
                notes.append(f"{name} alone already breaks what {(a if owner == 'a' else b).id} assumes: {_some(broken)}")
        blame = [s for k, s in (("a", a), ("b", b)) if individual[k]]
        if len(decisive) == 2:
            if decisive["a"] and decisive["b"]:
                notes.append("reverting either side removes the failure, so it comes from the interaction")
            elif decisive["a"] or decisive["b"]:
                side = a if decisive["a"] else b
                notes.append(f"only reverting {side.id} removes the failure")
                blame = blame or [side]
            else:
                notes.append("reverting either side alone does not remove every failure")
        if len(blame) == 1:
            report.blamed_tx = blame[0].id

    # -------------------------------------------------------------------------- selection

    def _coverage(self, runner: Runner) -> CoverageMap:
        store = self.store if self.store is not None else getattr(self.engine, "store", None)
        key = (runner.python, runner.settings.python_path)
        if key not in self._maps:
            self._maps[key] = CoverageMap(self.trees, store, list(runner.settings.python_path), runner.python)
        return self._maps[key]

    def _learn(self, runner: Runner, commit: str, v: Variant, full: bool) -> None:
        coverage = self._coverage(runner)
        if v.cover and v.cover.tests:
            coverage.record(commit, v.cover, v.status)
        if v.calls and v.calls.pairs and self.engine is not None:
            self._keep_calls(commit, v)
        if full and not v.crashed and not v.timed_out and v.status:
            coverage.note_suite(v.result.seconds)

    def _keep_calls(self, commit: str, v: Variant) -> None:
        """Hand what was observed to the genome engine. ``commit`` may exist only in our private repository, and the
        store is shared, so the user's engine finds the calls there. Failing here must not disturb a verification."""
        limits = "; a limit was reached" if v.calls.cut else ""
        try:
            got = self._private_genome().record_calls(v.calls.record(commit))
            self.calls_note = f"{got['calls']} calls recorded, {got['unknown']} without a symbol, {v.calls.refused} refused{limits}"
        except Exception as e:
            self.calls_note = f"calls were not recorded ({type(e).__name__}: {e})"

    def record_coverage(self, ref: str = "HEAD", timeout: float | None = None) -> dict:
        """Run the full suite of a commit once and remember what each test executes. For suites that are too
        slow to run on every verification, call this now and then, for example in CI. A run that is cut off
        still counts for the tests that finished."""
        commit = self.trees.resolve(Git(self.root).resolve(ref))
        runner = self._runner(self._settings(commit)[0])
        v = self._execute(runner, commit, "coverage", Plan(None, None, cover=True, calls=self.config.record_calls, timeout=timeout))
        self._learn(runner, commit, v, full=True)
        return {"commit": commit, "tests": len(v.cover.tests) if v.cover else 0, "seconds": v.result.seconds,
                "finished": not v.crashed and not v.timed_out,
                **({"calls": self.calls_note} if self.config.record_calls else {})}  # fmt: skip

    def _policy(self, runner: Runner, base: str) -> tuple[bool, str]:
        """(run everything?, why)."""
        limit = self.config.full_suite_seconds
        if self.config.policy != "auto":
            return self.config.policy == "full", f"policy is {self.config.policy!r}"
        coverage = self._coverage(runner)
        known, over = coverage.suite_seconds(), coverage.too_slow()
        if known is not None and (over is None or over < known):
            return known <= limit, f"it takes about {known:g} s and the limit is {limit:g} s"
        if over is not None and over >= limit:
            return False, f"it takes more than {over:g} s and the limit is {limit:g} s"
        # Not known yet, so try. This run is traced and therefore decides nothing except the policy; what it
        # saw is worth keeping even if it is cut off.
        budget = min(limit, self.config.limits.timeout)
        v = self._execute(runner, base, "coverage", Plan(None, None, build=True, cover=True, calls=self.config.record_calls, timeout=budget))
        self._learn(runner, base, v, full=v.result.seconds <= limit)
        if v.timed_out or v.result.seconds > limit:
            coverage.note_too_slow(budget)
            return False, f"it takes more than {budget:g} s and the limit is {limit:g} s"
        return True, f"measured at {v.result.seconds:g} s; the limit is {limit:g} s"

    def _trace_combined(self, runner: Runner, base: str, commit: str, wanted: list[InteractionCoverage], selection: _Selection,
                        v: Variant, checks: dict[str, str], refresh: bool, notes: list[str]) -> None:  # fmt: skip
        """Fill in ``wanted``: which passing tests ran the reader into the changed symbol. See ``interactions``.
        This is evidence for others to weigh; no rule here clears or raises anything.

        This is a run of its own, and the verdict is already settled when it is read, so a test that behaves
        differently under the tracer cannot change it. Such a test does not count as evidence either: a test
        has to pass both here and in the untraced run. ``refresh`` traces the selection just to update coverage.
        """
        coverage = self._coverage(runner)
        watches: list[tuple[InteractionCoverage, Watch]] = []
        if wanted:
            checker = StaticChecker(self.trees, list(runner.settings.python_path))
            locator = Locator(checker, commit)
            found = [(w, locator.locate(w.changed_symbol, w.reader_symbol)) for w in wanted]
            for _, x in found:
                if x and x.kind == "function":
                    x.lines = changed_lines(checker, base, commit, x.changed)
            watches = [(w, x) for w, x in found if x]
        if not watches and not refresh:
            return
        untraced = {t: s for t, s in v.status.items() if is_python_test(t)}
        listed = selection.collected or [t for t in untraced if t.split("::")[0] not in checks]
        functions = list(dict.fromkeys(t.split("[")[0] for t in listed))
        # A valid record already says which functions a test executes, so only candidates have to run again.
        affected, unknown = coverage.select(commit, functions)
        settled = set(functions) - set(affected) - set(unknown)
        candidates = set(affected) | set(unknown)
        for _, x in watches:
            both = [x.reader, x.changed] if x.kind == "function" else [x.reader]
            candidates |= set(coverage.executing(settled, both))
        tests = [t for t in functions if t in candidates]
        if tests or (watches and checks):
            use = checks if watches else {}
            run = self._execute(runner, commit, "trace", Plan(tests, [], use, cover=True, calls=self.config.record_calls, watch=[x for _, x in watches]))
        else:
            run = Variant(RunResult(label="trace", ok=False), cover=Recorded())
        self._learn(runner, commit, run, full=False)
        if not watches:
            return

        def passes(test: str) -> bool:
            """Passed when traced, and passed untraced (now, or when its still valid record was made)."""
            return run.status.get(test) == "passed" and (untraced.get(test) == "passed" or (
                test not in untraced and test.split("[")[0] in settled))  # fmt: skip

        expected = {t for t, s in untraced.items() if s == "passed" and (t.split("[")[0] in candidates or t.split("::")[0] in checks)}
        differs = sorted(t for t in expected if run.status.get(t) != "passed")
        opaque = run.cover.opaque if run.cover else set()
        blind = [t for t in opaque if "::" not in t or passes(t) or any(passes(x) for x in run.status if x.startswith(t + "["))]
        never_traced = [t for t in unknown if t not in {x.split("[")[0] for x in run.status}]
        reasons = []
        if run.crashed or run.timed_out or (tests and not run.cover) or (tests and run.cover and not run.cover.tests):
            reasons.append("the traced run did not finish or could not trace (it needs Python 3.12)")
        if differs:
            reasons.append(f"these behave differently when traced: {_some(differs)}")
        if blind:
            reasons.append(f"these start other processes: {_some(sorted(blind))}")
        if never_traced:
            reasons.append(f"{len(never_traced)} tests were not run")
        located = {r["located"]: r.get("sites") for r in run.pairs if "located" in r}
        events = [r for r in run.pairs if "pairs" in r]
        for n, (w, x) in enumerate(watches):
            w.tests = [str(r["pairs"]) for r in events if n in r["hit"] and passes(r["pairs"])]
            open_ = any(n in r["maybe"] for r in events if not r["pairs"] or passes(r["pairs"]))
            seen_all = x.kind == "function" or n not in located or located[n] == len(set(x.sites))
            w.changed_lines = sorted({i for r in run.pairs if r.get("executable") == n for i in r["lines"]})
            w.lines_run = sorted({i for r in events if passes(r["pairs"]) for p, ls in r.get("lines", ()) if p == n for i in ls})
            w.covered = True if w.tests else False if x.refutable and seen_all and not open_ and not reasons else None
        done = sum(w.covered is True for w in wanted)
        notes.append(f"interaction coverage: {done} of {len(wanted)} exercised by a passing test, "
                     f"{sum(w.covered is False for w in wanted)} not exercised, {sum(w.covered is None for w in wanted)} undecided; "
                     f"traced {len(tests)} test functions separately in {run.result.seconds:g} s")  # fmt: skip
        if reasons and any(w.covered is None for w in wanted):
            notes.append(f"interactions stay undecided because {'; '.join(reasons)}")

    def _genome_view(self, commits, sides, want_tests: bool) -> tuple[list[Issue], dict[str, set[str]], str]:
        """(dangling references, statically linked tests by side, why that did not work)."""
        if self.engine is None:
            return [], {}, "no genome engine"
        found: dict[str, set[str]] = {}
        try:
            genome = self._private_genome()
            snaps = {k: genome.snapshot(c) for k, c in commits.items()}
            issues = _dangling(snaps)
            for k, side in sides if want_tests else ():
                writes = {c.new_symbol_id or c.symbol_id for c in genome.diff(snaps["base"], snaps[k]).changes}
                if side.tx:
                    writes |= {w.symbol_id for w in side.tx.actual_writes or side.tx.intended_writes}
                found[k] = set()
                for snap in (snaps["base"], snaps["combined"]):
                    found[k] |= set(genome.tests_for(snap, sorted(w for w in writes if w in snap.nodes)))
            return issues, found, ""
        except Exception as e:  # selection is an optimisation; without it we run more, not less
            return [], {}, f"static selection failed ({type(e).__name__}: {e})"

    def _select(self, full: bool, why: str, runner: Runner, commits, sides, changed,
                given: list[str]) -> tuple[_Selection, list[Issue]]:  # fmt: skip
        """Everything, or: tests that recorded coverage says can be affected, plus tests the genome links to the
        changes, plus new, changed and declared tests.

        The selection is complete when every collected test function has recorded coverage. Otherwise it leans
        on static links, which miss many relevant tests, and must not support a "compatible" verdict."""
        files = self.trees.files(commits["combined"])
        paths = changed["a"] | changed["b"]
        notes, chosen = [], [*given]
        for t in (t for _, s in sides if s.tx for t in s.tx.validation_tests):
            path = t.split("::")[0].rstrip("/")
            if path in files or any(f.startswith(path + "/") for f in files):
                chosen.append(t)
            else:
                notes.append(f"declared validation test not found: {t}")
        issues, static, problem = self._genome_view(commits, sides, not full)
        if full:
            return _Selection(None, None, [*notes, f"basis: full suite ({why})"]), issues

        chosen += [p for p in sorted(paths) if p in files and (_PY_TEST.search(p) or _JS_TEST.search(p))]
        chosen += sorted(set().union(*static.values()))
        script = any(_CODE.search(p) and not p.endswith((".py", ".pyi")) for p in paths)
        unmapped = sorted(p for p in paths if not _CODE.search(p) and not PROSE.search(p) or p.endswith("conftest.py"))
        fallback = f"cannot tell which tests depend on {_some(unmapped)}" if unmapped else ""
        ids: list[str] = []
        known = 0
        if not fallback:
            found = self._execute(runner, commits["combined"], "collect", Plan(None, [], collect_only=True))
            ids = found.collected
            functions = list(dict.fromkeys(t.split("[")[0] for t in ids))
            affected, unknown = self._coverage(runner).select(commits["combined"], functions)
            # A test in a file that a side touched runs anyway, so a missing record does not matter there.
            touched = set(chosen)
            unknown = [t for t in unknown if t.split("::")[0] not in touched]
            chosen += affected
            known = len(functions) - len(unknown)
            if unknown or not functions:
                fallback = problem
                for k, side in sides:
                    if not problem and changed[k] and not static[k] and not all(PROSE.search(p) for p in changed[k]):
                        fallback = f"no test is linked to the changes of {side.id}"
        chosen = list(dict.fromkeys(chosen))
        if fallback or not chosen:
            notes.append(f"basis: full suite ({fallback or 'nothing was selected'}, although {why})")
            return _Selection(None, None, notes), issues
        python, other = _split(chosen)
        if script and not other:
            other = None  # JavaScript changed and no test was linked to it: run that command in full
        gaps = []
        if unknown:
            gaps.append(f"{len(unknown)} of {len(functions)} test functions have no recorded coverage")
        if script and other is not None and runner.settings.command:
            gaps.append("coverage is not recorded for the configured command")
        if not gaps:
            basis = f"coverage-based selection, all {len(functions)} test functions have recorded coverage"
        elif known:
            basis = "partly coverage-based, partly static selection, incomplete"
        else:
            basis = "static selection only, incomplete"
        notes.append(f"basis: {'; '.join([basis, *gaps])} (selective because {why})")
        return _Selection(python, other, notes, ids, not gaps), issues


# ------------------------------------------------------------------------------- helpers


def _some(items: list[str], limit: int = 5) -> str:
    more = f" and {len(items) - limit} more" if len(items) > limit else ""
    return ", ".join(items[:limit]) + more


def _files(tests) -> set[str]:
    return {t.split("::")[0] for t in tests}


def _last_line(text: str) -> str:
    lines = [x.strip() for x in text.splitlines() if x.strip()]
    errors = [x for x in lines if x.startswith("E ")]
    return (errors or lines or ["no output"])[-1].removeprefix("E ").strip()[:200]


_PYTEST_DEFAULTS: dict[str, list[str]] = {
    "python_files": ["test_*.py", "*_test.py"], "python_functions": ["test"], "python_classes": ["Test"], "testpaths": []}  # fmt: skip


def _matches(path: str, patterns: list[str]) -> bool:
    return any(fnmatch("/" + path, "*/" + p) if "/" in p else fnmatch(path.rsplit("/", 1)[-1], p) for p in patterns)


def _has_tests(source: bytes, ini: dict[str, list[str]]) -> bool:
    """Does the file define something that looks like a test, by pytest's names or by the repository's?"""
    try:
        body = ast.parse(source).body
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return True  # let pytest say what is wrong with it

    def like(name: str, key: str) -> bool:
        return any(name.startswith(p) or fnmatch(name, p) for p in [*_PYTEST_DEFAULTS[key], *ini[key]] if p)

    def function(node) -> bool:
        return isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and like(node.name, "python_functions")

    for node in body:
        if function(node):
            return True
        if isinstance(node, ast.ClassDef) and any(function(n) for n in node.body):
            if like(node.name, "python_classes") or any(ast.unparse(b).endswith("TestCase") for b in node.bases):
                return True
    return False


def _why_missed(path: str, ini: dict[str, list[str]]) -> str:
    inside = [p.removeprefix("./").strip("/") for p in ini["testpaths"]]
    if inside and not any(p == "." or path == p or path.startswith(p + "/") or fnmatch(path, p + "/*") for p in inside):
        return f"outside testpaths ({' '.join(ini['testpaths'])})"
    if not _matches(path, ini["python_files"]):
        return f"not matched by python_files ({' '.join(ini['python_files'])})"
    return "the ordinary run did not collect it"


def _merge(v: Variant, x: Variant, keep: dict[str, str]) -> None:
    """Add the results in ``keep`` of the extra run ``x`` to ``v``."""
    had = any(s != "skipped" and not t.startswith("build:") for t, s in v.status.items())
    v.status = v.status | keep
    v.collected = list(dict.fromkeys([*v.collected, *(t for t in x.collected if t in keep)]))
    v.notes += x.notes
    r = v.result
    r.outcomes = [*r.outcomes, *(o for o in x.result.outcomes if o.node_id in keep)]
    r.seconds = round(r.seconds + x.result.seconds, 3)
    r.ok = any(s != "skipped" for s in v.status.values()) and not v.crashed and not any(s in FAILED for s in v.status.values())
    if any(s != "skipped" for s in keep.values()):
        r.log_tail = f"{r.log_tail}\n{x.result.log_tail}"[-4000:] if had else x.result.log_tail


def _settle(v: dict[str, Variant], reached: dict[str, _Reached], notes: list[str]) -> bool:
    """Say what was added. True if the tests of some file could not run on the combined tree.

    A file that loads in no tree was never a working test here, so it is nobody's failure; but nothing can be
    concluded from it either. If it loads in some tree, the ordinary rules decide about the others."""
    ran: dict[str, str] = {}
    excluded: dict[str, str] = {}
    unclear: set[str] = set()
    for x in reached.values():
        ran |= x.ran
        excluded |= x.excluded
        unclear |= set(x.unclear)
    for path in {p for x in reached.values() for p in x.dead}:
        if not any(path in _files(x.status) for k, x in v.items() if path not in reached[k].dead):
            for tree in v.values():
                for t in (path, f"{path}::command"):
                    if tree.status.get(t) in FAILED:
                        del tree.status[t]
    if ran:
        by: dict[str, list[str]] = {}
        for p, why in sorted(ran.items()):
            by.setdefault(why, []).append(p)
        said = "; changed test files that were also run on their own: "
        said += "; ".join(f"{_some(ps)}: {why}" for why, ps in by.items())
        at = next(i for i, n in enumerate(notes) if n.startswith("basis:"))
        notes[at] += said
    if excluded:
        listed = _some([f"{p} ({how})" for p, how in sorted(excluded.items())])
        notes.append(f"the repository's own configuration excludes these changed test files, so they did not run: {listed}")
    if unclear:
        notes.append(f"the configured command does not say whether it ran these changed test files: {_some(sorted(unclear))}")
    dead = reached["combined"].dead
    if dead:
        listed = _some([f"{p}: {why}" for p, why in sorted(dead.items())])
        notes.append(f"these changed test files could not run properly on the combined tree: {listed}")
    return bool(dead)


def _all(individual: dict[str, list[str]]) -> list[str]:
    return list(dict.fromkeys([*individual["a"], *individual["b"]]))


def _split(tests: list[str] | None) -> tuple[list[str] | None, list[str] | None]:
    if tests is None:
        return None, None
    for t in tests:
        if t.startswith("/") or ".." in t.split("::")[0].split("/") or "\0" in t:
            raise ValueError(f"not a test inside the repository: {t!r}")
    python = [t for t in tests if is_python_test(t)]
    return python, [t for t in tests if not is_python_test(t)]


def _check_files(checks: list[str]) -> tuple[dict[str, str], list[str]]:
    """Separate pytest source from plain test ids. Each source gets its own file, named by content, so one
    broken check cannot hide the others."""
    files, ids = {}, []
    for c in checks:
        if "\n" in c.strip() or "def " in c:
            files[f"{CHECK_PREFIX}{hashlib.sha256(c.encode()).hexdigest()[:12]}.py"] = c
        elif c.strip():
            ids.append(c.strip())
    return files, ids


def _judge(v: dict[str, Variant], owned: dict[str, str]) -> tuple[dict[str, list[str]], list[str], list[str]]:
    """Apply the rules in the module docstring: (individual failures by side, regressions, old failures)."""
    tests = list(dict.fromkeys(t for x in v.values() for t in x.status))
    # An error on a whole module is already spread over the tests that other trees know in it.
    known = {t.split("::")[0] for t in tests if "::" in t}
    individual: dict[str, list[str]] = {"a": [], "b": []}
    regressions, old = [], []
    for t in tests:
        if t in known:
            continue
        owner = owned.get(t.split("::")[0])
        s = {k: None if owner and k in "ab" and k != owner else x.of(t) for k, x in v.items()}
        bad = {k for k, x in s.items() if x in FAILED}
        guilty = [k for k in "ab" if k in bad and "base" not in bad]
        for k in guilty:
            individual[k].append(t)
        if "combined" not in bad or guilty:
            continue
        if "passed" in (s["a"], s["b"]) or not bad - {"combined"}:
            regressions.append(t)
        else:
            old.append(t)
    return individual, regressions, old


def _dangling(snaps) -> list[Issue]:
    """Resolved references of either side to a symbol that the combination no longer has. Python is left to
    ``static``; this covers the other languages the genome engine understands."""
    combined, out = snaps["combined"], []
    kinds = {EdgeKind.CALLS, EdgeKind.IMPORTS, EdgeKind.REFERENCES, EdgeKind.INHERITS, EdgeKind.USES_TYPE}
    broken: dict[str, set[tuple[str, str, str]]] = {}
    for k in ("base", "a", "b"):
        snap = snaps[k]
        broken[k] = set()
        for e in snap.edges:
            if e.kind not in kinds or e.confidence < 0.9 or not e.provenance.verified or e.dst not in snap.nodes:
                continue
            src, now = snap.nodes.get(e.src), combined.nodes.get(e.src)
            if not src or not now or src.language == "python" or src.body_hash != now.body_hash:
                continue
            if e.dst not in combined.nodes and "::" in e.dst:
                broken[k].add((e.src, e.dst, e.kind.value))
    # A reference that the base already had was broken by one side alone.
    for src, dst, kind in sorted((broken["a"] | broken["b"]) - broken["base"]):
        out.append(Issue(src.split("::")[0], f"{src} still {kind} {dst}, which the other change removed"))
    return out
