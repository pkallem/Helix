"""The witness check: from open changes to generated tests that fail on a combination."""

from __future__ import annotations

import hashlib
import json
import subprocess
import threading
import time
from collections.abc import Iterable, Sequence
from itertools import combinations
from pathlib import Path

from ..core.gitio import Git, GitError
from ..core.models import Transaction
from ..core.store import Store
from ..transactions.gitops import LockTimeout, file_lock
from ..verify.sandbox import IsolationUnavailable, Sandbox
from ..verify.trees import Trees
from . import material, rules
from .config import WitnessConfig
from .privacy import one_line
from .provider import AnthropicProvider, Prompt, Provider, ProviderError, Reply
from .report import Change, Dropped, PairRecord, Warned, Witness, WitnessCall, WitnessReport

TRUNK = "main"  # the id of what has landed, as elsewhere in the project
Pair = tuple[int, int]


class NotChecked(RuntimeError):
    """The check ends here, and nothing can be concluded. The text says why."""


class WitnessChecker:
    """``provider`` may be any object with ``complete``; without one, Claude is used as configured.

    No method raises because of the model, the money or the sandbox. The report then says ``not_checked`` and why."""

    def __init__(self, root: str | Path, store: Store, config: WitnessConfig | None = None, provider: Provider | None = None):
        self.root, self.store = Git(root).root, store
        self.config = config or WitnessConfig()
        self.provider = provider or AnthropicProvider(self.config.model, self.config.effort)
        self._sandbox: Sandbox | None = None
        self._lock = threading.Lock()

    # ------------------------------------------------------------------------------------ entry points

    def check(self, base: str, changes: Sequence[Change], budget_usd: float | None = None) -> WitnessReport:
        """Ask once about all pairs of ``changes`` that were not asked before, run the tests, and run the witnesses of
        the other pairs again. ``base`` is the commit that each change is put on when it is looked at alone.

        ``budget_usd`` can only lower the configured limit for one check."""
        report, start = WitnessReport(changes=[c.id for c in changes]), time.monotonic()
        try:
            self._ready()
            if len({c.id for c in changes}) != len(changes):
                raise NotChecked("two changes have the same id")
            if len(changes) < 2:
                raise NotChecked("there are fewer than two changes")
            with self._lock, file_lock(self.root / ".helix-state" / "locks" / "witness.lock", self.config.lock_timeout):
                trees = Trees(self.root)
                try:
                    self._check(report, trees, base, list(changes), min(self.config.check_usd, self.config.check_usd if budget_usd is None else budget_usd))
                finally:
                    trees.close()
            report.status = "done"
        except (NotChecked, LockTimeout, GitError, IsolationUnavailable, OSError, ValueError, subprocess.SubprocessError) as e:
            report.notes.append(one_line(str(e), 500) or type(e).__name__)
        report.seconds = round(time.monotonic() - start, 3)
        self.store.put(report)
        self.store.emit("witness.finished", report.id, status=report.status, changes=report.changes, witnesses=len(report.witnesses), usd=report.usd)
        return report

    def spent(self) -> float:
        """USD for this repository so far, open reservations at their worst case."""
        return sum(c.usd for c in self.store.all(WitnessCall))

    # ------------------------------------------------------------------------------------ steps

    def _ready(self) -> None:
        if not self.config.enabled:
            raise NotChecked("the witness check is off; it sends source code to a model provider and has to be enabled")
        self.config.rates  # noqa: B018 - raises if no prices are known
        if self._sandbox is None:  # before anything is sent: an answer that cannot be run is worth nothing
            self._sandbox = Sandbox.select(self.config.limits, require_isolation=True)

    def _check(self, report: WitnessReport, trees: Trees, base: str, changes: list[Change], budget: float) -> None:
        git = Git(self.root)
        base = git.resolve(base)  # refs live in the user's repository, not in the private one
        changes, alone, keys = self._place(report, trees, git, base, changes)
        if len(changes) < 2:
            raise NotChecked("fewer than two changes are left that can be put on the base")

        pairs = {(i, j): self._pair(trees, alone, i, j) for i, j in combinations(range(len(changes)), 2)}
        for (i, j), commit in pairs.items():
            if commit is None:
                report.notes.append(f"{changes[i].id} and {changes[j].id} are not a pair to test: Git cannot merge them")
        pairs = {p: c for p, c in pairs.items() if c is not None}
        ids = {(i, j): [self._key(x, y) for x in keys[i] for y in keys[j]] for i, j in pairs}
        old = {p: [self.store.get(PairRecord, k) for k in ks] for p, ks in ids.items()}
        known = [p for p, records in old.items() if all(records)]
        new = [p for p in pairs if p not in known]
        bench = rules.Bench(trees, self._sandbox, self.root, self.config.python)
        name = lambda p: (changes[p[0]].id, changes[p[1]].id)  # noqa: E731

        report.known_pairs = [name(p) for p in known]
        for p in known:
            for w in {w.test: w for r in old[p] for w in r.witnesses}.values():
                again, why = self._try(report, bench, changes, alone, pairs, p, w.test, w.reason)
                if not again:
                    report.dropped.append(Dropped(pair=name(p), reason=w.reason, why=f"it was a witness before, and now {why}", test=w.test))
        if not new:
            report.notes.append("every pair had been examined before; the model was not asked")
            return

        merged, outside = self._merge_all(trees, alone)
        stuff, notes = material.build(trees, self.store, self.config, base, merged, changes, alone, known, outside)
        report.omitted, report.warnings = stuff.omitted, stuff.warnings
        report.notes += [*notes, *(f"nothing of {i} was shown to the model: {why}" for i, why in stuff.unseen.items())]
        if stuff.refused:
            raise NotChecked(f"nothing was sent: {stuff.refused}")
        new = [p for p in new if not {changes[p[0]].id, changes[p[1]].id} & stuff.unseen.keys()]
        if not new:
            raise NotChecked("no pair is left of which the model could be shown both changes")

        tests = self._ask(report, stuff.prompt(self.config), budget)
        report.asked_pairs = [name(p) for p in new]
        found, faulty = self._evaluate(report, bench, changes, alone, pairs, tests)
        if faulty and self.config.repair:
            try:
                again = self._ask(report, stuff.prompt(self.config, material.back([(t, why) for t, _, why in faulty])), budget)
            except NotChecked as e:
                report.notes.append(f"{len(faulty)} faulty test(s) were not repaired: {e}")
            else:
                more, faulty_again = self._evaluate(report, bench, changes, alone, pairs, again)
                found += more
                faulty = [(t, p, "sent back once: " + why) for t, p, why in faulty] + faulty_again
        for t, p, why in faulty:
            report.dropped.append(Dropped(pair=name(p) if p else None, reason=one_line(t["reason"]), why=why, test=t["code"]))

        # Only now, so that an interrupted check is asked again. A pair with a file left out counts as asked: asking again
        # would leave out the same file.
        for p in new:
            for key in ids[p]:
                self.store.put(PairRecord(id=key, report=report.id, witnesses=[w for q, w in found if q == p]))

    def _place(self, report: WitnessReport, trees: Trees, git: Git, base: str, changes: list[Change]):
        """Put each change alone on the base. Returns the usable changes, their commits, and the keys of their content."""
        kept, alone, keys = [], [], []
        for c in changes:
            if bool(c.commit) == bool(c.worktree):
                raise ValueError(f"{c.id} needs either a commit or a worktree")
            head = trees.snapshot(c.worktree) if c.worktree else git.resolve(c.commit or "")
            start = trees.merge_base(base, head)
            if start is None:
                report.notes.append(f"{c.id} was left out: it has no common history with the base")
                continue
            tree, clash = trees.merge(base, head)
            if clash:
                report.notes.append(f"{c.id} was left out: Git cannot merge it with the base ({', '.join(clash[:5])})")
                continue
            if tree == trees.tree(base):
                report.notes.append(f"{c.id} was left out: it changes nothing")
                continue
            parts = [(git.resolve(p + "^"), git.resolve(p)) for p in c.parts] or [(start, head)]
            kept.append(c)
            alone.append(head if tree == trees.tree(head) and trees.merge_base(base, head) == base else trees.commit(tree, base, head))
            keys.append([_content(trees, *p) for p in parts])
        return kept, alone, keys

    def _key(self, a: str, b: str) -> str:
        """Names a question: the content of the two changes, in either order, and who was asked what.

        It does not contain the base. The same two changes are therefore not put to the model again when one of them has
        landed; what was found then is run again on the new state. Tasks are no part of it, because the commit of a landed
        change does not have them in the same form."""
        return hashlib.sha256(json.dumps([material.VERSION, self.config.model, self.config.effort, *sorted((a, b))]).encode()).hexdigest()

    @staticmethod
    def _pair(trees: Trees, alone: list[str], i: int, j: int) -> str | None:
        tree, clash = trees.merge(alone[i], alone[j])
        return None if clash else trees.commit(tree, alone[i], alone[j])

    @staticmethod
    def _merge_all(trees: Trees, alone: list[str]) -> tuple[str, set[int]]:
        merged, outside = alone[0], set()
        for i, side in enumerate(alone[1:], 1):
            tree, clash = trees.merge(merged, side)
            if clash:
                outside.add(i)
            else:
                merged = trees.commit(tree, merged, side)
        return merged, outside

    # ------------------------------------------------------------------------------------ tests

    def _evaluate(self, report, bench, changes, alone, pairs, tests: list[dict]):
        """(witnesses found, tests that can be sent back) as (pair, witness) and (test, pair, why)."""
        found, faulty = [], []
        for t in tests:
            i, j = sorted((t["first"] - 1, t["second"] - 1))
            if i == j or (i, j) not in pairs:
                report.dropped.append(Dropped(reason=one_line(t["reason"]), why="it names no pair of changes that can be tested", test=t["code"]))
                continue
            if t["first"] > t["second"]:  # the words about sides below follow the order of the changes
                t = {**t, "first": i + 1, "second": j + 1}
            w, why = self._try(report, bench, changes, alone, pairs, (i, j), t["code"], t["reason"])
            if w:
                found.append(((i, j), w))
            elif why == "it passes on the combination":  # an answer, not a fault
                report.dropped.append(Dropped(pair=(changes[i].id, changes[j].id), reason=one_line(t["reason"]), why=why, test=t["code"]))
            else:
                faulty.append((t, (i, j), why))
        return found, faulty

    def _try(self, report, bench: rules.Bench, changes, alone, pairs, p: Pair, code: str, reason: str) -> tuple[Witness | None, str]:
        names = rules.functions(code)
        if not names:
            return None, "it is not a Python file with functions test_1, test_2, ..."
        both = bench.run(pairs[p], code, names)
        if all(o.state == "passes" for o, _ in both.values()):
            return None, "it passes on the combination"
        sides = [bench.run(alone[i], code, names, pairs[p]) for i in p]
        why = {n: rules.verdict(both[n], [s[n] for s in sides]) for n in names}
        failing = [n for n in names if not why[n]]
        if not failing:
            return None, "; ".join(f"{n}: {x}" for n, x in why.items() if x != "it passes on the combination")
        n = failing[0]
        a, b = (changes[i] for i in p)
        w = Witness(pair=(a.id, b.id), titles=(one_line(a.title, 120), one_line(b.title, 120)), reason=one_line(reason), test=code, failing=failing,
                    outcomes={a.id: sides[0][n][0], b.id: sides[1][n][0], "combined": both[n][0]})  # fmt: skip
        report.witnesses.append(w)
        return w, ""

    # ------------------------------------------------------------------------------------ the model

    def _ask(self, report: WitnessReport, prompt: Prompt, budget: float) -> list[dict]:
        for attempt in range(2):
            call = self._reserve(prompt, budget - report.usd)
            report.calls.append(call)
            try:
                reply = self.provider.complete(prompt)
            except ProviderError as e:
                if not e.billed:
                    self._settle(call, 0.0)
                if e.retry and attempt == 0:
                    continue
                raise NotChecked(str(e)) from None
            except Exception as e:  # somebody else's class; the reservation stays, because nobody knows what was charged
                raise NotChecked(f"the provider failed ({type(e).__name__})") from None
            self._charge(call, reply)
            if reply.problem:
                raise NotChecked(reply.problem)
            tests = self._read(report, reply)
            if len(tests) > self.config.max_tests:
                report.notes.append(f"{len(tests) - self.config.max_tests} test(s) of the answer were not run, max_tests is {self.config.max_tests}")
            return tests[: self.config.max_tests]
        raise NotChecked("no answer from the provider")

    def _read(self, report: WitnessReport, reply: Reply) -> list[dict]:
        """The answer, checked: a provider need not enforce the schema."""
        try:
            data = json.loads(reply.text)
            tests, quotes = data["tests"], data.get("addressed_to_you", [])
            good = all(type(t["first"]) is int and type(t["second"]) is int and isinstance(t["reason"], str) and isinstance(t["code"], str) for t in tests)
            if not good or not isinstance(quotes, list):
                raise ValueError
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            raise NotChecked("the model's answer does not have the agreed form") from None
        report.warnings += [Warned(where="quoted by the model", text=one_line(str(q), 200)) for q in quotes[:20]]
        return tests

    def _reserve(self, prompt: Prompt, left: float) -> WitnessCall:
        """Set the worst case aside before anything is sent, so that no order of failures can pass a limit."""
        size = prompt.size + 2000  # for what a provider adds
        rate = self.config.rates.at(size)
        worst = (size * max(rate.input, rate.cache_write) + prompt.max_tokens * rate.output) / 1e6
        if worst > left:
            raise NotChecked(f"the request could cost {worst:.4f} USD, and {max(left, 0):.4f} USD are left for this check")
        with self.store.atomic():
            free = self.config.total_usd - self.spent()
            if worst > free:
                raise NotChecked(f"the request could cost {worst:.4f} USD, and {max(free, 0):.4f} of {self.config.total_usd:.2f} USD are left "
                                 "for this repository")  # fmt: skip
            call = WitnessCall(model=self.config.model, usd=worst)
            self.store.put(call)
        return call

    def _charge(self, call: WitnessCall, reply: Reply) -> None:
        u = reply.usage
        call.input, call.output, call.cache_write, call.cache_read = u.input, u.output, u.cache_write, u.cache_read
        if not (u.input or u.cache_write or u.cache_read):
            return  # the provider does not count; the worst case stays
        rate = self.config.rates.at(u.input + u.cache_write + u.cache_read)
        self._settle(call, (u.input * rate.input + u.output * rate.output + u.cache_write * rate.cache_write + u.cache_read * rate.cache_read) / 1e6)

    def _settle(self, call: WitnessCall, usd: float) -> None:
        call.usd, call.settled = usd, True
        self.store.put(call)


def _content(trees: Trees, base: str, head: str) -> str:
    """Identifies what a change does to the files: its patch without line numbers, so that it survives a moved base."""
    raw = trees.git("diff-tree", "-p", "-r", "--binary", "--full-index", "--no-color", "--no-ext-diff", "--no-textconv", "--no-renames",
                    trees.tree(base), trees.tree(head))  # fmt: skip
    keep = []
    for line in raw.split(b"\n"):
        if line.startswith(b"@@ "):
            line = b"@@"
        if not line.startswith(b"index "):
            keep.append(line)
    return hashlib.sha256(b"\n".join(keep)).hexdigest()


def review(checker: WitnessChecker, tx: Transaction, trunk: str, peers: Iterable[Transaction] = (), head: str | None = None) -> list[WitnessReport]:
    """What the transaction manager calls, at ``propose`` and again before landing.

    Two questions, each asked only if there is something to ask: does ``tx`` work with what has landed on ``trunk`` since it
    began, and do the open changes work with each other? Only peers with a frozen commit take part, because a worktree in use
    changes all the time and every change would be paid for. ``head`` is the frozen commit of ``tx``.

    Pairs that were examined before cost nothing: their witnesses are run again. So the call before landing is normally free.
    The result is advice. It must not approve anything, and ``not_checked`` must not stop anything."""
    if not checker.config.enabled:
        return []
    git, reports = Git(checker.root), []
    head = head or tx.head_commit
    if not head:
        return []

    def as_change(t: Transaction, commit: str) -> Change:
        return Change(t.id, commit=commit, title=t.title, task="\n".join(x for x in (t.objective, *t.expected_behavior) if x))

    mine = as_change(tx, head)
    try:
        trunk = git.resolve(trunk)
    except GitError as e:
        return [WitnessReport(changes=[tx.id], notes=[one_line(str(e))])]
    base = git.run("merge-base", trunk, head, check=False).strip()
    if base and base != trunk:
        log = [c for c in git.log(f"{base}..{trunk}", first_parent=True)][::-1]
        landed = Change(TRUNK, commit=trunk, title="What has landed since the other change began", task="\n".join(f"- {c.subject}" for c in log),
                        parts=tuple(c.sha for c in log))  # fmt: skip
        reports.append(checker.check(base, [landed, mine]))
    others = sorted((p for p in peers if p.id != tx.id and p.head_commit), key=lambda p: (p.created_at, p.id))
    if others:
        reports.append(checker.check(trunk, [*(as_change(p, p.head_commit or "") for p in others), mine]))
    return reports


__all__ = ["TRUNK", "WitnessChecker", "review"]
