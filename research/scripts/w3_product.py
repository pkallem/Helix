"""Study W3: the product's own witness check, once, on the 13 development streams of 16 changes. See research/w-study.md.

  python research/scripts/w3_product.py dry|run|analyse

Run it with PYTHONPATH on the fixed copy of src. The key is found through HELIX_KEY_FILE by the benchmark's client.
"""
import hashlib
import json
import re
import sys
import tempfile
import time
from pathlib import Path

import helix
from helix.bench import witness as W
from helix.bench.budget import BudgetExceeded, Ledger, actual, worst_case
from helix.bench.intent import keep_blind_closed
from helix.core.store import Store
from helix.witness import AnthropicProvider, Change, ProviderError, Reply, Usage, WitnessChecker, WitnessConfig

CAP, STOP = 0.10, 3.60  # USD: this study; all live work together
RESULTS, MARK = W.OUT / "w3.jsonl", W.OUT / "w3-budget.json"
MODEL = "claude-haiku-5-5"


def source_hash() -> str:
    top = Path(helix.__file__).resolve().parents[1]
    names = sorted("./" + str(p.relative_to(top)) for p in top.rglob("*.py"))
    lines = "".join(f"{hashlib.sha256((top / n).read_bytes()).hexdigest()}  {n}\n" for n in names)
    return hashlib.sha256(lines.encode()).hexdigest()


def book() -> Ledger:
    if not MARK.exists():
        MARK.write_text(json.dumps({"spent_before": Ledger().spent(), "cap": CAP}) + "\n")
    return Ledger(cap=min(json.loads(MARK.read_text())["spent_before"] + CAP, STOP))


class Recorder:
    """The product's provider, with the common ledger around each request and everything kept."""

    def __init__(self, inner, ledger, repo: str):
        self.inner, self.ledger, self.repo, self.calls = inner, ledger, repo, []

    def complete(self, prompt):
        row = {"chars": len(prompt.system + prompt.stable + prompt.text), "stable": len(prompt.stable)}
        self.calls.append(row)
        try:
            rid = self.ledger.reserve(worst_case(MODEL, prompt.size, prompt.max_tokens), f"w3:{self.repo}")
        except BudgetExceeded as e:
            row["error"] = f"ledger: {e}"
            raise ProviderError("the ledger of the benchmark refused", billed=False) from None
        t0 = time.monotonic()
        try:
            reply = self.inner.complete(prompt)
        except ProviderError as e:
            row.update(error=str(e), billed=e.billed, seconds=round(time.monotonic() - t0, 2))
            if not e.billed:
                self.ledger.settle(rid, 0.0)
            raise
        u = reply.usage
        usage = {"input": u.input, "write": u.cache_write, "read": u.cache_read, "output": u.output}
        usd = actual(MODEL, usage)
        self.ledger.settle(rid, usd)
        row.update(usage=usage, usd=usd, usd_uncached=actual(MODEL, {"input": u.input + u.cache_write + u.cache_read, "write": 0, "read": 0, "output": u.output}),
                   seconds=round(time.monotonic() - t0, 2), problem=reply.problem, text=reply.text)  # fmt: skip
        return reply


class Scripted:
    def __init__(self):
        self.prompts = []

    def complete(self, prompt):
        self.prompts.append(prompt)
        return Reply('{"tests": [], "addressed_to_you": []}', Usage(prompt.size // 4, 0))


def title(task: str) -> str:
    """First sentence of the task, at most 70 characters, cut at a word. The cases have no titles that may be shown."""
    first = re.split(r"(?<=[.!?])\s", " ".join(task.split()), maxsplit=1)[0]
    return first if len(first) <= 70 else first[:70].rsplit(" ", 1)[0]


def go(live: bool) -> None:
    from helix.bench.agent import client

    keep_blind_closed()
    ledger, digest = book() if live else None, source_hash()
    print("source", digest, flush=True)
    done = {r["repo"] for r in W.lines(RESULTS) if r["report"]["status"] == "done"} if live and RESULTS.exists() else set()
    for row in W.intent_order(list(W.lines(W.STREAMS))):
        if row["repo"] in done:
            continue
        order = next(x["order"] for x in row["streams"] if x["size"] == 16)
        with tempfile.TemporaryDirectory(prefix="bench-w3-") as t:
            r = W.Repository(row["repo"], Path(t).resolve())
            changes = []
            for k in order:
                task = W.task_of(r.plain.pool.changes[k], r.tasks)
                changes.append(Change(f"c{k}", commit=r.plain.heads[k], title=title(task), task=task))
            scripted = Scripted()
            provider = Recorder(AnthropicProvider(MODEL, "low", client=client()), ledger, row["repo"]) if live else scripted
            t0 = time.time()
            report = WitnessChecker(r.plain.repo, Store(), WitnessConfig(enabled=True), provider).check(r.plain.base, changes)
            wall = round(time.time() - t0, 2)
            if not live:
                p = scripted.prompts[0] if scripted.prompts else None
                text = p.stable + p.text if p else ""
                names = {x for c in (r.plain.pool.changes[k] for k in order) for x in (c.id, c.id.rsplit("/", 1)[0])}
                print(f"{row['repo']:18} {report.status} chars {len(text)} asked {len(report.asked_pairs)} wall {wall}",
                      "worst", round(worst_case(MODEL, p.size, p.max_tokens), 4) if p else None, "names in prompt", [n for n in names if n in text],
                      "hidden", row["repo"] in text, "tests", re.findall(r"test_\w+\.py", text), report.notes, [(w.where, w.text) for w in report.warnings],
                      [(o.path, o.why) for o in report.omitted if o.why != "an existing test"], flush=True)  # fmt: skip
                if row["repo"] == "shopkit":
                    Path(tempfile.gettempdir(), "w3-prompt.txt").write_text(text)
                continue
            W.append(RESULTS, {"repo": row["repo"], "order": order, "wall": wall, "source": digest, "date": time.strftime("%Y-%m-%dT%H:%M:%S"),
                               "requests": provider.calls, "report": report.model_dump(mode="json")})  # fmt: skip
            print(f"{row['repo']:18} {report.status} witnesses {len(report.witnesses)} requests {len(provider.calls)} wall {wall} "
                  f"usd {sum(c.get('usd', 0) for c in provider.calls):.5f} total {ledger.spent():.4f} {report.notes}", flush=True)  # fmt: skip


def analyse() -> None:
    streams = {r["repo"]: r for r in W.lines(W.STREAMS)}
    total = {k: 0 for k in ("true", "found", "false", "back", "usd", "uncached", "wall", "model", "tests", "tests2", "requests", "errors")}
    for r in W.lines(RESULTS):
        requests = r["requests"]
        for c in requests:
            total["requests"] += 1
            total["errors"] += "error" in c
            total["usd"] += c.get("usd", 0)
            total["uncached"] += c.get("usd_uncached", 0)
            total["model"] += c.get("seconds", 0)
        total["wall"] += r["wall"]
        if r["report"]["status"] != "done":
            print(r["repo"], "NOT CHECKED", r["report"]["notes"])
            continue
        fact = W.truth(streams[r["repo"]])
        pair = lambda ids: tuple(sorted(int(x[1:]) for x in ids))  # noqa: E731
        named = streams[r["repo"]]["changes"]
        answers = [json.loads(c["text"])["tests"] for c in requests if c.get("text")]
        numbers = lambda t: tuple(sorted(r["order"][t[k] - 1] for k in ("first", "second")))  # noqa: E731
        first = {t["code"] for t in answers[0]}
        total["tests"] += len(answers[0])
        total["tests2"] += len(answers[1]) if len(answers) > 1 else 0
        wins: dict = {}
        for w in r["report"]["witnesses"]:
            wins.setdefault(pair(w["pair"]), []).append("first" if w["test"] in first else "repair")
        size16 = [p for p in W.pairs_of(r["order"])]
        print(f"\n{r['repo']}: tests {[len(a) for a in answers]}, pairs named {len({numbers(t) for a in answers for t in a})}, notes {r['report']['notes']}")
        for p in size16:
            asked = {numbers(t) for a in answers for t in a}
            drops = [d["why"] for d in r["report"]["dropped"] if d["pair"] and pair(d["pair"]) == p]
            if not (fact[p] or p in asked):
                continue
            hit = p in wins
            total["true"] += fact[p]
            total["found"] += bool(fact[p] and hit)
            total["false"] += bool(hit and not fact[p])
            total["back"] += bool(fact[p] and hit and "first" not in wins[p])
            print("  ", "CONFLICT" if fact[p] else "none    ", "FLAGGED" if hit else "-      ", [named[i] if isinstance(named, list) else i for i in p],
                  wins.get(p, ""), "NOT NAMED" if p not in asked else "", drops)  # fmt: skip
    print("\n", total)


if __name__ == "__main__":
    {"dry": lambda: go(False), "run": lambda: go(True), "analyse": analyse}[sys.argv[1]]()
