"""Do branches that are fine on their own still work together? The logic behind ``helix clash``.

Three checks for every pair, cheapest first:

1. ``merge``: can Git combine the two at all?
2. ``tests``: the repository's own tests, on each branch and on the two combined. Local and free.
3. ``ai``: optional. A model reads the changes and writes tests for pairs that look wrong; each test then runs on both
   branches and on the combination. Only a test that fails on the combination, and on neither branch, is reported.

Nothing is registered, merged or written to a branch. Uncommitted work in a branch's worktree is included.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from itertools import combinations

from pydantic import BaseModel, Field

from .core.gitio import Git, GitError
from .core.models import Transaction, TxState
from .witness import Change, WitnessReport

EXISTING_TEST = "an existing test"  # as witness.material words it
LIMIT = 12  # branches found without being named; 12 already make 66 pairs


class ClashError(RuntimeError):
    """The branches cannot be compared as asked. The text says why."""


class Side(BaseModel):
    name: str
    commit: str
    fork: str  # where it left the base
    title: str = ""
    log: str = ""
    files: int = 0
    worktree: str | None = None  # set if uncommitted work from there is included


class Clash(BaseModel):
    """Two branches that do not work together, and how that is known."""

    pair: tuple[str, str]
    found_by: str  # merge | tests | ai
    what: str
    why: str = ""  # the model's explanation: a claim, unlike everything else here
    error: str = ""
    files: list[str] = Field(default_factory=list)
    alone: dict[str, str] = Field(default_factory=dict)  # branch -> passes | cannot_run
    test: str = ""  # source of a generated test
    failing: list[str] = Field(default_factory=list)


class ClashReport(BaseModel):
    base: str
    sides: list[Side]
    clashes: list[Clash] = Field(default_factory=list)
    tests: dict[str, str] = Field(default_factory=dict)  # "a + b" -> how the repository's tests went
    unchecked: list[str] = Field(default_factory=list)  # what could not be answered, and why
    ai: WitnessReport | None = None

    @property
    def complete(self) -> bool:
        return not self.unchecked


def default_base(git: Git) -> str:
    head = git.run("symbolic-ref", "--short", "refs/remotes/origin/HEAD", check=False).strip()
    for name in ("main", "master", "trunk", "develop", head):
        if name and git.run("rev-parse", "--verify", "-q", name + "^{commit}", check=False).strip():
            return name
    raise ClashError("no main or master branch found; name the common base with --base")


def _worktrees(git: Git) -> dict[str, str]:
    """Branch -> the directory where it is checked out."""
    out, where = {}, ""
    for line in git.run("worktree", "list", "--porcelain").splitlines():
        key, _, value = line.partition(" ")
        if key == "worktree":
            where = value
        elif key == "branch":
            out[value.removeprefix("refs/heads/")] = where
    return out


def open_branches(git: Git, base: str) -> list[str]:
    """Local branches with work that the base does not have, the most recent first."""
    trees, tip = _worktrees(git), git.resolve(base)
    names = git.run("for-each-ref", "--sort=-committerdate", "--format=%(refname:short)", "refs/heads").splitlines()
    out = []
    for n in names:
        if n == base or n.startswith("rg/"):  # our own transactions have their own commands
            continue
        ahead = git.run("rev-list", "--count", f"{tip}..refs/heads/{n}").strip() != "0"
        if ahead or n in trees and Git(trees[n]).run("status", "--porcelain").strip():
            out.append(n)
    return out


def _side(git: Git, private, name: str, base: str, worktrees: dict[str, str]) -> Side:
    try:
        sha = git.resolve(name)
    except GitError:
        raise ClashError(f"there is no branch or commit named {name!r}") from None
    fork = git.run("merge-base", base, sha, check=False).strip()
    if not fork:
        raise ClashError(f"{name} has no common history with the base")
    where = worktrees.get(name)
    if where and not Git(where).run("status", "--porcelain").strip():
        where = None
    if where:
        sha = private.snapshot(where)
    if private.tree(sha) == private.tree(fork):
        raise ClashError(f"{name} changes nothing compared with the base")
    log = git.run("log", "--format=%s", "--reverse", f"{fork}..{name}").splitlines()
    return Side(name=name, commit=sha, fork=fork, title=log[-1] if log else "uncommitted work", log="\n".join(f"- {x}" for x in log),
                files=len(private.changed(fork, sha)), worktree=where)


def _tx(s: Side, order: int) -> Transaction:
    return Transaction(id=f"clash-{order}", agent_id="clash", title=s.title, base_commit=s.fork, head_commit=s.commit, branch=s.name,
                       state=TxState.PROPOSED, created_at=order)


def find(ws, names: list[str], base: str | None = None, tests: bool = True, ai: bool = False, first: bool = False,
         step: Callable[[str], None] = lambda text: None) -> ClashReport:
    """Compare every pair of ``names``; without names, all open local branches. With ``first``, only the pairs that the
    first name is part of. ``step`` is told what happens."""
    if first and len(names) < 2:
        raise ClashError("name the branch in question first, and then the ones to compare it with")
    git, private = ws.git, ws.verifier.trees
    base = base or default_base(git)
    try:
        tip = git.resolve(base)
    except GitError:
        raise ClashError(f"there is no branch or commit named {base!r}") from None
    if not names:
        names = open_branches(git, base)
        if len(names) > LIMIT:
            raise ClashError(f"{len(names)} branches are ahead of {base}; name the ones to compare")
    names = list(dict.fromkeys(names))
    if len(names) < 2:
        raise ClashError(f"nothing to compare: {len(names) or 'no'} branch{'es' if not names else ''} with work that {base} does not have")
    worktrees = _worktrees(git)
    sides = [_side(git, private, n, tip, worktrees) for n in names]
    report = ClashReport(base=base, sides=sides)

    step("Merging")
    pairs = []
    for i, j in combinations(range(len(sides)), 2):
        if first and i:
            break
        a, b = sides[i], sides[j]
        if private.merge_base(a.commit, b.commit) in (a.commit, b.commit):
            report.tests[f"{a.name} + {b.name}"] = "one contains the other"
            continue
        _, files = private.merge(a.commit, b.commit)
        if files:
            report.clashes.append(Clash(pair=(a.name, b.name), found_by="merge", what="Git cannot merge them", files=files))
        else:
            pairs.append((i, j))

    if tests:
        for i, j in pairs:
            step(f"Running your tests on {sides[i].name} + {sides[j].name}")
            _own_tests(ws, report, sides[i], sides[j], i, j)
    if ai and pairs:
        step("Asking the model, then running the tests it writes")
        _generated(ws, report, tip, sides, first)
    return report


def _own_tests(ws, report: ClashReport, a: Side, b: Side, i: int, j: int) -> None:
    x, y = _tx(a, i), _tx(b, j)
    r = ws.verifier.verify_pair(x, y, heads={x.id: a.commit, y.id: b.commit})
    name = f"{a.name} + {b.name}"
    together = next((run for run in r.runs if run.label == "combined"), None)
    if r.verdict == "verified_regression":
        errors = {o.node_id: o.message for o in together.outcomes} if together else {}
        first = next((e for t in r.regressions if (e := errors.get(t))), "")
        report.tests[name] = f"{len(r.regressions)} fail only together"
        report.clashes.append(Clash(pair=(a.name, b.name), found_by="tests", what="your tests pass on each branch and fail on both together",
                                    error=first, failing=r.regressions, alone={a.name: "passes", b.name: "passes"}))  # fmt: skip
    elif r.verdict == "verified_compatible":
        report.tests[name] = f"{sum(o.outcome == 'passed' for o in together.outcomes) if together else 0} pass"
    else:
        why = "a branch fails its own tests" if r.verdict == "individual_failure" else (r.notes[0] if r.notes else "no test ran")
        report.tests[name] = "no verdict"
        report.unchecked.append(f"your tests on {name}: {why}")


def _generated(ws, report: ClashReport, base: str, sides: list[Side], first: bool) -> None:
    changes = [Change(s.name, title=s.title, task=s.log, **({"worktree": s.worktree} if s.worktree else {"commit": s.commit})) for s in sides]
    r = report.ai = ws.witness.check(base, changes)
    if r.status != "done":
        report.unchecked.append("the AI check: " + ("; ".join(r.notes) or "no reason given"))
        return
    unseen = [o for o in r.omitted if o.why != EXISTING_TEST]  # those are left out on purpose, and were run above
    if unseen:
        report.unchecked.append(f"the AI check did not see {len(unseen)} file(s), for example {unseen[0].path}: {unseen[0].why}")
    numbered = {} if any("was left out" in n for n in r.notes) else {str(i): s.name for i, s in enumerate(sides, 1)}
    seen = {frozenset(c.pair) for c in report.clashes if c.found_by == "ai"}
    for w in r.witnesses:
        if frozenset(w.pair) in seen:
            continue  # one test is enough to show it
        if first and sides[0].name not in w.pair:
            continue
        seen.add(frozenset(w.pair))
        report.clashes.append(Clash(pair=w.pair, found_by="ai", what="a generated test fails only on the two together", why=_named(w.reason, numbered),
                                    error=w.outcomes["combined"].error, alone={n: w.outcomes[n].state for n in w.pair}, test=w.test,
                                    failing=w.failing))  # fmt: skip


def _named(text: str, names: dict[str, str]) -> str:
    """The model knows the branches as "change 1" and "change 2"."""
    return re.sub(r"\b(?:the )?change #?(\d+)\b", lambda m: names.get(m[1], m[0]), text, flags=re.IGNORECASE)
