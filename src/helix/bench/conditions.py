"""The ways of coordinating two agents that are compared, as defined in research/protocol.md section 4.

All conditions share the agent, its prompt and limits, truly concurrent execution (except where a condition
orders the work) and the way finished work is integrated: whoever finishes first lands on the trunk; a
textual conflict, or a failed gate where the condition has one, goes back to its author together with the
current trunk, at most ``MAX_ROUNDS`` times. Our baselines are implementations of an idea, not of a product.
"""

from __future__ import annotations

import os
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from ..conflict.detector import TRUNK
from ..core.models import ReadEntry, Source, Transaction, TxState, WriteEntry
from ..sdk.errors import HelixError
from ..sdk.local import LocalClient
from ..sdk.testoutput import brief, failing
from ..workspace import ClientConfig, Workspace, WorkspaceConfig
from .agent import Agent, LimitReached, ProviderError, _tool
from .budget import BudgetExceeded, Ledger
from .cases import _ENV, Case, commit_all, git, materialize, merge
from .runner import suite

MAX_ROUNDS = 3
CONTEXT_TOKENS = 2500
NOTICE_CHARS = 1500  # the same ceiling for every kind of message, test output included
RAN = "Verified by running"  # how the product marks a conflict that a test run reproduced
VAGUE = "A concurrent change may affect your work."
MERGED = ("The current main branch, with the other developer's finished change, is now merged into your working tree. "
          "Correct what needs correcting, run the tests and finish.")


def head_of(repo: Path, ref: str = "main") -> str:
    return git(repo, "rev-parse", ref).stdout.decode().strip()


def snapshot(tree: Path) -> str:
    """The present content of a working tree as a commit object; neither its index nor its branch changes."""
    gitdir = git(tree, "rev-parse", "--absolute-git-dir").stdout.decode().strip()
    index = f"{gitdir}/bench-index-{threading.get_ident()}"
    env = {"PATH": os.environ["PATH"], "HOME": "/nonexistent", **_ENV, "GIT_INDEX_FILE": index}

    def run(*args: str) -> str:
        return subprocess.run(["git", *args], cwd=tree, env=env, capture_output=True, text=True, check=True).stdout.strip()

    try:
        run("read-tree", "HEAD")
        run("add", "-A")
        return run("commit-tree", run("write-tree"), "-p", "HEAD", "-m", "work in progress")
    finally:
        Path(index).unlink(missing_ok=True)


class Failed(RuntimeError):
    """This side did not get its change integrated."""


@dataclass
class Worker:
    side: str
    title: str
    task: str
    tree: Path
    agent: Agent
    state: str = "working"  # working | landed | failed
    reason: str = ""
    rounds: int = 0
    solo: str | None = None  # content when the agent first said it was done
    last: str | None = None  # content when this side failed
    first_done: dict = field(default_factory=dict)  # usage at that moment
    seconds: float = 0.0


class Condition:
    """C1, independent worktrees. The others override a hook or two."""

    name = "independent"
    gate = False  # run the combined tests before landing

    def __init__(self, case: Case, root: Path, ledger: Ledger | None, order: str = "ab", make_agent: Callable[..., Agent] = Agent):
        self.case, self.root, self.ledger, self.order = case, root, ledger, order
        self.repo = root / "repo"
        self.base = materialize(case, self.repo)
        git(self.repo, "checkout", "-q", "--detach")  # so that landing can move main
        self.changed = threading.Condition()
        self.landing = threading.Lock()
        self.reports: list[dict] = []  # everything the condition flagged
        self.requests: list[dict] = []  # tests that an agent was asked to write
        self.messages: list[dict] = []  # length of every text about a conflict that reached an agent
        self.invalidations: list[dict] = []  # work that was sent back or asked to act
        self.gate_seconds = 0.0
        self.t0 = time.monotonic()
        self.workers: dict[str, Worker] = {}
        self.prepare()
        for side in "ab":
            title, task = getattr(case, f"title_{side}"), getattr(case, f"task_{side}")
            tree = self.worktree(side)
            agent = make_agent(name=f"{case.id}:{self.name}:{side}", tree=tree, ledger=ledger,
                          task=f"# {title}\n\n{task}")
            self.workers[side] = Worker(side, title, task, tree, agent)
        for w in self.workers.values():
            self.equip(w)

    # ---------------------------------------------------------------- hooks

    def prepare(self) -> None:
        pass

    def worktree(self, side: str) -> Path:
        path = self.root / f"work-{side}"
        git(self.repo, "worktree", "add", "-q", "-b", f"work-{side}", str(path), "main")
        return path

    def equip(self, w: Worker) -> None:
        pass

    def start(self, w: Worker) -> None:
        pass

    def close(self) -> None:
        pass

    def verification_seconds(self) -> float:
        return self.gate_seconds

    def verification_basis(self) -> list[str]:
        """How each verification chose its tests."""
        return []

    def pair_coverage(self) -> list[list[bool | None]]:
        """For each verification that was given suspected pairs, in order: was the pair exercised?"""
        return []

    # ---------------------------------------------------------------- running

    def peer(self, w: Worker) -> Worker:
        return self.workers["b" if w.side == "a" else "a"]

    def report(self, w: Worker, how: str, **detail) -> None:
        with self.changed:
            self.reports.append({"at": round(time.monotonic() - self.t0, 2), "side": w.side, "how": how, **detail,
                                 "peer": self.peer(w).state})

    def sent(self, w: Worker, text: str) -> str:
        with self.changed:
            self.messages.append({"side": w.side, "chars": len(text)})
        return text

    def invalidate(self, w: Worker, how: str, peer_commit: str | None = None) -> None:
        """Remember the work as it stands and what it collided with, so that the need can be judged afterwards."""
        try:
            other = peer_commit or (head_of(self.repo) if self.peer(w).state == "landed" else snapshot(self.peer(w).tree))
        except (OSError, RuntimeError, subprocess.CalledProcessError):  # it landed this very moment and its tree is gone
            other = head_of(self.repo)
        with self.changed:
            self.invalidations.append({"side": w.side, "how": how, "mine": snapshot(w.tree), "other": other,
                                       "finished": w.solo is not None})

    def wait_for(self, w: Worker) -> None:
        """Block until this worker is no longer at work."""
        with self.changed:
            self.changed.wait_for(lambda: w.state != "working")

    def work(self, w: Worker) -> None:
        w.agent.work()
        if w.solo is None:
            w.solo = snapshot(w.tree)
            w.first_done = {"tokens": w.agent.usage.tokens, "usd": w.agent.usage.usd,
                            "seconds": time.monotonic() - self.t0}

    def again(self, w: Worker, text: str) -> None:
        """One round of rework."""
        w.rounds += 1
        if w.rounds > MAX_ROUNDS:
            raise Failed(f"still not integrated after {MAX_ROUNDS} rounds of rework")
        w.agent.say(text)
        self.work(w)

    def pull(self, w: Worker) -> list[str]:
        """Merge the trunk into the working tree; conflicts stay there with markers."""
        commit_all(w.tree, w.title)
        p = git(w.tree, "merge", "-q", "--no-edit", "main", check=False)
        bad = git(w.tree, "diff", "--name-only", "--diff-filter=U").stdout.decode().split()
        if p.returncode and not bad:
            raise Failed(f"git merge: {p.stderr.decode(errors='replace')[-300:]}")
        return bad

    def land(self, w: Worker) -> None:
        while True:
            left = [f for f in git(w.tree, "diff", "--name-only", "--diff-filter=U").stdout.decode().split()
                    if (w.tree / f).exists() and "<<<<<<< " in (w.tree / f).read_text(errors="replace")]
            if left:
                self.again(w, f"There are still conflict markers in {', '.join(left)}. Resolve them.")
                continue
            head = commit_all(w.tree, w.title)
            with self.landing:
                trunk = head_of(self.repo)
                text = self.request(w, trunk)
                if text is None:
                    merged, conflicted = merge(self.repo, trunk, head, w.title)
                    output = self.test(merged, w, trunk) if merged and self.gate else None
                    if merged and output is None:
                        git(self.repo, "update-ref", "refs/heads/main", merged, trunk)
                        return
            if text is not None:
                self.pull(w)
                self.asked(w, text)
            elif merged:
                self.pull(w)
                self.again(w, f"Your change was not accepted: the tests fail with it on the current main branch.\n\n"
                              f"{self.sent(w, brief(output, NOTICE_CHARS))}\n\n{MERGED}")
            else:
                bad = self.pull(w)
                self.again(w, f"Your change does not merge with the main branch. Git left conflict markers in "
                              f"{', '.join(bad or conflicted)}. {MERGED}")

    def request(self, w: Worker, trunk: str) -> str | None:
        """Something to ask of the agent before its change is considered."""
        return None

    def asked(self, w: Worker, text: str) -> None:
        """A round spent on a requested test; the content before and after shows later what came of it."""
        entry = {"side": w.side, "before": snapshot(w.tree), "tokens": w.agent.usage.tokens, "usd": w.agent.usage.usd}
        with self.changed:
            self.requests.append(entry)
        self.again(w, self.sent(w, text))
        entry |= {"after": snapshot(w.tree), "tokens": w.agent.usage.tokens - entry["tokens"], "usd": w.agent.usage.usd - entry["usd"]}

    def test(self, merged: str, w: Worker, trunk: str) -> str | None:
        r = suite(self.repo, self.base, merged)
        self.gate_seconds += r.seconds
        if r.ok:
            return None
        if trunk != self.base:  # otherwise it fails by itself, which is no conflict
            self.report(w, "failed_combined_run", tests=r.failed[:10])
        self.invalidate(w, "failed_combined_run", trunk)
        return r.tail

    def side(self, w: Worker) -> None:
        t0 = time.monotonic()
        try:
            self.start(w)
            self.work(w)
            self.land(w)
            state, reason = "landed", ""
        except (LimitReached, Failed) as e:
            state, reason = "failed", f"{type(e).__name__}: {e}"
        except (ProviderError, BudgetExceeded) as e:
            state, reason = "failed", f"{type(e).__name__}: {e}"
            self.broken = reason
        except Exception as e:  # noqa: BLE001 - recorded as a harness error, never as an outcome
            state, reason = "failed", f"HarnessError: {type(e).__name__}: {e}"
            self.broken = reason
        w.seconds = time.monotonic() - t0
        if state == "failed":
            try:
                w.last = snapshot(w.tree)  # kept, although it is not part of the result
            except (OSError, RuntimeError, subprocess.CalledProcessError):
                pass
        self.leave(w, state)
        with self.changed:
            w.state, w.reason = state, reason
            self.changed.notify_all()

    def leave(self, w: Worker, state: str) -> None:
        pass

    broken = ""  # set when a run says nothing about the condition

    def run(self) -> float:
        """Both sides at once. Returns the wall-clock seconds."""
        self.t0 = time.monotonic()
        threads = [threading.Thread(target=self.side, args=(w,)) for w in self.workers.values()]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        return time.monotonic() - self.t0


class SharedContext(Condition):
    """C2: a generated context package about the base commit. It does not mention the other task."""

    name = "shared_context"

    def prepare(self) -> None:
        self.ws = Workspace(self.repo)

    def equip(self, w: Worker) -> None:
        package = self.ws.context.build(f"{w.title}\n{w.task}", token_budget=CONTEXT_TOKENS)
        w.agent.task += f"\n\n# What we know about this repository\n\n{package.rendered}"

    def close(self) -> None:
        self.ws.close()


class TaskBoard(Condition):
    """C3: a place to post and read. Nothing is enforced or analysed."""

    name = "task_board"

    def prepare(self) -> None:
        self.board: list[str] = []

    def equip(self, w: Worker) -> None:
        who = f"developer {w.side.upper()}"
        self.board.append(f"{who} works on: {w.title}. {w.task}")

        def post(a: dict) -> str:
            with self.changed:
                self.board.append(f"{who}: {a['text'][:1000]}")
            return "posted"

        w.agent.extra_tools = {
            "post_note": (_tool("post_note", "Post a note on the task board that all developers can read.",
                                {"text": "str:The note"}), post),
            "read_board": (_tool("read_board", "Read the task board: who works on what, and their notes.", {}),
                           lambda a: "\n\n".join(self.board)),
        }
        w.agent.task += (f"\n\nYou are {who}. Another developer is working on this repository at the same time, in another "
                         "working tree. The task board shows what everybody is doing; use it to tell others what may "
                         "concern them.")


class FileCollision(Condition):
    """C4: the second one to touch a file is warned and goes on when the first has landed."""

    name = "file_collision"

    def prepare(self) -> None:
        self.owner: dict[str, str] = {}
        self.waiting: set[str] = set()

    def equip(self, w: Worker) -> None:
        w.agent.before_edit = lambda path: self.claim(w, path)

    def claim(self, w: Worker, path: str) -> str | None:
        with self.changed:
            peer = self.peer(w)
            if self.owner.setdefault(path, w.side) == w.side or peer.state != "working":
                return None
            if peer.side in self.waiting:  # it waits for us, so waiting for it would never end
                return None
            self.waiting.add(w.side)
        self.report(w, "shared_file", path=path)
        self.invalidate(w, "shared_file")
        self.wait_for(peer)
        with self.changed:
            self.waiting.discard(w.side)
            self.owner[path] = w.side
        if peer.state != "landed":
            return None
        bad = self.pull(w)
        return (f"Another developer was changing {path} too. That change is finished and has been merged into your working tree"
                + (f"; Git left conflict markers in {', '.join(bad)}" if bad else "")
                + ". Read the file again before you edit it.")


class Sequential(Condition):
    """C6: one after the other, each on the updated trunk."""

    name = "sequential"

    def run(self) -> float:
        self.t0 = time.monotonic()
        for side in self.order:
            w = self.workers[side]
            git(w.tree, "reset", "-q", "--hard", "main")
            self.side(w)
        return time.monotonic() - self.t0


class MergeQueue(Condition):
    """C8: every branch is tested on top of the current trunk before it lands; the output of a failure goes back."""

    name = "merge_queue"
    gate = True


class BlanketTests(MergeQueue):
    """The merge queue, and whoever lands second is always asked for a test of the interaction.

    Separates what a targeted request adds from what asking for more tests adds.
    """

    name = "merge_queue_tests"

    def request(self, w: Worker, trunk: str) -> str | None:
        if trunk == self.base or any(r["side"] == w.side for r in self.requests):
            return None
        return (f"Another developer's change is finished and is now merged into your working tree: \"{self.peer(w).title}\". Before yours is accepted, "
                "add a test for the way your change and that one work together, run the tests, and correct what they show.")


class _Planned(Condition):
    """Agents name what they will change and rely on before they edit; the scheduler then orders the work."""

    config = WorkspaceConfig

    clearing_rule = "always"  # chosen by the study of clearing rules, see benchmark/README.md; explicit, so that no default decides

    def prepare(self) -> None:
        config = self.config()
        config.manager = replace(config.manager, clearing_rule=self.clearing_rule)
        self.ws = Workspace(self.repo, config)
        self.plans: dict[str, dict] = {}
        self.modes: dict[str, str] | None = None

    def equip(self, w: Worker) -> None:
        w.agent.extra_tools = {"declare_plan": (_tool(
            "declare_plan", "Say what you are going to do, once, before your first edit. Name symbols as "
            "path/file.py::function or path/file.py::Class.method, or give a file path.",
            {"writes": "list:Symbols you expect to change or add", "reads": "list:Existing symbols your change relies on"}),
            lambda a: self.declare(w, a))}
        w.agent.before_edit = lambda path: None if w.side in self.plans else "Call declare_plan before the first edit."
        w.agent.task += ("\n\nOther developers work on this repository at the same time. Read what you need, then call "
                         "declare_plan before your first edit.")

    def declare(self, w: Worker, plan: dict) -> str:
        if w.side in self.plans:
            return "Your plan is known already."
        ids = {k: [s.strip().removeprefix("./") for s in plan[k] if isinstance(s, str) and s.strip()][:40] for k in ("writes", "reads")}
        self.register(w, ids)
        peer = self.peer(w)
        with self.changed:
            self.plans[w.side] = ids
            self.changed.notify_all()
            self.changed.wait_for(lambda: peer.side in self.plans or peer.state != "working" or peer.solo is not None)
            if self.modes is None and peer.side in self.plans:
                self.modes = self.schedule()
        if peer.side in self.plans and (self.modes or {}).get(w.side) == "sequenced" and peer.state == "working":
            self.report(w, "sequenced")
            self.wait_for(peer)
            if peer.state == "landed":
                self.refresh(w)
                return "Noted. A related change went first; it is finished and is now in your working tree. Read the files again."
        if peer.side in self.plans and (self.modes or {}).get(peer.side) == "sequenced":
            return "Noted. You go first: a related task waits until your change is finished. Go on with your work."
        return "Noted. Go on."

    def register(self, w: Worker, ids: dict) -> None:
        raise NotImplementedError

    def transactions(self) -> list[Transaction]:
        raise NotImplementedError

    def refresh(self, w: Worker) -> None:
        raise NotImplementedError

    def schedule(self) -> dict[str, str]:
        txs = self.transactions()
        plan = self.ws.scheduler.plan(txs, max_parallel=2)
        self.adopt(plan)
        side = {t.id: s for t, s in zip(txs, "ab", strict=True)}
        return {side[t.tx_id]: t.mode for t in plan.tasks}

    def adopt(self, plan) -> None:
        pass

    def close(self) -> None:
        self.ws.close()


class DependencyScheduling(_Planned):
    """C5: the dependency graph orders or separates the tasks. No contracts, assumptions, notices or validation.

    The risk that the scheduler sees comes from every detector signal except call compatibility, fields and
    assumptions, which ``WorkspaceConfig.ablate("contracts")`` switches off.
    """

    name = "dependency_scheduling"

    @staticmethod
    def config() -> WorkspaceConfig:
        return WorkspaceConfig.ablate("contracts")

    def prepare(self) -> None:
        super().prepare()
        self.txs: dict[str, Transaction] = {}

    def register(self, w: Worker, ids: dict) -> None:
        base = self.ws.engine.snapshot(self.base)
        reads = [base.nodes[r] for r in ids["reads"] if r in base.nodes]
        self.txs[w.side] = Transaction(
            agent_id=w.side, title=w.title, base_commit=self.base,
            intended_writes=[WriteEntry(symbol_id=s) for s in ids["writes"]],
            read_set=[ReadEntry(symbol_id=n.id, source=Source.DECLARED, sig_hash=n.sig_hash, body_hash=n.body_hash) for n in reads])

    def transactions(self) -> list[Transaction]:
        return [self.txs[s] for s in "ab"]

    def refresh(self, w: Worker) -> None:
        self.pull(w)


class Helix(_Planned):
    """C7: the complete protocol, through the interfaces a real client uses."""

    name = "helix"
    ablated: tuple[str, ...] = ()
    policy = "full"  # fixed, because "auto" decides by time and the machine is shared; policies are compared in replay
    message = "generated"  # what an agent is told about a conflict: none | vague | symbols | generated | oracle

    def config(self) -> WorkspaceConfig:
        c = WorkspaceConfig.ablate(*self.ablated)
        c.verify = replace(c.verify, policy=self.policy, always_full=False)
        c.manager = replace(c.manager, clearing_rule=self.clearing_rule)  # also in the workspaces of the two sides, which decide
        return c

    def prepare(self) -> None:
        super().prepare()
        git(self.repo, "checkout", "-q", "main")  # the manager integrates into the branch that is checked out
        self.spaces = {s: Workspace(self.repo, self.config()) for s in "ab"}
        self.tx: dict[str, str] = {}
        self.seen: dict[str, dict] = {}  # strongest status of every conflict

    def worktree(self, side: str) -> Path:
        tx = self.spaces[side].manager.register(side, getattr(self.case, f"title_{side}"), getattr(self.case, f"task_{side}"))
        self.tx[side] = tx.id
        return Path(tx.worktree)

    def equip(self, w: Worker) -> None:
        super().equip(w)
        w.agent.news = lambda: self.news(w)
        w.agent.on_read = lambda path: self.spaces[w.side].manager.record_reads(self.tx[w.side], [path])

    def start(self, w: Worker) -> None:
        package = self.spaces[w.side].context.build(f"{w.title}\n{w.task}", token_budget=CONTEXT_TOKENS, tx_id=self.tx[w.side])
        w.agent.task += f"\n\n# What we know about this repository\n\n{package.rendered}"

    def register(self, w: Worker, ids: dict) -> None:
        self.spaces[w.side].manager.declare(self.tx[w.side], reads=[ReadEntry(symbol_id=s) for s in ids["reads"]],
                                            writes=[WriteEntry(symbol_id=s) for s in ids["writes"]])

    def transactions(self) -> list[Transaction]:
        return [self.ws.manager.get(self.tx[s]) for s in "ab"]

    def schedule(self) -> dict[str, str]:
        if self.ablated_scheduling:
            return dict.fromkeys("ab", "optimistic")
        return super().schedule()

    ablated_scheduling = False

    def adopt(self, plan) -> None:
        self.ws.manager.adopt(plan)  # from here on notices respect the order

    def refresh(self, w: Worker) -> None:
        self.spaces[w.side].manager.rebase(self.tx[w.side])

    def news(self, w: Worker) -> str:
        """Notices the system has for this agent, in the wording under test."""
        m, tx_id = self.spaces[w.side].manager, self.tx[w.side]
        m.observe(tx_id)
        self.collect(w)
        notes, asked = [], []
        for n in m.notifications(tx_id):
            m.acknowledge(n.id)
            if n.severity == "info":
                continue
            if n.kind == "test_request":  # the same words in every arm: it asks for a test and reports no conflict
                self.requests.append({"side": w.side, "before": snapshot(w.tree), "tokens": w.agent.usage.tokens, "usd": w.agent.usage.usd})
                asked.append(self.sent(w, f"{n.message} {n.action}".strip()[:NOTICE_CHARS]))
                continue
            self.report(w, "notice", severity=n.severity, text=n.message[:400], by_tests=RAN in n.message)
            self.invalidate(w, f"notice:{n.severity}")
            notes.append(n)
        return "\n\n".join(x for x in (self.wording(w, notes) if notes else "", *asked) if x)

    def wording(self, w: Worker, notes: list, reason: str = "") -> str:
        """The message about a conflict, which is under test. Timing, the length limit and what surrounds it are the same in every arm."""
        return self.sent(w, self.compose(w, notes, reason)[:NOTICE_CHARS])

    def compose(self, w: Worker, notes: list, reason: str) -> str:
        if self.message == "none":
            return ""
        if self.message == "vague":
            return VAGUE
        if self.message == "symbols":
            known = {c.id: c for c in self.spaces[w.side].manager.conflicts(self.tx[w.side])}
            symbols = {s for n in notes if n.conflict_id in known for s in known[n.conflict_id].symbols}
            return f"{VAGUE} Symbols involved: {', '.join(sorted(symbols)) or 'unknown'}."
        if self.message == "oracle":  # the other side's task, why the two collide, and its code: an upper bound
            p = self.peer(w)
            try:
                content = snapshot(p.tree)
            except (OSError, RuntimeError, subprocess.CalledProcessError):
                content = head_of(self.repo)
            changed = [f for f in git(self.repo, "diff", "--name-only", self.base, content).stdout.decode().splitlines()
                       if "test" not in f.rsplit("/", 1)[-1]]
            diff = git(self.repo, "diff", self.base, content, "--", *changed).stdout.decode() if changed else ""
            return f"The other developer's task: {p.title}. {p.task}\n\nWhy the two collide: {self.case.why}\n\n{diff}"
        return "\n\n".join(f"{n.severity.upper()}: {n.message} {n.action}".strip() for n in notes) or reason

    def collect(self, w: Worker) -> None:
        rank = ("suspected", "unverified", "verified_compatible", "detected", "verified_regression")
        for c in self.spaces[w.side].manager.conflicts(self.tx[w.side]):
            status = c.status.value
            with self.changed:
                old = self.seen.get(c.id)
                if status in rank and (old is None or rank.index(status) > rank.index(old["status"])):
                    self.seen[c.id] = {"status": status, "risk": c.risk, "kind": c.kind.value,
                                       "signals": sorted({s.name for s in c.signals})}

    def unanswered(self, w: Worker) -> list[dict]:
        return [q for q in self.requests if q["side"] == w.side and "after" not in q]

    def answered(self, w: Worker) -> None:
        for q in self.unanswered(w):
            q |= {"after": snapshot(w.tree), "tokens": w.agent.usage.tokens - q["tokens"], "usd": w.agent.usage.usd - q["usd"]}

    def land(self, w: Worker) -> None:
        m, tx_id = self.spaces[w.side].manager, self.tx[w.side]
        self.answered(w)  # a request that came while the agent was still at work
        for _ in range(12):
            try:
                tx = m.propose(tx_id)
                if tx.state == TxState.APPROVED:
                    tx = m.commit(tx_id)
            except ValueError as e:
                raise Failed(str(e)) from e
            self.collect(w)
            if tx.state == TxState.COMMITTED:
                return
            if tx.state == TxState.DEFERRED:
                self.report(w, "deferred", reason=tx.decision_reason[:300], by_tests=RAN in tx.decision_reason)
                self.invalidate(w, "deferred")
                self.wait_for(self.peer(w))
                m.rebase(tx_id)
                continue
            if tx.state != TxState.NEEDS_REVISION:
                self.report(w, tx.state.value, reason=tx.decision_reason[:300])
                raise Failed(f"{tx.state.value}: {tx.decision_reason}")
            if text := self.sent_back(w, tx):
                self.again(w, text)
            self.answered(w)
        raise Failed("the protocol did not settle")

    def sent_back(self, w: Worker, tx: Transaction) -> str:
        """The change was not accepted: bring the tree up to date and say what has to be done. Empty: only try again."""
        reason = tx.decision_reason
        self.report(w, "needs_revision", reason=reason[:300], by_tests=RAN in reason)
        self.invalidate(w, "needs_revision")
        open_before = len(self.unanswered(w))
        news = self.news(w) or self.wording(w, [], reason)
        tx = self.spaces[w.side].manager.rebase(tx.id)
        for q in self.unanswered(w)[open_before:]:
            q["before"] = snapshot(w.tree)  # with the other change merged in, as the agent finds it
        if tx.state == TxState.NEEDS_REVISION:
            news += f"\n\n{tx.decision_reason}"  # conflict markers
        return "\n\n".join(x for x in ("Your change was not accepted.", news, MERGED) if x)

    def leave(self, w: Worker, state: str) -> None:
        if state == "failed":
            try:
                self.spaces[w.side].manager.abort(self.tx[w.side], "the agent gave up")
            except Exception as e:  # noqa: BLE001
                self.report(w, "abort_failed", reason=f"{type(e).__name__}: {e}")

    def verification_seconds(self) -> float:
        from ..core.models import VerificationReport

        return sum(r.seconds for r in self.ws.store.all(VerificationReport))

    def pair_coverage(self) -> list[list[bool | None]]:
        from ..core.models import VerificationReport

        return [[i.covered for i in r.interactions] for r in self.ws.store.all(VerificationReport) if r.interactions]

    def verification_basis(self) -> list[str]:
        from ..core.models import VerificationReport

        return [n[:200] for r in self.ws.store.all(VerificationReport) for n in r.notes if n.startswith("basis")]

    def close(self) -> None:
        for ws in (self.ws, *self.spaces.values()):
            ws.close()


class LeanHelix(Helix):
    """C7, version 2: the same detection and verification, and the product's client style "lean".

    No package, no declared plan (what an agent will change is read from its edits) and no schedule. ``lookup`` and
    ``digest`` are the SDK's; what is said after a rejection has the parts and the order of the lean MCP server.
    """

    name = "helix_lean"

    def config(self) -> WorkspaceConfig:
        c = super().config()
        c.client = ClientConfig(style="lean")
        return c

    def prepare(self) -> None:
        super().prepare()
        self.clients = {s: LocalClient(workspace=ws) for s, ws in self.spaces.items()}

    def equip(self, w: Worker) -> None:
        client, tx_id = self.clients[w.side], self.tx[w.side]
        w.agent.news = lambda: self.news(w)
        w.agent.on_read = lambda path: self.spaces[w.side].manager.record_reads(tx_id, [path])
        w.agent.extra_tools = {"lookup": (_tool(
            "lookup", "Where a symbol is defined, its signature, what uses it and its tests. Takes a name or search words.",
            {"what": "str:Name or search words"}), lambda a: self.lookup(client, tx_id, a["what"]))}

    @staticmethod
    def lookup(client: LocalClient, tx_id: str, what: str) -> str:
        try:
            return client.lookup(what, tx_id=tx_id)
        except HelixError as e:  # shown to the agent as a tool error, as the MCP server does
            raise ValueError(e.detail) from e

    def start(self, w: Worker) -> None:
        pass

    def news(self, w: Worker) -> str:
        """Between two steps of the agent. When it has finished, ``land`` decides and nothing is said here."""
        self.clients[w.side].observe(self.tx[w.side])
        self.collect(w)
        if not w.agent.messages or w.agent.messages[-1]["role"] == "assistant":
            return ""
        return self.digest(w, "notice")

    def digest(self, w: Worker, how: str) -> str:
        """The product's digest, and for the record what it was about. It may merge the trunk into the working tree."""
        client, tx_id = self.clients[w.side], self.tx[w.side]
        known = {c.id: c for c in client.conflicts(tx_id)}
        about = [n for n in client.notifications(tx_id) if n.severity != "info"
                 and (c := known.get(n.conflict_id or "")) and TRUNK in (c.tx_a, c.tx_b)]
        if about and how == "notice":  # before the merge; after a rejection this was recorded already
            self.invalidate(w, "notice")
        text = client.digest(tx_id)
        if text and how == "notice":
            severity = "info" if not about else "critical" if any(n.severity == "critical" for n in about) else "warning"
            self.report(w, "notice" if about else "early", severity=severity, text=text[:400], by_tests=RAN in text)
        return self.sent(w, text) if text else ""

    def sent_back(self, w: Worker, tx: Transaction) -> str:
        m, client = self.spaces[w.side].manager, self.clients[w.side]
        reason = tx.decision_reason[:300]
        if m.waiting_for(tx.id):
            self.report(w, "waits", reason=reason)  # that change cannot be merged in yet
            self.wait_for(self.peer(w))
            m.rebase(tx.id)
            return ""
        runs = [r for r in client.reports() if tx.id in r.tx_ids and r.target_commit]
        why = failing(max(runs, key=lambda r: r.created_at, default=None), self.spaces[w.side].config.client.notice_chars)
        self.report(w, "needs_revision", reason=reason, by_tests=RAN in tx.decision_reason or (bool(why) and head_of(self.repo) != self.base))
        self.invalidate(w, "needs_revision")
        news = self.digest(w, "needs_revision")
        return "\n".join(x for x in ("Your change was not accepted.", news, self.sent(w, why or reason),
                                     "Correct what needs correcting, run the tests and finish.") if x)


def _variant(name: str, **attrs) -> type[Helix]:
    return type(name, (Helix,), {"name": name, **attrs})


SEVEN = [Condition, SharedContext, TaskBoard, FileCollision, DependencyScheduling, Sequential, Helix]
CONDITIONS: dict[str, Callable[..., Condition]] = {c.name: c for c in [*SEVEN, MergeQueue, BlanketTests]}  # the main plan; version 2 of C7 joins it at the freeze
VARIANTS: dict[str, Callable[..., Condition]] = {
    LeanHelix.name: LeanHelix,
    "message_none": _variant("message_none", message="none"),
    "message_vague": _variant("message_vague", message="vague"),
    "message_symbols": _variant("message_symbols", message="symbols"),
    "message_oracle": _variant("message_oracle", message="oracle"),
    "without_semantic_graph": _variant("without_semantic_graph", ablated=("semantic_graph",)),
    "without_contracts": _variant("without_contracts", ablated=("contracts",)),
    "without_invalidation": _variant("without_invalidation", ablated=("context_invalidation",)),
    "without_scheduling": _variant("without_scheduling", ablated_scheduling=True),
}
