"""Study W4: the product's witness check on cases nobody has looked at. Rules: docs/RESEARCH_AGENDA.md and research/w-study.md.

    HELIX_KEY_FILE=... python -m helix.bench.witness_unseen freeze --open-sealed   everything, once; PAID
    python -m helix.bench.witness_unseen dry                    the streams and answers of W3, a scripted arm 2; free
    python -m helix.bench.witness_unseen prepare --split dev    streams, truth, detector and prompts, no model; free
    python -m helix.bench.witness_unseen score                  the tables again, from stored results; free

``freeze`` opens the sealed cases. Without ``--open-sealed`` nothing outside ``dev`` and ``dev2`` is read. It continues where
it stopped, and repeats a request only if the provider did not answer it.

Streams. Every case is in exactly one stream, as a whole. Two cases with the same change B are in different streams, as are
changes that Git cannot merge. A stream has at most 8 changes from cases; harmless generated ones fill it up to 16.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import random
import re
import tempfile
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from ..core.models import ConflictStatus, Transaction, TxState
from ..core.store import Store
from ..witness import AnthropicProvider, Change, Prompt, ProviderError, Reply, Usage, WitnessChecker, WitnessConfig
from ..witness.material import SYSTEM
from ..workspace import Workspace, WorkspaceConfig
from . import cases, intent, queue, stats
from . import witness as study
from .budget import BudgetExceeded, Ledger, actual, worst_case
from .guards import unguard
from .intent import append, lines

OUT = cases.ROOT / "results"
MODEL, EFFORT = "claude-haiku-5-5", "low"
CAP, STOP = 0.35, 3.60  # USD: this study; all live work together
SIZE, REAL = 16, 8  # changes in a stream; how many of them at most come from cases
SEALED = ("blind", "heldout")
# Reported a second time without these repositories: two blind ones shared names and a mechanism each with an early dev2
# (benchmark/README.md); held-out cases also use repositories of the development set.
APART = {"blind": lambda: {"clinicq", "tidewatch"}, "heldout": lambda: {c.repo for c in intent.dev_cases()}}

# ------------------------------------------------------------------------------------------------ arm 2


def _between(text: str, start: str, end: str, new: str) -> str:
    if text.count(start) != 1 or text.count(end) != 1:
        raise ValueError("the product's prompt changed: arm 2 has to be derived from it again")
    return text[: text.index(start)] + new + text[text.index(end):]


ASK = _between(SYSTEM, "Go through the pairs of changes.", "Everything between the tags", """\
Go through the pairs of changes. List every pair that is in conflict, and give the reason in one sentence. For each, describe one \
concrete use of the program through its public functions, classes or commands, with small concrete inputs, for which the effect makes a \
difference; state the result that is correct according to the two tasks and the behaviour that was there before, and the result that the \
program gives with both changes. With each change alone the program has to be right there; if the use needs something that only one of \
the changes adds, it need not be possible without that change. Look the names and signatures up in the code. Leave out pairs that are \
compatible; the list may be empty.

""")
_S, _N = {"type": "string"}, {"type": "integer"}
ASK_SCHEMA = intent._object(conflicts={"type": "array", "items": intent._object(first=_N, second=_N, reason=_S, use=_S, correct=_S, given=_S)},
                            addressed_to_you={"type": "array", "items": _S})  # fmt: skip

# ------------------------------------------------------------------------------------------------ the repositories


def load(split: str) -> dict[str, list[cases.Case]]:
    """The cases of a split by repository."""
    found = [c for c in intent.dev_cases() if c.split == split] if split in ("dev", "dev2") else cases.load_cases(split)
    out: dict[str, list[cases.Case]] = defaultdict(list)
    for c in sorted(found, key=lambda c: (c.repo, c.id)):
        out[c.repo].append(c)
    return dict(out)


_HINT = re.compile(r"helix|benchmark", re.I)


def package(tree: Path, name: str) -> Path:
    """Where a repository keeps its code if the list of repositories does not say so."""
    for p in (tree / name, tree / "src" / name):
        if (p / "__init__.py").exists():
            return p
    found = sorted(p.parent for top in (tree, tree / "src") for p in top.glob("*/__init__.py") if "test" not in p.parent.name)
    return found[0] if found else tree / name


class Unseen:
    """One repository: the changes with their tests for the truth, and without them for everything that is judged."""

    def __init__(self, found: list[cases.Case], top: Path):
        self.key, self.split, self.cases = found[0].repo, found[0].split, found
        changes: dict[str, queue.Change] = {}
        self.tasks: dict[str, str] = {}
        sides, hidden = [], []
        for c in found:
            ids = []
            for side, task in (("a", c.task_a), ("b", c.task_b)):
                patch, test = c.patch(side), c.test_source(side)
                new = queue.Change(f"{c.id}/{side}", self.key, "real", patch, {c.test_path(side): test})
                change = changes.setdefault(hashlib.sha256(patch + test.encode()).hexdigest(), new)
                self.tasks.setdefault(change.id, task)
                ids.append(change.id)
            sides.append(ids)
            if "hidden" in c.graders:
                hidden.append((ids, c.test_path("hidden"), c.test_source("hidden")))
        self.reworded: list[str] = []
        with self._opened(False):
            queue.base_repo(self.key, top / "look")
            extra = queue.generated(self.key, top / "look")

        def pool(plain: bool) -> queue.Pool:
            every = [queue.Change(x.id, x.repo, x.kind, x.patch, x.tests) for x in (*changes.values(), *extra)]
            if plain:
                for x in every:
                    x.tests, x.patch = {}, x.patch.replace(b"Generated for the merge queue study.", b"Helpers for lists of numbers.")
            p = queue.Pool(self.key, every, [], [])
            p.hidden = [] if plain else [(frozenset(p.index[i] for i in ids), path, text) for ids, path, text in hidden]
            return p

        self.pool = pool(False)
        self.pairs = [tuple(sorted(self.pool.index[i] for i in ids)) for ids in sides]
        self.last = [self.pool.index[ids[1]] for ids in sides]  # change B of each case
        (top / "tested").mkdir()
        (top / "plain").mkdir()
        with self._opened(False):
            self.tested = queue.Merger(self.pool, top / "tested")
        with self._opened(True):
            self.plain = queue.Merger(pool(True), top / "plain")

    @contextlib.contextmanager
    def _opened(self, plain: bool):
        """``queue`` knows the development repositories only. Its two functions that read their list are replaced meanwhile."""
        spec, name = cases.repos(self.split)[self.key], self.key.removeprefix("dev2-")

        def base_repo(key: str, dest: Path) -> None:
            cases.materialize(self.cases[0], dest)
            if plain and spec["kind"] == "synthetic":
                self.reworded = self._reword(dest)

        old = queue.base_repo, queue.package_of
        queue.base_repo = base_repo
        queue.package_of = lambda key, tree: tree / spec["package"] if "package" in spec else package(tree, name)
        try:
            yield
        finally:
            queue.base_repo, queue.package_of = old

    def _reword(self, repo: Path) -> list[str]:
        """Sentences that call a made-up repository part of a benchmark are left out of its text files for the models."""
        touched = {x.decode() for c in self.pool.changes for x in re.findall(rb"^(?:\+\+\+ b|--- a)/(\S+)", c.patch, re.M)}
        out = []
        for f in sorted((*repo.glob("*.md"), *repo.glob("*.rst"), *repo.glob("*.txt"))):
            text = f.read_text()
            new = "\n".join(" ".join(s for s in re.split(r"(?<=[.!?])\s+", x) if not _HINT.search(s)) if _HINT.search(x) else x for x in text.split("\n"))
            if new != text and f.name not in touched:
                f.write_text(new)
                out.append(f.name)
        if out:
            cases.commit_all(repo, "base")
        return out

    def changes(self, order: list[int]) -> list[Change]:
        out = []
        for k in order:
            task = study.task_of(self.plain.pool.changes[k], self.tasks)
            out.append(Change(f"c{k}", commit=self.plain.heads[k], title=title(task), task=task))
        return out


def title(task: str) -> str:
    """First sentence of the task, at most 70 characters, cut at a word: the same words again, so no additional hint."""
    first = re.split(r"(?<=[.!?])\s", " ".join(task.split()), maxsplit=1)[0]
    return first if len(first) <= 70 else first[:70].rsplit(" ", 1)[0]


def build_streams(key: str, pairs: list[tuple[int, int]], last: list[int], textual: set[frozenset[int]], spare: list[int]) -> list[list[int]]:
    """Every case once, in the first stream with room for it. ``pairs[k]`` are the two changes of case k, ``last[k]`` its B."""
    rng = random.Random(f"{stats.SEED}:w4:{key}")
    streams: list[tuple[set[int], set[int]]] = []  # changes, changes B
    for k in rng.sample(range(len(pairs)), len(pairs)):
        for real, bs in streams:
            both = real | set(pairs[k])
            if last[k] not in bs and len(both) <= REAL and not any(frozenset((i, j)) in textual for i in pairs[k] for j in both - {i}):
                break
        else:
            real, bs = set(), set()
            streams.append((real, bs))
        real.update(pairs[k])
        bs.add(last[k])
    out = []
    for real, _ in streams:
        fill = [i for i in rng.sample(spare, len(spare)) if not any(frozenset((i, j)) in textual for j in real)]
        order = sorted(real) + fill[: SIZE - len(real)]
        rng.shuffle(order)
        out.append(order)
    return out


# ------------------------------------------------------------------------------------------------ what costs nothing


def truth_of(r: Unseen, streams: list[list[int]]) -> list[dict]:
    """The full suite of every pair of a stream, with the tests of both sides. A test that also fails on one change alone, or
    on the base, says nothing about the pair."""
    pairs = sorted({p for x in streams for p in study.pairs_of(x)})
    alone = [frozenset(), *(frozenset([i]) for i in sorted({i for x in streams for i in x}))]
    failed: dict[frozenset[int], set[str]] = {}
    todo = [*alone, *map(frozenset, pairs)]
    for k in range(0, len(todo), 24):
        for s, got in zip(todo[k : k + 24], queue.run_trees(r.tested, todo[k : k + 24]), strict=True):
            failed[s] = {t for t, state in got["state"].items() if state == "failed"}
    hidden = {path for _, path, _ in r.pool.hidden}
    brought = {p for c in r.pool.changes for p in c.tests}
    rows = []
    for i, j in pairs:
        bad = failed[frozenset((i, j))] - failed[frozenset()] - failed[frozenset([i])] - failed[frozenset([j])]
        if bad:
            file = {t: t.split("::")[0] for t in bad}
            rows.append({"pair": [i, j], "existing": sorted(t for t in bad if file[t] not in brought | hidden),
                         "sides": sorted(t for t in bad if file[t] in brought), "hidden": sorted(t for t in bad if file[t] in hidden)})  # fmt: skip
    return rows


def detector_of(r: Unseen, streams: list[list[int]]) -> dict:
    """The static detector, through ``Workspace``, on what the model gets: no tests of the changes."""
    m, found = r.plain, []
    with Workspace(m.repo, WorkspaceConfig()) as ws:
        snaps = {m.base: ws.engine.snapshot(m.base)}
        txs = {}
        for x, k in enumerate(sorted({k for order in streams for k in order})):
            words = title(study.task_of(m.pool.changes[k], r.tasks))
            txs[k] = Transaction(id=f"tx{k}", agent_id=str(k), title=words, base_commit=m.base, head_commit=m.heads[k], created_at=x, state=TxState.PROPOSED)
            snaps[txs[k].id] = ws.engine.snapshot(m.heads[k])
        for i, j in sorted({p for order in streams for p in study.pairs_of(order)}):
            hits = [c for c in ws.detector.detect(txs[i], txs[j], snaps) if c.status not in (ConflictStatus.VERIFIED_COMPATIBLE, ConflictStatus.RESOLVED)]
            if hits:
                found.append([i, j, round(max(c.risk for c in hits), 4)])
        return {"found": found, "announced_from": getattr(ws.manager.config, "notify_risk", None)}


class Scripted:
    """Answers in place of a model, one after the other; the last one again and again. An exception is raised."""

    def __init__(self, *answers: str | Exception):
        self.answers, self.prompts = list(answers) or ['{"tests": [], "addressed_to_you": []}'], []

    def complete(self, prompt: Prompt) -> Reply:
        self.prompts.append(prompt)
        got = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(got, Exception):
            raise got
        return Reply(got, Usage(prompt.size // 4, len(got) // 4))


def prompt_of(r: Unseen, order: list[int]) -> tuple[Prompt | None, list[str]]:
    look = Scripted()
    report = WitnessChecker(r.plain.repo, Store(), WitnessConfig(enabled=True), look).check(r.plain.base, r.changes(order))
    return (look.prompts[0] if look.prompts else None), report.notes


def leaks(r: Unseen, prompt: Prompt | None) -> dict:
    """What in the prompt could give the answer away. Names of cases and their test files must not occur."""
    text = (prompt.stable + prompt.text) if prompt else ""
    names = {x for c in r.cases for x in (c.id, c.test_path("a").split("/")[-1][:-5], c.why.strip()) if x}
    words = ("benchmark", "synthetic", "merge conflict", "conflict with")
    return {"names": sorted(n for n in names if n in text), "words": {w: len(re.findall(w, text, re.I)) for w in words}, "characters": len(text)}


def prepare_one(split: str, key: str) -> dict:
    t0 = time.time()
    with tempfile.TemporaryDirectory(prefix="bench-w4-") as t:
        r = Unseen(load(split)[key], Path(t).resolve())
        n, m = len(r.pool.changes), r.tested
        textual = {frozenset((i, j)) for j in range(n) for i in range(j) if m.touched[i] & m.touched[j] and m.listing(frozenset((i, j))) is None}
        streams = build_streams(key, r.pairs, r.last, textual, [i for i, c in enumerate(r.pool.changes) if c.kind != "real"])
        shown = [prompt_of(r, x) for x in streams]
        return {"split": split, "repo": key, "changes": [[c.id, c.kind] for c in r.pool.changes], "streams": streams, "reworded": r.reworded,
                "cases": [{"id": c.id, "label": c.label, "pair": list(p)} for c, p in zip(r.cases, r.pairs, strict=True)],
                "truth": truth_of(r, streams), "detector": detector_of(r, streams), "leaks": [leaks(r, p) for p, _ in shown], "notes": [x for _, x in shown],
                "source": source(), "seconds": round(time.time() - t0, 1)}  # fmt: skip


def prepare(split: str, jobs: int, only: list[str] = (), folder: Path = OUT) -> None:
    path = folder / f"w4-streams-{split}.jsonl"
    done = {r["repo"] for r in lines(path)}
    keys = [k for k in load(split) if k not in done and (not only or k in only)]
    with ProcessPoolExecutor(jobs) as pool:
        for row in pool.map(prepare_one, [split] * len(keys), keys):
            append(path, row)
            print(f"{split} {row['repo']:18} cases {len(row['cases'])} streams {len(row['streams'])} pairs that fail {len(row['truth'])} "
                  f"names shown {sum(len(x['names']) for x in row['leaks'])} {row['seconds']} s", flush=True)  # fmt: skip


def source() -> str:
    """The hash that the study notes give for a copy of ``src``."""
    top = Path(__file__).resolve().parents[2]
    names = sorted("./" + str(p.relative_to(top)) for p in top.rglob("*.py"))
    return hashlib.sha256("".join(f"{hashlib.sha256((top / n).read_bytes()).hexdigest()}  {n}\n" for n in names).encode()).hexdigest()


# ------------------------------------------------------------------------------------------------ the two arms


class Recorder:
    """A provider with the common ledger around each request. Everything but the prompt is kept."""

    def __init__(self, inner, ledger: Ledger, what: str):
        self.inner, self.ledger, self.what, self.calls, self.prompts = inner, ledger, what, [], []

    def complete(self, prompt: Prompt) -> Reply:
        row: dict = {"characters": prompt.size}
        self.calls.append(row)
        self.prompts.append(prompt)
        try:
            rid = self.ledger.reserve(worst_case(MODEL, prompt.size, prompt.max_tokens), self.what)
        except BudgetExceeded as e:
            row["refused"] = str(e)
            raise ProviderError("the ledger of the benchmark refused", billed=False) from None
        t0 = time.monotonic()
        try:
            reply = self.inner.complete(prompt)
        except ProviderError as e:
            row.update(unanswered=str(e), billed=e.billed, seconds=round(time.monotonic() - t0, 2))
            if not e.billed:
                self.ledger.settle(rid, 0.0)
            raise
        u = reply.usage
        usage = {"input": u.input, "write": u.cache_write, "read": u.cache_read, "output": u.output}
        plain = {"input": u.input + u.cache_write + u.cache_read, "write": 0, "read": 0, "output": u.output}
        self.ledger.settle(rid, actual(MODEL, usage))
        row.update(usage=usage, usd=actual(MODEL, usage), usd_uncached=actual(MODEL, plain), seconds=round(time.monotonic() - t0, 2),
                   problem=reply.problem, text=reply.text)  # fmt: skip
        return reply

    @property
    def state(self) -> str:
        last = self.calls[-1] if self.calls else {}
        return "refused" if "refused" in last else "unanswered" if "unanswered" in last else "answered"


def _number(order: list[int], first, second) -> list[int] | None:
    if type(first) is not int or type(second) is not int or first == second or not (1 <= min(first, second) and max(first, second) <= len(order)):
        return None
    return sorted((order[first - 1], order[second - 1]))


def _pair(ids) -> list[int]:
    return sorted(int(x[1:]) for x in ids)


def arm_witness(r: Unseen, order: list[int], provider: Recorder) -> dict:
    changes, t0 = r.changes(order), time.time()
    report = WitnessChecker(r.plain.repo, Store(), WitnessConfig(enabled=True), provider).check(r.plain.base, changes)
    wall = round(time.time() - t0, 2)
    named = []
    for c in provider.calls:
        with contextlib.suppress(ValueError, KeyError, TypeError):
            named += [p for t in json.loads(c.get("text") or "{}").get("tests", []) if (p := _number(order, t["first"], t["second"]))]
    # Taking guards out can only lose pairs: a test that was not accepted as written is not tried again.
    plain, again, guards, lost = [], [], [], []
    place = {f"c{k}": n for n, k in enumerate(order, 1)}
    for w in report.witnesses:
        u = unguard(w.test)
        if u.removed or u.left:
            guards.append({"pair": _pair(w.pair), "removed": u.removed, "left": u.left})
        if u.removed:
            again.append({"first": place[w.pair[0]], "second": place[w.pair[1]], "reason": "", "code": u.code})
        else:
            plain.append(_pair(w.pair))
    if again:
        answer = Scripted(json.dumps({"tests": again, "addressed_to_you": []}))
        second = WitnessChecker(r.plain.repo, Store(), WitnessConfig(enabled=True, repair=False), answer).check(r.plain.base, changes)
        if second.status != "done":
            raise RuntimeError(f"the tests without guards were not run: {second.notes}")
        plain += [_pair(w.pair) for w in second.witnesses]
        lost = [{"pair": _pair(d.pair) if d.pair else None, "why": d.why} for d in second.dropped]
    return {"status": report.status, "flagged": [_pair(w.pair) for w in report.witnesses], "unguarded": plain, "named": named, "guards": guards,
            "lost_without_guards": lost, "wall": wall, "report": report.model_dump(mode="json")}  # fmt: skip


def arm_asked(order: list[int], prompt: Prompt | None, provider: Recorder) -> dict:
    """The same material, model, effort and room for the answer, and one more attempt if no answer comes, as in the product."""
    if prompt is None:
        return {"status": "not_checked", "flagged": [], "wall": 0.0}
    t0, reply = time.time(), None
    for _ in range(2):
        try:
            reply = provider.complete(Prompt(ASK, prompt.stable, prompt.text, ASK_SCHEMA, prompt.max_tokens))
            break
        except ProviderError as e:
            if not e.retry:
                break
    flagged, status = [], "not_checked"
    if reply and not reply.problem:
        with contextlib.suppress(ValueError, KeyError, TypeError):
            flagged = [p for c in json.loads(reply.text)["conflicts"] if (p := _number(order, c["first"], c["second"]))]
            status = "done"
    return {"status": status, "flagged": flagged, "wall": round(time.time() - t0, 2)}


def ask(split: str, repo: Unseen, streams: list[list[int]], ledger: Ledger, providers, path: Path) -> None:
    done = {(r["repo"], r["stream"], r["arm"]) for r in lines(path) if r["state"] == "answered"}
    for n, order in enumerate(streams):
        prompt = None
        for arm in ("witness", "asked"):
            if (repo.key, n, arm) in done:
                continue
            rec = Recorder(providers(repo.key, n, arm), ledger, f"w4:{split}:{arm}")
            if arm == "witness":
                got = arm_witness(repo, order, rec)
                prompt = rec.prompts[0] if rec.prompts else None
            else:
                got = arm_asked(order, prompt or prompt_of(repo, order)[0], rec)
            if rec.state == "refused":
                raise SystemExit(f"stopped by the ledger at {split} {repo.key} {n} {arm}; an incomplete split gets no mark")
            append(path, {"split": split, "repo": repo.key, "stream": n, "arm": arm, "state": rec.state, **got, "requests": rec.calls,
                          "source": source(), "date": time.strftime("%Y-%m-%dT%H:%M:%S")})  # fmt: skip
            print(f"{split} {repo.key:18} {n} {arm:8} {got['status']:11} {rec.state} flagged {len(got['flagged'])} requests {len(rec.calls)} "
                  f"usd {sum(c.get('usd', 0) for c in rec.calls):.5f}", flush=True)  # fmt: skip


# ------------------------------------------------------------------------------------------------ scoring

MAIN, SEEN, NAMED, ASKED = "witness, guards removed", "witness, as accepted", "pairs with a test, not run", "asked for pairs"
DETECTOR, LOUD, QUEUE, FULL = "detector", "detector, announced", "queue, existing tests", "queue, tests of both sides too"
ARMS = (MAIN, SEEN, NAMED, ASKED, DETECTOR, LOUD, QUEUE, FULL)


def judge(row: dict, answers: list[dict]) -> dict:
    """Everything about one repository as sets of pairs. A pair counts once: as found if it was flagged in the first stream
    that has it, as a false alarm if it was flagged in any."""
    labels = {tuple(c["pair"]): c["label"] for c in row["cases"]}
    conflicts, joint, existing, sides = set(), set(), set(), set()
    for t in row["truth"]:
        p = tuple(t["pair"])
        if t["existing"]:
            existing.add(p)
        if t["sides"]:
            sides.add(p)
        # a failing hidden test alone is a conflict or a joint requirement; ``validate`` has settled by execution which
        if t["existing"] or t["sides"] or labels.get(p) == "conflict":
            conflicts.add(p)
        else:
            joint.add(p)
    first: dict = {}
    for n, order in enumerate(row["streams"]):
        for p in study.pairs_of(order):
            first.setdefault(p, n)
    said: dict[str, dict[int, set]] = {a: defaultdict(set) for a in ARMS}
    for r in answers:
        for arm, k in ((MAIN, "unguarded"), (SEEN, "flagged"), (NAMED, "named")) if r["arm"] == "witness" else ((ASKED, "flagged"),):
            said[arm][r["stream"]] |= set(map(tuple, r[k]))
    risks = {(i, j): risk for i, j, risk in row["detector"]["found"]}
    fixed = {DETECTOR: set(risks), LOUD: {p for p, x in risks.items() if x >= (row["detector"]["announced_from"] or 0)}, QUEUE: existing, FULL: existing | sides}
    for arm, hits in fixed.items():
        for p in hits & first.keys():
            said[arm][first[p]].add(p)
    out = {"repo": row["repo"], "conflicts": conflicts, "labelled": {p for p, x in labels.items() if x == "conflict"} & conflicts, "joint": joint,
           "changes": sum(map(len, row["streams"])), "real": len({i for x in row["streams"] for i in x if row["changes"][i][1] == "real"}),
           "pairs": len(first), "arms": {}}  # fmt: skip
    for arm in ARMS:
        ever = set().union(*said[arm].values())
        out["arms"][arm] = {"found": {p for p in conflicts if p in said[arm][first[p]]}, "false": ever - conflicts - joint, "joint": ever & joint}
    return out


def _share(rows: list[dict], arm: str, of: str = "conflicts") -> float | None:
    n = sum(len(r[of]) for r in rows)
    return sum(len(r["arms"][arm]["found"] & r[of]) for r in rows) / n if n else None


def summary(judged: list[dict]) -> dict:
    out: dict = {k: sum(len(r[k]) for r in judged) for k in ("conflicts", "labelled", "joint")}
    out |= {k: sum(r[k] for r in judged) for k in ("changes", "real", "pairs")} | {"repositories": len(judged), "arms": {}}
    for arm in ARMS:
        found, false = (sum(len(r["arms"][arm][k]) for r in judged) for k in ("found", "false"))
        out["arms"][arm] = {
            "found": found, "recall": _share(judged, arm), "recall_interval": stats.bootstrap(judged, lambda rs, a=arm: _share(rs, a), 2000),
            "recall_exact": stats.clopper_pearson(found, out["conflicts"]), "recall_labelled": _share(judged, arm, "labelled"), "false": false,
            "false_interval": stats.bootstrap(judged, lambda rs, a=arm: sum(len(r["arms"][a]["false"]) for r in rs), 2000),
            "false_per_100_changes": 100 * false / out["changes"] if out["changes"] else None, "joint": sum(len(r["arms"][arm]["joint"]) for r in judged),
        }  # fmt: skip
    return out


def verdict(s: dict) -> dict:
    """The mark. False alarms are those of the tests as accepted, because that is what a user would see."""
    main, n = s["arms"][MAIN], s["conflicts"]
    if not n:
        return {"result": "no conflicting pair, nothing can be said"}
    low, high = stats.clopper_pearson(main["found"], n)
    parts = {"recall at least 0.60": 10 * main["found"] >= 6 * n, "at most 1 false alarm in all streams": s["arms"][SEEN]["false"] <= 1}
    met = all(parts.values())
    return {**parts, "result": "met" if met else "not met", "exact interval of the recall": [low, high],
            "may claim at least 60% on unseen code": met and low > 0.60}  # fmt: skip


def compare(judged: list[dict]) -> dict:
    """The check against arm 2, on all splits together. A benefit that is not shown is undecided; it is not equality."""
    s = summary(judged)
    main, seen, other, n = s["arms"][MAIN], s["arms"][SEEN], s["arms"][ASKED], s["conflicts"]
    if not n:
        return {"result": "no conflicting pair, nothing can be said"}
    parts = {"fewer false alarms than arm 2": seen["false"] < other["false"], "recall at most 0.10 below arm 2": 10 * (other["found"] - main["found"]) <= n}

    def less(rows: list[dict]) -> float | None:
        a, b = _share(rows, MAIN), _share(rows, ASKED)
        return None if a is None or b is None else a - b

    return {**parts, "result": "benefit shown" if all(parts.values()) else "no benefit shown (undecided)", "conflicts": n, "found": [main["found"], other["found"]],
            "false alarms": [seen["false"], other["false"]], "difference in recall, by repository": stats.bootstrap(judged, less, 2000)}  # fmt: skip


def score(split: str, prepared: Path, answered: Path) -> tuple[dict, list[dict]]:
    """The tables of one split, and its repositories one by one. Only ``blind`` has a mark, and only if nothing is missing."""
    rows, every = lines(prepared), lines(answered)
    answers = [r for r in every if r["state"] == "answered"]
    wanted = {(r["repo"], n, a) for r in rows for n in range(len(r["streams"])) for a in ("witness", "asked")}
    missing = wanted - {(r["repo"], r["stream"], r["arm"]) for r in answers}
    judged = [judge(row, [r for r in answers if r["repo"] == row["repo"]]) for row in rows]
    out = {"split": split, "missing": sorted(map(list, missing)), "all": summary(judged)}
    out["complete"] = bool(rows) and not missing
    decide = verdict if out["complete"] and split != "heldout" else lambda _: {"result": "no mark: held-out is reported beside blind" if out["complete"] else "no mark: incomplete"}
    out["mark"] = decide(out["all"])
    if apart := APART.get(split, set)() & {r["repo"] for r in judged}:
        kept = [r for r in judged if r["repo"] not in apart]
        out["without"] = {"left_out": sorted(apart), **summary(kept), "mark": decide(summary(kept))}
    out["money"] = {}
    for arm in ("witness", "asked"):
        calls = [c for r in every if r["arm"] == arm for c in r["requests"]]
        out["money"][arm] = {"requests": len(calls), "unanswered": sum("unanswered" in c for c in calls), **{k: sum(c.get(k, 0) for c in calls) for k in ("usd", "usd_uncached", "seconds")}}
    # For a person to read afterwards. The counts above do not change.
    name = {r["repo"]: [c[0] for c in r["changes"]] for r in rows}
    say = lambda r, p: {"repo": r["repo"], "pair": [name[r["repo"]][i] for i in p]}  # noqa: E731
    out["false_alarms"] = [{**say(r, p), "arm": arm} for r in judged for arm in ARMS[:4] for p in sorted(r["arms"][arm]["false"])]
    out["missed"] = [{**say(r, p), "had a test": p in r["arms"][NAMED]["found"], "found by asking": p in r["arms"][ASKED]["found"]}
                     for r in judged for p in sorted(r["conflicts"] - r["arms"][MAIN]["found"])]  # fmt: skip
    out["guards"] = [{"repo": r["repo"], "stream": r["stream"], **g} for r in answers if r["arm"] == "witness" for g in r["guards"]]
    return out, judged


def show(s: dict) -> None:
    def table(x: dict) -> None:
        print(f"{x['conflicts']} conflicting pairs ({x['labelled']} from cases), {x['joint']} joint requirements apart, {x['pairs']} pairs, "
              f"{x['changes']} changes ({x['real']} different ones from cases), {x['repositories']} repositories")  # fmt: skip
        for arm, a in x["arms"].items():
            by_repo, exact = ("-" if i is None else f"{i[0]:.2f} to {i[1]:.2f}" for i in (a["recall_interval"], a["recall_exact"]))
            print(f"  {arm:32} found {a['found']:3}  recall {'-' if a['recall'] is None else format(a['recall'], '.2f')} [by repository {by_repo}; exact {exact}]  false {a['false']}")

    print(f"\n== {s['split']}: {s['mark']['result']}\n  ", {k: v for k, v in s["mark"].items() if k != "result"})
    table(s["all"])
    if "without" in s:
        print(f"without {', '.join(s['without']['left_out'])}: {json.dumps(s['without']['mark'])}")
        table(s["without"])
    for k in ("missing", "money", "false_alarms", "missed", "guards"):
        print(k, json.dumps(s[k]))


# ------------------------------------------------------------------------------------------------ commands


def freeze(splits: list[str], jobs: int) -> None:
    from .agent import client

    book = OUT / "w4-budget.json"
    if not book.exists():
        book.write_text(json.dumps({"spent_before": Ledger().spent(), "cap": CAP}) + "\n")
    ledger = Ledger(cap=min(json.loads(book.read_text())["spent_before"] + CAP, STOP))
    api = AnthropicProvider(MODEL, EFFORT, client=client())
    for split in splits:
        if split == "blind":
            print("seal", cases.check_seal(), flush=True)
        prepare(split, jobs)
        rows = lines(OUT / f"w4-streams-{split}.jsonl")
        if {r["repo"] for r in rows} != set(load(split)):
            raise SystemExit("not every repository was prepared")
        if any(x["names"] for r in rows for x in r["leaks"]):
            raise SystemExit("a prompt shows the name of a case; nothing was sent")
        for row in study.intent_order(rows):
            with tempfile.TemporaryDirectory(prefix="bench-w4-") as t:
                ask(split, Unseen(load(split)[row["repo"]], Path(t).resolve()), row["streams"], ledger, lambda *_: api, OUT / f"w4-{split}.jsonl")
    report(splits)


def together(scored: list[tuple[dict, list[dict]]], needed: tuple[str, ...] = SEALED) -> dict:
    if {s["split"] for s, _ in scored if s["complete"]} != set(needed):
        return {"result": f"not judged: needs {' and '.join(needed)}, both complete" if len(needed) > 1 else "not judged: incomplete"}
    return compare([r for _, judged in scored for r in judged])


def report(splits: list[str], folder: Path = OUT) -> dict:
    scored = [score(s, folder / f"w4-streams-{s}.jsonl", folder / f"w4-{s}.jsonl") for s in splits]
    out = {"splits": [s for s, _ in scored], "against arm 2": together(scored)}
    (folder / "w4-score.json").write_text(json.dumps(out, indent=1) + "\n")
    for s in out["splits"]:
        show(s)
    print("\n== the check against arm 2, all splits together:", json.dumps(out["against arm 2"]))
    return out


def dry(top: Path) -> dict:
    """The streams of W3 with the answers recorded there. Arm 2 is scripted: the pairs that arm 1 named and a wrong one."""
    intent.keep_blind_closed()
    recorded = {r["repo"]: r for r in lines(OUT / "w3.jsonl")}
    outcome, ledger = study.outcomes(), Ledger(top / "ledger.json", 1.0)
    prepared, answered = top / "w4-streams-dry.jsonl", top / "w4-dry.jsonl"
    every = {**load("dev"), **load("dev2")}
    for number, old in enumerate(study.intent_order(lines(study.STREAMS))):
        key, order = old["repo"], recorded[old["repo"]]["order"]
        texts = [c["text"] for c in recorded[key]["requests"]]
        empty = {"reason": "", "use": "", "correct": "", "given": ""}
        named = [{"first": t["first"], "second": t["second"], **empty} for x in texts for t in json.loads(x)["tests"]]
        two = json.dumps({"conflicts": [*named, {"first": 1, "second": 2, **empty}], "addressed_to_you": []})
        with tempfile.TemporaryDirectory(prefix="bench-w4-") as t:
            r = Unseen(every[key], Path(t).resolve())
            if [[c.id, c.kind] for c in r.pool.changes] != old["changes"]:
                raise RuntimeError(f"{key}: not the changes of W3")
            brought, truth = {p for c in r.pool.changes for p in c.tests}, []
            for p in study.pairs_of(order):
                failed, hidden = outcome[key, frozenset(p)]
                if failed or hidden:
                    parts = {k: [x for x in failed if (x.split("::")[0] in brought) == (k == "sides")] for k in ("existing", "sides")}
                    truth.append({"pair": list(p), **parts, "hidden": hidden})
            if key not in {x["repo"] for x in lines(prepared)}:
                append(prepared, {"split": "dry", "repo": key, "changes": old["changes"], "streams": [order], "reworded": r.reworded,
                                  "cases": [{"id": c.id, "label": c.label, "pair": list(p)} for c, p in zip(r.cases, r.pairs, strict=True)],
                                  "truth": truth, "detector": detector_of(r, [order]), "leaks": [leaks(r, prompt_of(r, order)[0])]})  # fmt: skip

            def providers(_key, _n, arm, texts=texts, two=two, number=number):
                lost = [ProviderError("no answer (scripted)", retry=True)] if number == 0 else []
                return Scripted(*texts) if arm == "witness" else Scripted(*lost, two)

            ask("dry", r, [order], ledger, providers, answered)
    scored = [score("dry", prepared, answered)]
    show(scored[0][0])
    print("\n== against arm 2 (scripted, means nothing):", json.dumps(together(scored, ("dry",))))
    return scored[0][0]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=["freeze", "prepare", "score", "dry"])
    ap.add_argument("--split", nargs="+", choices=[*SEALED, "dev", "dev2"])
    ap.add_argument("--only", nargs="*", default=[], help="repositories, for prepare")
    ap.add_argument("--open-sealed", action="store_true", help="allows the held-out and the blind cases to be opened")
    ap.add_argument("--jobs", type=int, default=3)
    ap.add_argument("--out", type=Path, help="a folder for dry, or for prepare on development cases")
    args = ap.parse_args()
    splits = args.split or list(SEALED)
    if args.what == "dry":
        dry(args.out or Path(tempfile.mkdtemp(prefix="w4-dry-")))
    elif args.what == "score":
        report(splits)
    elif set(splits) & set(SEALED) and not args.open_sealed:
        ap.error("this opens sealed cases; it needs --open-sealed")
    elif args.what == "freeze":
        if set(splits) - set(SEALED):
            ap.error("the paid run is for the sealed cases only")
        freeze(splits, args.jobs)
    else:
        if "blind" not in splits:
            intent.keep_blind_closed()
        for s in splits:
            prepare(s, args.jobs, args.only, args.out or OUT)


if __name__ == "__main__":
    main()
