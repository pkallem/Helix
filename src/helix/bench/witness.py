"""Studies W1 and W2: does a model that writes witness tests need the static detector? Paid model calls.

Design, scoring and order were fixed in research/w-study.md before the scoring runs. Development cases only.

    python -m helix.bench.witness prepare          streams, detector findings, processor time; free
    HELIX_KEY_FILE=... python -m helix.bench.witness w1        judge and writer without a named pair
    HELIX_KEY_FILE=... python -m helix.bench.witness w2 --arms all_patches suspected per_landing every_pair
    python -m helix.bench.witness analyse          tables, free

The arms with a pair in W1 are the runs of the pilot (``intent.py``). Streams and outcomes of W2 come from ``queue.py``.
"""

from __future__ import annotations

import argparse
import builtins
import hashlib
import json
import keyword
import random
import re
import tempfile
import time
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace

from ..conflict.detector import ConflictDetector
from ..core.models import Transaction, TxState
from ..genome.linker import is_test_path
from ..workspace import Workspace, WorkspaceConfig
from . import intent, queue, stats
from .agent import EFFORT, MODEL, ProviderError, Usage, request
from .budget import BudgetExceeded, Ledger
from .cases import ROOT, git
from .clearing import suspicions
from .intent import APART, CODE_RULES, JUDGE, VERDICT, WRITER, append, lines, observe

OUT = ROOT / "results"
STREAMS, W1, W2, TRUTH, CHECKED = (OUT / f"{n}.jsonl" for n in ("w-streams", "w1", "w2", "w-truth", "w2-checked"))
CAP = 0.35  # USD for both studies
COMMON = {*keyword.kwlist, *dir(builtins), "self", "cls", "args", "kwargs"}  # names that say nothing about a common subject
CPU_HOUR = 0.05  # USD for one processor hour, a usual price of a rented virtual processor
SIZES = (16, 8)  # one stream of each per repository

# ---------------------------------------------------------------------------------------------------- prompts

_NAMED = "A static check suspects that the changes affect each other at the place named below. Many such suspicions turn out to be harmless."
_UNNAMED = "It is not known whether the changes affect each other. Most pairs of changes do not."


def _swap(text: str, *pairs: tuple[str, str]) -> str:
    for old, new in pairs:
        if text.count(old) != 1:
            raise ValueError(f"not exactly once in the prompt: {old}")
        text = text.replace(old, new)
    return text


JUDGE_0 = _swap(JUDGE, (_NAMED, _UNNAMED), ("Think of concrete uses of the code at the suspected place and", "Look for places where one change could affect the other, think of concrete uses of that code, and"))
WRITER_0 = _swap(WRITER, (_NAMED, _UNNAMED), ("Choose inputs for which the suspected effect would make a difference, and", "Look for the place where one change is most likely to affect the other, choose inputs for which that would make a difference, and"))

ALL_PATCHES = """Several developers changed the same Python repository at the same time, each for a task of their own and without knowing \
of the others. Each change is right on its own, and Git merged them without a textual conflict. It is not known which \
changes affect each other. Most pairs of changes do not.

You get every task, every change and the code of the merged program, which contains all changes.

There is a conflict between two changes if something that one of the two tasks asks for, or that worked before and that neither \
task meant to change, does not work with both changes because of the other one. It is no conflict that both changes touch the \
same place, that one makes a change its task asked for, or that the code could be nicer.

Go through the pairs of changes. For every pair that may be in conflict, write a test that settles the question for this pair. \
It will run on a program that contains these two changes and no others. It passes if the two are compatible and fails if they are in \
conflict. Choose inputs for which the effect would make a difference, and assert the results that are correct according to \
the two tasks and the behaviour that was there before. These need not be the results that the merged program gives. Leave out pairs \
that are compatible; the list may be empty.

Each test is a complete file of its own with one to three functions `test_1`, `test_2`, ... without arguments, which use plain `assert`.

""" + CODE_RULES

PER_LANDING = """A change is about to land on the main branch of a Python repository. Since its developer began, other changes, each for a \
task of its own, have landed there; its developer does not know them. Each change is right on its own, and Git merged them without a textual \
conflict. It is not known whether the new change and those that landed affect each other. Most pairs of changes do not.

You get the task and the code of the landing change, those of every landed change, and the code of the merged program, which contains all of them.

There is a conflict between two changes if something that one of the two tasks asks for, or that worked before and that neither \
task meant to change, does not work with both changes because of the other one. It is no conflict that both changes touch the \
same place, that one makes a change its task asked for, or that the code could be nicer.

Go through the landed changes. For every one that may be in conflict with the landing change, write a test that settles the question for these two. \
It will run on a program that contains these two changes and no others. It passes if the two are compatible and fails if they are in \
conflict. Choose inputs for which the effect would make a difference, and assert the results that are correct according to \
the two tasks and the behaviour that was there before. These need not be the results that the merged program gives. Leave out landed changes \
that are compatible; the list may be empty.

Each test is a complete file of its own with one to three functions `test_1`, `test_2`, ... without arguments, which use plain `assert`.

""" + CODE_RULES

_NUMBER, _STRING = {"type": "integer"}, {"type": "string"}
TESTS = intent._object(tests={"type": "array", "items": intent._object(first=_NUMBER, second=_NUMBER, idea=_STRING, code=_STRING)})
LANDED_TESTS = intent._object(tests={"type": "array", "items": intent._object(landed=_NUMBER, idea=_STRING, code=_STRING)})

# ------------------------------------------------------------------------------------------------- W1


class Unnamed:
    """The material of a case without the suspicion. Files are chosen by the patches alone."""

    def __init__(self, m: intent.Materials):
        self.repo, self.shas = m.repo, m.shas
        self.both = m.both[: m.both.index("<suspicion>")].rstrip()


def judge(ask: intent.Ask, m, system: str) -> dict:
    got = ask(system, m.both, VERDICT)
    return {"flag": bool(got) and got["verdict"] == "conflict", "outcome": got["verdict"] if got else "invalid", "raw": got}


def writer(ask: intent.Ask, m, system: str) -> dict:
    test = intent.written(ask, m, system, "test_")
    failed = [n for n, o in test["good"].items() if "error" in o]
    return {"flag": bool(failed), "outcome": "conflict" if failed else "compatible" if test["good"] else "invalid", "failed": failed, "probe": test}


W1_ARMS = {"judge_alone": lambda ask, m: judge(ask, m, JUDGE_0), "writer_alone": lambda ask, m: writer(ask, m, WRITER_0)}


def ledger() -> Ledger:
    mark = OUT / "w-budget.json"
    if not mark.exists():
        mark.write_text(json.dumps({"spent_before": Ledger().spent(), "cap": CAP}) + "\n")
    return Ledger(cap=json.loads(mark.read_text())["spent_before"] + CAP)


def stamp(usage: Usage, t0: float) -> dict:
    return {"usage": {**vars(usage), "tokens": usage.tokens}, "seconds": round(time.time() - t0, 1), "model": MODEL, "effort": EFFORT, "date": time.strftime("%Y-%m-%dT%H:%M:%S"),
            **intent.versions(), "witness": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()[:16]}


def run_w1(ids: list[str]) -> None:
    book, done = ledger(), {(r["case"], r["arm"]) for r in lines(W1)}
    cases = {c.id: c for c in intent.dev_cases(ids or None)}
    for fact in intent.in_order([f for f in lines(intent.FACTS) if f["case"] in cases]):
        todo = [a for a in W1_ARMS if (fact["case"], a) not in done]
        if not todo:
            continue
        with tempfile.TemporaryDirectory(prefix="bench-w1-") as t:
            m = Unnamed(intent.Materials(cases[fact["case"]], {"pairs": []}, Path(t).resolve() / "repo"))
            for arm in todo:
                usage, t0 = Usage(), time.time()
                got = W1_ARMS[arm](intent.asker(book, usage, f"w1-{arm}"), m)
                append(W1, {**{k: fact[k] for k in ("case", "split", "label", "repo", "suspected", "basis", "fingerprint")}, "arm": arm, **got, **stamp(usage, t0)})
                print(f"{fact['case']:26} {arm:13} {usage.usd:.5f} USD, {usage.requests} requests, total {book.spent():.4f}", flush=True)


# ------------------------------------------------------------------------------------------------- W2


def task_of(change: queue.Change, tasks: dict[str, str]) -> str:
    if change.kind == "real":
        return tasks[change.id]
    text = change.patch.decode()
    path = re.search(r"^\+\+\+ b/(\S+)", text, re.M)[1]
    name, factor = re.search(r"def (scale_\d+)", text)[1], re.search(r"v \* (\d+)", text)[1]
    out = f"Add a module `{path}` with `{name}(values)`, which returns the list of the values times {factor}."
    if again := re.search(r"def (again_\d+)", text):
        module, function = re.search(r"^\+from (\S+) import (\S+)", text, re.M).groups()
        out += f" Add `{again[1]}` to it, which passes its arguments on to `{function}` of `{module}` and returns the result."
    return out


class Repository:
    """The changes of one repository, with their tests for the truth and the detector, and without for the models."""

    def __init__(self, key: str, top: Path):
        self.key, self.pool = key, queue.pools([key])[key]
        self.tasks = {f"{c['id']}/{s}": c[f"task_{s}"] for k, c, _ in queue.dev_cases() if k == key for s in "ab"}
        plain = queue.pools([key])[key]
        plain.hidden = []
        for c in plain.changes:
            c.tests, c.patch = {}, c.patch.replace(b"Generated for the merge queue study.", b"Helpers for lists of numbers.")
        (top / "plain").mkdir()
        (top / "tested").mkdir()
        self.plain, self.tested = queue.Merger(plain, top / "plain"), queue.Merger(self.pool, top / "tested")

    @lru_cache(None)  # noqa: B019 - one object per repository and process
    def diff(self, i: int) -> tuple[str, set[str]]:
        return intent._diff(self.plain.repo, self.plain.base, self.plain.heads[i])

    def sha(self, s: frozenset[int]) -> str:
        commit = self.plain.commit(s)
        if commit is None:
            raise RuntimeError(f"{self.key}: {sorted(s)} does not merge")
        return commit

    def pair(self, i: int, j: int, fact: dict | None) -> SimpleNamespace:
        """The same material as for a case of W1. A is the change with the lower number."""
        a, b = sorted((i, j))
        merged = self.sha(frozenset((a, b)))
        wanted = self.diff(a)[1] | self.diff(b)[1] | {x.split("::")[0] for p in (fact or {}).get("pairs", []) for x in (p["changed"], *p["reader"])}
        parts = [f"<task_of_{n}>\n{task_of(self.plain.pool.changes[k], self.tasks)}\n</task_of_{n}>" for n, k in (("A", a), ("B", b))]
        parts += [f"<change_of_{n}>\n{self.diff(k)[0]}</change_of_{n}>" for n, k in (("A", a), ("B", b))]
        parts.append(f"<merged_program>\n{intent._code(intent._files(self.plain.repo, merged), wanted)}</merged_program>")
        if fact:
            parts.append(f"<suspicion>\n{intent.suspicion(fact)}\n</suspicion>")
        return SimpleNamespace(both="\n".join(parts), repo=self.plain.repo, shas={"merge": merged, "a": self.plain.heads[a], "b": self.plain.heads[b], "truth": merged})

    def _change(self, k: int) -> str:
        return f"<task>\n{task_of(self.plain.pool.changes[k], self.tasks)}\n</task>\n{self.diff(k)[0]}"

    def _program(self, changes: list[int]) -> str:
        files = intent._files(self.plain.repo, self.sha(frozenset(changes)))
        return f"<merged_program>\n{intent._code(files, set().union(*(self.diff(k)[1] for k in changes)))}</merged_program>"

    def everything(self, order: list[int]) -> str:
        return "\n".join([*(f"<change number=\"{n}\">\n{self._change(k)}</change>" for n, k in enumerate(order, 1)), self._program(order)])

    def landing(self, order: list[int], position: int) -> str:
        """The change at a position of the stream and everything that landed before it."""
        landed = [f"<landed_change number=\"{n}\">\n{self._change(k)}</landed_change>" for n, k in enumerate(order[:position], 1)]
        return "\n".join([f"<landing_change>\n{self._change(order[position])}</landing_change>", *landed, self._program(order[: position + 1])])

    def shares(self, i: int, j: int) -> bool:
        """The filter of arm (e): the two patches touch a common file or have a name in common.

        Names are those on changed lines and in the header of a hunk, where Git puts the enclosing definition."""
        def names(k: int) -> set[str]:
            text = "\n".join(x.split("@@", 2)[2] if x.startswith("@@") else x[1:] for x in self.diff(k)[0].splitlines()
                             if x.startswith(("@@", "+", "-")) and not x.startswith(("+++", "---")))
            return set(re.findall(r"[A-Za-z_]\w{2,}", text)) - COMMON

        return bool(self.diff(i)[1] & self.diff(j)[1] or names(i) & names(j))

    def suspects(self, pairs: list[tuple[int, int]]) -> dict:
        """The detector on all pairs, and the processor time for it, children included. Reading a source text again comes
        from memory; what the detector as built needs is measured on a sample of the pairs."""
        m, found = self.tested, {}
        used = sorted({i for p in pairs for i in p})
        with Workspace(m.repo, WorkspaceConfig()) as ws:
            t0 = queue._cpu()
            base = ws.engine.snapshot(m.base)
            seconds = {"base": queue._cpu() - t0, "changes": {}}
            snaps = {}
            for i in used:
                t0 = queue._cpu()
                snaps[i] = ws.engine.snapshot(m.heads[i])
                seconds["changes"][i] = round(queue._cpu() - t0, 4)
            changed = {i: [c.symbol_id for c in ws.engine.diff(base, snaps[i]).changes if "::" in c.symbol_id and not is_test_path(c.symbol_id.split("::")[0])] for i in used}

            def txs(i: int, j: int):
                return [Transaction(id=f"tx_{n}", agent_id=n, title=task_of(self.pool.changes[k], self.tasks)[:80], base_commit=m.base, head_commit=m.heads[k], created_at=x, state=TxState.PROPOSED)
                        for x, (n, k) in enumerate((("a", i), ("b", j)))]

            timed = []
            for i, j in random.Random(self.key).sample(pairs, min(10, len(pairs))):
                a, b = txs(i, j)
                t0 = queue._cpu()
                ConflictDetector(ws.engine, ws.store, None).detect(a, b, {m.base: base, a.id: snaps[i], b.id: snaps[j]})
                timed.append(queue._cpu() - t0)
            seconds["pair_as_built"] = round(sum(timed) / len(timed), 4)
            ws.engine.git.show = lru_cache(None)(ws.engine.git.show)
            t0 = queue._cpu()
            for i, j in pairs:
                a, b = txs(i, j)
                hits, known, _ = suspicions(ws, a, b, {m.base: base, a.id: snaps[i], b.id: snaps[j]})
                if hits:
                    says = intent.named(hits, known, {"a": changed[i], "b": changed[j]})
                    says = says or [{"changed": x, "reader": changed[j][:6] or ["(data files)"], "writer": "a", "known": False} for x in hits[0].symbols[:1]]
                    found[f"{i},{j}"] = {"pairs": says, "risk": max(c.risk for c in hits)}
            seconds["pair_cached"] = round((queue._cpu() - t0) / len(pairs), 4)
        return {"found": found, "seconds": seconds}


def execute_sets(pool: queue.Pool, m: queue.Merger, sets: list[frozenset[int]]) -> None:
    """Runs the full suite of sets of changes that neither ``queue.py`` nor we have run yet, and stores the outcomes."""
    have, hidden = outcomes(), {p for _, p, _ in pool.hidden}
    todo = [x for x in dict.fromkeys(sets) if (pool.key, x) not in have]
    for k in range(0, len(todo), 24):
        for x, r in zip(todo[k : k + 24], queue.run_trees(m, todo[k : k + 24]), strict=True):
            failed = sorted(t for t, state in r["state"].items() if state == "failed")
            append(TRUTH, {"repo": pool.key, "set": sorted(x), "failed": [t for t in failed if t.split("::")[0] not in hidden], "hidden": [t for t in failed if t.split("::")[0] in hidden]})


def prepare(only: list[str]) -> None:
    done = {r["repo"] for r in lines(STREAMS)}
    for key in sorted({k for k, _, _ in queue.dev_cases()}):
        if key in done or only and key not in only:
            continue
        with tempfile.TemporaryDirectory(prefix="bench-w2-") as t:
            r = Repository(key, Path(t).resolve())
            n = len(r.pool.changes)
            textual = {frozenset((i, j)) for j in range(n) for i in range(j) if r.tested.touched[i] & r.tested.touched[j] and r.tested.listing(frozenset((i, j))) is None}
            real = [i for i, c in enumerate(r.pool.changes) if c.kind == "real"]
            execute_sets(r.pool, r.tested, [x for j in real for i in real if i < j and (x := frozenset((i, j))) not in textual])
            have, streams = outcomes(), []
            for size in SIZES:  # the first stream in which two real changes conflict, else the first
                every = queue.streams(r.pool, SimpleNamespace(textual=textual), size)
                bad = [x for x in every if any(any(have.get((key, frozenset(p)), ())) for p in pairs_of(x.order))]
                streams.append({"size": size, "number": (bad or every)[0].number, "order": (bad or every)[0].order, "with_conflict": len(bad)})
            pairs = sorted({p for x in streams for p in pairs_of(x["order"])})
            row = {"repo": key, "changes": [[c.id, c.kind] for c in r.pool.changes], "streams": streams, **r.suspects(pairs), "shares": [p for p in pairs if r.shares(*p)],
                   "characters": {"all": [len(r.everything(x["order"])) for x in streams], "landing": [sum(len(r.landing(x["order"], k)) for k in range(1, x["size"])) for x in streams]}, "harness": intent.versions()}
            append(STREAMS, row)
            print(key, "suspected", len(row["found"]), "sharing", len(row["shares"]), "of", len(pairs), "streams with a conflict", [x["with_conflict"] for x in streams], {k: v for k, v in row["seconds"].items() if k != "changes"}, row["characters"], flush=True)
            execute_sets(r.pool, r.tested, [*map(frozenset, pairs), *(frozenset(x["order"]) for x in streams)])
            print(key, "outcomes complete", flush=True)


def several(book: Ledger, usage: Usage, r: Repository, what: str, system: str, text: str, schema: dict, pair_of) -> dict:
    """One prompt that yields a test per suspicious pair; faulty tests are sent back once, as for the writer of a single pair."""

    def ask(user: str) -> list[dict] | None:
        for _ in range(2):
            a = request(book, usage, what, model=MODEL, max_tokens=16000, system=system, messages=[{"role": "user", "content": user}],
                        output_config={"effort": EFFORT, "format": {"type": "json_schema", "schema": schema}})
            if a.stop_reason == "end_turn":
                try:
                    return json.loads("".join(b.text for b in a.content if b.type == "text"))["tests"]
                except ValueError:
                    pass
        return None

    def run(tests: list[dict]) -> list[dict]:
        out = []
        for x in tests:
            if pair := pair_of(x):
                good, bad = observe(r.plain.repo, r.sha(frozenset(pair)), x["code"], "test_")
                out.append({**x, "pair": sorted(pair), "good": good, "bad": bad})
        return out

    first = ask(text)
    if first is None:
        return {"tests": [], "invalid": True}
    tests = run(first)
    if faulty := [x for x in tests if x["bad"]]:
        again = ask(text + "\n<your_faulty_tests>\n" + "\n".join(json.dumps({k: v for k, v in x.items() if k not in ("pair", "good", "bad")} | {"problems": x["bad"]}, indent=1) for x in faulty)
                    + "\n</your_faulty_tests>\nThese tests are themselves at fault as listed. Return only these tests, written again without these problems.")
        for x in run(again or []):
            for k, y in enumerate(tests):
                if y["pair"] == x["pair"] and y["bad"] and x["good"]:
                    tests[k] = {**x, "attempts": 2}
                    break
    for x in tests:
        x["failed"] = [n for n, o in x["good"].items() if "error" in o]
    return {"tests": tests, "invalid": False}


def all_patches(book: Ledger, usage: Usage, r: Repository, order: list[int]) -> dict:
    def pair_of(x: dict) -> tuple[int, int] | None:
        a, b = x["first"], x["second"]
        return (order[a - 1], order[b - 1]) if a != b and 1 <= min(a, b) and max(a, b) <= len(order) else None

    return several(book, usage, r, "w2-all", ALL_PATCHES, r.everything(order), TESTS, pair_of)


def per_landing(book: Ledger, usage: Usage, r: Repository, order: list[int], position: int) -> dict:
    return several(book, usage, r, "w2-landing", PER_LANDING, r.landing(order, position), LANDED_TESTS,
                   lambda x: (order[x["landed"] - 1], order[position]) if 1 <= x["landed"] <= position else None)


def run_w2(arms: list[str], only: list[str], sizes: list[int], chosen: dict[str, list[tuple[int, int]]]) -> None:
    """``suspected`` and ``every_pair`` are stored per pair: the answer does not depend on the rest of the stream."""
    book = ledger()
    done = {(r["repo"], r["arm"], tuple(r["key"])) for r in lines(W2)}
    for row in intent_order(lines(STREAMS)):
        if only and row["repo"] not in only:
            continue
        streams = {x["size"]: x["order"] for x in row["streams"] if x["size"] in sizes}
        inside = {p for order in streams.values() for p in pairs_of(order)}
        with tempfile.TemporaryDirectory(prefix="bench-w2-") as t:
            r = None
            for arm in arms:
                keys = {"all_patches": [(n, 0) for n in streams], "per_landing": [(n, k) for n in streams for k in range(1, n)],
                        "suspected": [p for k in row["found"] if (p := tuple(map(int, k.split(",")))) in inside], "every_pair": chosen.get(row["repo"], [])}[arm]
                for key in keys:
                    if (row["repo"], arm, key) in done:
                        continue
                    r = r or Repository(row["repo"], Path(t).resolve())
                    usage, t0 = Usage(), time.time()
                    if arm == "all_patches":
                        got = all_patches(book, usage, r, streams[key[0]])
                    elif arm == "per_landing":
                        got = per_landing(book, usage, r, streams[key[0]], key[1])
                    else:
                        fact = row["found"][f"{key[0]},{key[1]}"] if arm == "suspected" else None
                        got = writer(intent.asker(book, usage, f"w2-{arm}"), r.pair(*key, fact), WRITER if fact else WRITER_0)
                    append(W2, {"repo": row["repo"], "arm": arm, "key": key, **got, **stamp(usage, t0)})
                    print(f"{row['repo']:18} {arm:11} {key} {usage.usd:.5f} USD, {usage.requests} requests, total {book.spent():.4f}", flush=True)


def intent_order(rows: list[dict]) -> list[dict]:
    rows = sorted(rows, key=lambda r: r["repo"])
    random.Random(stats.SEED).shuffle(rows)
    return rows

# --------------------------------------------------------------------------------------------- truth and sample


def pairs_of(order: list[int]) -> list[tuple[int, int]]:
    return sorted({tuple(sorted((i, j))) for x, j in enumerate(order) for i in order[:x]})


def outcomes() -> dict[tuple[str, frozenset[int]], tuple[list[str], list[str]]]:
    """Executed sets of changes: failing tests, failing hidden tests."""
    return {(r["repo"], frozenset(r["set"])): (r["failed"], r["hidden"]) for f in (TRUTH, OUT / "queue-truth.jsonl") for r in lines(f)}


def truth(row: dict) -> dict[tuple[int, int], bool]:
    have = outcomes()
    return {p: any(have[row["repo"], frozenset(p)]) for x in row["streams"] for p in pairs_of(x["order"])}


STRATA = ("shares", "shares nothing")


def stratum(row: dict, pair: tuple[int, int]) -> str:
    return STRATA[list(pair) not in row["shares"]]


def sample(size: int) -> dict[str, list[tuple[int, int]]]:
    """Pairs of size 16 for arms (a) and (e): every true conflict, and a seeded sample of the others, half from each stratum."""
    out: dict[str, list] = defaultdict(list)
    pools: dict[str, list] = defaultdict(list)
    for row in sorted(lines(STREAMS), key=lambda r: r["repo"]):
        outcome = truth(row)
        for p in pairs_of(next(x["order"] for x in row["streams"] if x["size"] == 16)):
            if outcome[p]:
                out[row["repo"]].append(p)
            else:
                pools[stratum(row, p)].append((row["repo"], p))
    for name, every in pools.items():
        random.Random(f"{stats.SEED}:{name}").shuffle(every)
        for repo, p in every[: size // 2]:
            out[repo].append(p)
    return out


def check(only: list[str]) -> None:
    """Runs every failing test of W2 on each change alone and, where the case has one, on the reconciled pair."""
    done = {(r["repo"], r["arm"], tuple(r["key"]), r["n"]) for r in lines(CHECKED)}
    todo: dict[str, list] = defaultdict(list)
    for r in lines(W2):
        for n, (pair, failed, code) in enumerate(flagged(r)):
            if (r["repo"], r["arm"], tuple(r["key"]), n) not in done and (not only or r["repo"] in only):
                todo[r["repo"]].append((r, n, pair, failed, code))
    for key, jobs in todo.items():
        with tempfile.TemporaryDirectory(prefix="bench-w2-") as t:
            repo, fixed = Repository(key, Path(t).resolve()), {}
            for k, c, d in queue.dev_cases():
                # a change that two cases share is in the pool once, under the name of the first, so it is found by content
                sides = [next((i for i, x in enumerate(repo.pool.changes) if x.patch == (d / f"{y}.patch").read_bytes()), None) for y in "ab"]
                if k == key and c["label"] == "conflict" and None not in sides:
                    pair = tuple(sorted(sides))
                    git(repo.plain.repo, "checkout", "-q", "--detach", repo.sha(frozenset(pair)))
                    git(repo.plain.repo, "apply", "--index", "--whitespace=nowarn", "-", input=(d / "reconcile.patch").read_bytes())
                    fixed[pair] = queue.commit_all(repo.plain.repo, "reconcile")
            for r, n, pair, failed, code in jobs:
                places = {"first": repo.plain.heads[pair[0]], "second": repo.plain.heads[pair[1]], **({"reconciled": fixed[pair]} if pair in fixed else {})}
                got = {w: {f: "passes" if "value" in o else "fails" if not o.get("own") or o.get("assertion") else "cannot run" for f, o in intent.execute(repo.plain.repo, sha, code, "test_").items()} for w, sha in places.items()}
                append(CHECKED, {"repo": key, "arm": r["arm"], "key": r["key"], "n": n, "pair": pair, "failed": failed, "elsewhere": got})


def flagged(r: dict) -> list[tuple[tuple[int, int], list[str], str]]:
    """(pair, failing functions, code) of a row of W2."""
    if "tests" in r:
        return [(tuple(x["pair"]), x["failed"], x["code"]) for x in r["tests"] if x["failed"]]
    return [(tuple(r["key"]), r["failed"], r["probe"]["code"])] if r["flag"] else []


# ----------------------------------------------------------------------------------------------- the analysis


def w1_rows() -> dict[str, list[dict]]:
    facts = {f["case"]: f for f in lines(intent.FACTS)}
    out: dict[str, list[dict]] = defaultdict(list)
    for r in lines(W1):
        out[r["arm"]].append(r)
    for r in lines(intent.ROWS):
        if r["arm"] in ("judge", "writer") and r["sample"] == 1:
            out[f"{r['arm']}_hand"].append(r)
            if not facts[r["case"]]["suspected"]:
                r = {**r, "flag": False, "outcome": "not suspected", "usage": {"usd": 0.0, "tokens": 0}}
            out[f"{r['arm']}_detector"].append(r)
    out["detector"] = [{**r, "flag": r["suspected"], "outcome": "suspected" if r["suspected"] else "not suspected", "usage": {"usd": 0.0, "tokens": 0}} for r in out["judge_hand"]]
    return out


def analyse_w1() -> None:
    by = {a: [r for r in rs if r["case"] not in APART] for a, rs in w1_rows().items()}
    print("W1, 21 conflicts and 22 controls")
    for a, rs in by.items():
        s = intent.summary(rs)
        print(f"  {a:16} n {len(rs)} bal {intent._pct(s['balanced'], 3)} ci {s['ci'] and [round(x, 2) for x in s['ci']]} recall {s['recall']} fa {s['false_alarms']} twins {s['twins']} invalid {s['invalid']} "
              f"usd {s['usd']:.5f} tokens {s['tokens']:.0f} wrong: {sorted(r['case'] for r in rs if r['flag'] != (r['label'] == 'conflict'))}")
    for x, y in (("judge_alone", "judge_detector"), ("writer_alone", "writer_detector"), ("writer_alone", "judge_alone")):
        d, ci = intent.difference(by[x], by[y])
        print(f"  {x} - {y}: {d:.3f} {[round(v, 2) for v in ci]}")
    for a in ("writer_alone", "writer_hand"):
        print("  right reason,", a, intent.right_reason(by[a]))
    print("  apart:", [(a, r["flag"]) for a, rs in w1_rows().items() for r in rs if r["case"] in APART])


def per_stream() -> list[dict]:
    """One row per stream and arm: conflicts, those found, false alarms, cost. Arm (a) is scaled up from its sample."""
    rows = {(r["repo"], r["arm"], tuple(r["key"])): r for r in lines(W2)}
    streams = lines(STREAMS)
    true = {row["repo"]: truth(row) for row in streams}
    rest: dict[str, list[dict]] = defaultdict(list)  # stratum -> answers of arm (a) on pairs without a conflict
    for row in streams:
        for (repo, arm, key), r in rows.items():
            if repo == row["repo"] and arm == "every_pair" and not true[repo][key]:
                rest[stratum(row, key)].append(r)

    def mean(name: str, f) -> float:
        return sum(map(f, rest[name])) / len(rest[name]) if rest[name] else float("nan")

    each = {n: {"false": mean(n, lambda r: r["flag"]), "usd": mean(n, lambda r: r["usage"]["usd"]), "tokens": mean(n, lambda r: r["usage"]["tokens"])} for n in STRATA}
    out = []
    for row in streams:
        for s in row["streams"]:
            repo, size, pairs = row["repo"], s["size"], pairs_of(s["order"])
            bad = {p for p in pairs if true[repo][p]}
            about = {"repo": repo, "size": size, "number": s["number"], "conflicts": len(bad)}
            seconds = row["seconds"]["base"] + sum(row["seconds"]["changes"][str(i)] for i in s["order"])
            cpu = {"cpu": seconds + row["seconds"]["pair_as_built"] * len(pairs), "cpu_cached": seconds + row["seconds"]["pair_cached"] * len(pairs)}
            if b := rows.get((repo, "all_patches", (size, 0))):
                hits, said = {p for p, _, _ in flagged(b)}, {tuple(x["pair"]) for x in b["tests"]}
                more = {"usd": b["usage"]["usd"], "tokens": b["usage"]["tokens"], "calls": b["usage"]["requests"]}
                out.append({**about, "arm": "b all patches", "found": len(hits & bad), "false": len(hits - bad), **more, "missed": sorted(bad - hits)})
                out.append({**about, "arm": "b named, no test", "found": len(said & bad), "false": len(said - bad), **more, "missed": sorted(bad - said)})
            asked = [p for p in pairs if f"{p[0]},{p[1]}" in row["found"]]
            out.append({**about, "arm": "detector", "found": len(set(asked) & bad), "false": len(set(asked) - bad), "usd": cpu["cpu"] / 3600 * CPU_HOUR, "tokens": 0, "calls": 0, "missed": sorted(bad - set(asked)), **cpu})
            got = [rows.get((repo, "suspected", p)) for p in asked]
            if None not in got:
                hits = {p for p, r in zip(asked, got, strict=True) if r["flag"]}
                out.append({**about, "arm": "c suspected", "found": len(hits & bad), "false": len(hits - bad), "usd": sum(r["usage"]["usd"] for r in got) + cpu["cpu"] / 3600 * CPU_HOUR, "model_usd": sum(r["usage"]["usd"] for r in got),
                            "tokens": sum(r["usage"]["tokens"] for r in got), "calls": len(got), "missed": sorted(bad - hits), **cpu})
            got = [rows.get((repo, "per_landing", (size, k))) for k in range(1, size)]
            if None not in got:
                hits = {p for r in got for p, _, _ in flagged(r)}
                out.append({**about, "arm": "d per landing", "found": len(hits & bad), "false": len(hits - bad), "usd": sum(r["usage"]["usd"] for r in got), "tokens": sum(r["usage"]["tokens"] for r in got),
                            "calls": len(got), "missed": sorted(bad - hits)})
            got = {p: rows.get((repo, "every_pair", p)) for p in bad}
            if None not in got.values() and all(rest[n] for n in STRATA):
                for arm, inside in (("a every pair", pairs), ("e shared name", [p for p in pairs if stratum(row, p) == "shares"])):
                    hits, fine = {p for p in inside if p in bad and got[p]["flag"]}, [stratum(row, p) for p in inside if p not in bad]
                    out.append({**about, "arm": arm, "found": len(hits), "missed": sorted(bad - hits), "calls": len(inside),
                                **{k: sum(each[n][k] for n in fine) + (0 if k == "false" else sum(got[p]["usage"][k] for p in inside if p in bad)) for k in ("false", "usd", "tokens")}})
    return out


def analyse_w2() -> None:
    rows = per_stream()
    for size in (16, 8):
        for title, keep in (("all streams", lambda r: True), ("streams with a conflict", lambda r: r["conflicts"])):
            print(f"\nW2, {size} changes, {title}")
            for arm in dict.fromkeys(r["arm"] for r in rows):
                rs = [r for r in rows if r["arm"] == arm and r["size"] == size and keep(r)]
                if not rs:
                    continue

                def recall(x):
                    n = sum(r["conflicts"] for r in x)
                    return sum(r["found"] for r in x) / n if n else None

                def mean(k):
                    return lambda x: sum(r[k] for r in x) / len(x)

                ci = {k: stats.cluster_bootstrap(rs, lambda r: r["repo"], f, 2000) for k, f in (("recall", recall), ("false", mean("false")), ("usd", mean("usd")))}
                print(f"  {arm:17} streams {len(rs)} recall {sum(r['found'] for r in rs)}/{sum(r['conflicts'] for r in rs)} = {recall(rs) or 0:.2f} {[round(v, 2) for v in ci['recall'] or ()]} false/stream {mean('false')(rs):.2f} "
                      f"{[round(v, 2) for v in ci['false']]} usd/stream {mean('usd')(rs):.5f} {[round(v, 5) for v in ci['usd']]} tokens {mean('tokens')(rs):.0f} calls {mean('calls')(rs):.1f}"
                      + (f" cpu {mean('cpu')(rs):.0f}s cached {mean('cpu_cached')(rs):.1f}s" if "cpu" in rs[0] else "") + (f" model usd {mean('model_usd')(rs):.5f}" if "model_usd" in rs[0] else ""))
    names = {r["repo"]: [c[0] for c in r["changes"]] for r in lines(STREAMS)}
    print("\nmissed:")
    for r in rows:
        if r["missed"] and r["size"] == 16:
            print("  ", r["arm"], r["repo"], r["number"], [[names[r["repo"]][i] for i in p] for p in r["missed"]])
    have = outcomes()
    print("\nfailures of whole streams that no pair explains:")
    for row in lines(STREAMS):
        for s in row["streams"]:
            whole = have.get((row["repo"], frozenset(s["order"])))
            if whole:
                pairwise = {t for p in pairs_of(s["order"]) for k in (0, 1) for t in have[row["repo"], frozenset(p)][k]}
                if left := {t for k in (0, 1) for t in whole[k]} - pairwise:
                    print("  ", row["repo"], s["size"], s["number"], sorted(left))


def main() -> None:
    intent.keep_blind_closed()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=["prepare", "w1", "w2", "check", "analyse"])
    ap.add_argument("--only", nargs="*", default=[], help="cases for w1, repositories otherwise")
    ap.add_argument("--arms", nargs="+", choices=["all_patches", "suspected", "per_landing", "every_pair"], default=["all_patches", "suspected", "per_landing"])
    ap.add_argument("--sizes", nargs="+", type=int, choices=SIZES, default=[16])
    ap.add_argument("--sample", type=int, default=0, help="pairs without a conflict for the arm every_pair")
    args = ap.parse_args()
    try:
        if args.what == "prepare":
            prepare(args.only)
        elif args.what == "check":
            check(args.only)
        elif args.what == "analyse":
            analyse_w1()
            analyse_w2()
        elif args.what == "w1":
            run_w1(args.only)
        else:
            run_w2(args.arms, args.only, args.sizes, sample(args.sample) if "every_pair" in args.arms else {})
    except (BudgetExceeded, ProviderError) as e:
        raise SystemExit(f"stopped: {type(e).__name__}: {e}") from None


if __name__ == "__main__":
    main()
