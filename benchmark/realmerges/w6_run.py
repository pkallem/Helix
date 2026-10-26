"""Study W6: a positive control for W5. Rules: docs/RESEARCH_AGENDA.md, W6. The conflicts come from the tool in w6.py.

    python -m realmerges.w6_run dry [--only natural planted twin]     a scripted provider; free
    HELIX_KEY_FILE=... python -m realmerges.w6_run run --paid     both arms on every item, resumable; PAID
    python -m realmerges.w6_run score                                  tables, from stored results; free

It uses the fixed copy of src and the runner of W5. Notes and hidden tests never enter a prompt; ``dry`` and ``run`` check it.
"""

from __future__ import annotations

import argparse
import json
import random
import re
from collections import defaultdict

from helix.bench.budget import Ledger
from helix.bench.witness_unseen import Recorder, Scripted as Fixed, arm_asked
from helix.core.gitio import Git
from helix.verify.sandbox import Sandbox
from helix.verify.trees import Trees
from helix.witness import AnthropicProvider, WitnessConfig, rules

from . import w5, w6
from .common import CACHE, DATA, load
from .report import exact

CAP, STOP = 0.40, 3.60  # USD: this study; all live work together
OUT = DATA / "w6-run"  # apart from the folder in which the conflicts are planted
MARK, RESULTS = OUT / "budget.json", OUT / "results.jsonl"
CLAIM = {"first": 1, "second": 2, "reason": "r", "use": "u", "correct": "c", "given": "g"}


def words(m: dict, side: str, subject: str, rng: random.Random) -> dict[str, str]:
    """Title and task of a side with a planted edit. The edit's subject gets a random place among the side's subjects. At the
    end it would always be the title, and every prompt would say where to look."""
    rows = w5.subjects(Git(w5.place(m)[0]), m["base"], m[side])[::-1]  # oldest first
    rows.insert(rng.randint(0, len(rows)), (subject.strip(), False))
    newest = next((t for t, merge in reversed(rows) if not (merge and t.startswith("Merge"))), rows[-1][0])
    return {"title": f"{len(rows)} commits, the newest: {newest}", "task": "\n".join(f"- {t}" for t, _ in rows)}


def planted(m: dict, twin: bool) -> dict:
    d, kind = w6.folder(m["id"], twin), "twin" if twin else "planted"
    x = w6.Merge(m)
    try:
        heads = {s: x.patched(s, (d / f"{s}.patch").read_text()) for s in "ab"}
        tree, clash = x.trees.merge(heads["a"], heads["b"])
        assert not clash
    finally:
        x.close()
    rng, subjects = random.Random(f"w6:{m['id']}"), json.loads((d / "subjects.json").read_text())  # a twin gets the places of its planted pair
    return {"project": m["project"], "sha": f"{kind}/{m['id']}", "kind": kind, "base": m["base"], **heads, "merged_tree": tree, "before": m["merged_tree"],
            "real": {s: m[s] for s in "ab"}, "words": {s: words(m, s, subjects[s], rng) for s in "ab"}}  # fmt: skip


def natural() -> list[dict]:
    out = [r for r in load("merges") if r["class"] == "interference"]
    return [{**{k: r[k] for k in ("project", "base", "a", "b", "merged_tree")}, "sha": f"natural/{r['sha'][:12]}", "kind": "natural"} for r in out]


def items(kinds: list[str]) -> list[dict]:
    """In random order, so that a stop by the cap hits all kinds alike."""
    out = natural() if "natural" in kinds else []
    for m in w6.merges():
        for twin in (False, True):
            if ("twin" if twin else "planted") in kinds and w6.valid(m["id"], twin):
                out.append(planted(m, twin))
    out.sort(key=lambda m: m["sha"])
    random.Random(1).shuffle(out)
    return out


def leaked(m: dict, text: str) -> list[str]:
    """Lines of the notes and hidden tests in a prompt, unless the program has the same line."""
    if m["kind"] == "natural":
        return []
    d = w6.folder(m["sha"].split("/")[1], m["kind"] == "twin")
    hidden = {x.strip() for f in ("note.md", "test_a.py", "test_b.py") for x in (d / f).read_text().splitlines() if len(x.strip()) > 25}
    found = [x for x in hidden if x in text]
    if not found:
        return []
    trees = Trees(w5.place(m)[0])
    try:
        program = b"\n".join(trees.blobs(list(trees.files(trees.commit(m["merged_tree"])).values())).values())
    finally:
        trees.close()
    return [x for x in found if x.encode() not in program]


def seen(m: dict, text: str) -> dict[str, bool]:
    """For each side, whether the prompt has every line that the planted patch adds or removes."""
    out = {}
    for s in "ab":
        patch = (w6.folder(m["sha"].split("/")[1], m["kind"] == "twin") / f"{s}.patch").read_text()
        lines = [x[1:] for x in patch.splitlines() if x.startswith("+") and not x.startswith("+++ ") and x[1:].strip()]
        lines = lines or [x[1:] for x in patch.splitlines() if x.startswith("-") and not x.startswith("--- ") and x[1:].strip()]
        out[s] = all(x in text for x in lines)
    return out


def names(m: dict) -> dict[str, list[str]]:
    """For each side, the functions, classes and module names that the planted edit changes or adds (last part of the name)."""
    git, out = Git(w5.place(m)[0]), {}
    for s in "ab":
        found = {n.split(".")[-1] for v in w5.touched(git, m["real"][s], m[s]).values() for n in v}
        patch = (w6.folder(m["sha"].split("/")[1], m["kind"] == "twin") / f"{s}.patch").read_text()
        for x in patch.splitlines():
            if hit := re.match(r"[+-]([A-Za-z_]\w*)\s*(?::[^=]+)?=[^=]", x):
                found.add(hit[1])
        out[s] = sorted(found - {"(module level)"})
    return out


def mentions(claim: dict, wanted: dict[str, list[str]]) -> dict[str, list[str]]:
    text = " ".join(str(claim[k]) for k in ("reason", "use", "correct", "given"))
    return {s: [n for n in v if re.search(rf"(?<!\w){re.escape(n)}(?!\w)", text)] for s, v in wanted.items()}


def prompts(chosen: list[dict]) -> dict[str, dict]:
    """The material of every item, made without a model, and refused if anything hidden is in it."""
    out = {}
    for m in chosen:
        p = w5.first_prompt(m)
        text = (p.stable + p.text) if p else ""
        if bad := leaked(m, text):
            raise SystemExit(f"{m['sha']}: the prompt has hidden lines: {bad[:3]}")
        out[m["sha"]] = {"material": w5.material(p) if p else "", "chars": len(text), "shown": seen(m, text) if m["kind"] != "natural" else None}
    return out


def dry(kinds: list[str]) -> None:
    digest, rows = w5.from_copy("w6_run"), []
    for m in items(kinds):
        repo, _ = w5.place(m)
        scripted, facts = w5.Scripted(repo, m), prompts([m])[m["sha"]]
        report = w5.examine(m, scripted)
        p = scripted.prompts[0] if scripted.prompts else None
        other = Fixed(json.dumps({"conflicts": [CLAIM], "addressed_to_you": []}))
        second = arm_asked([1, 2], p, Recorder(other, Ledger(CACHE / "w6-dry-ledger.json"), "dry"))
        rows.append({"item": m["sha"], "project": m["project"], "status": [report.status, second["status"]], "coverage": w5.coverage(report, scripted.prompts), **facts, "names": names(m) if m["kind"] != "natural" else None,
                     "same_material": bool(p) and w5.material(p) == w5.material(other.prompts[0]) == facts["material"],
                     "merged_state": [w.reason for w in report.witnesses], "notes": report.notes})  # fmt: skip
        print(*(rows[-1][k] for k in ("item", "project", "status", "coverage", "chars", "shown", "same_material", "merged_state")), flush=True)
    (OUT / "dry.json").write_text(json.dumps({"source": digest, "rows": rows}, indent=1) + "\n")


def run() -> None:
    from helix.bench.agent import client

    w5.from_copy("w6_run")
    chosen = items(["planted", "twin", "natural"])
    facts = prompts(chosen)
    (OUT / "material.json").write_text(json.dumps({"items": chosen, "prompts": facts}, indent=1) + "\n")
    if not MARK.exists():
        MARK.write_text(json.dumps({"spent_before": Ledger(w5.LEDGER).spent(), "cap": CAP}) + "\n")
    api = AnthropicProvider(w5.MODEL, w5.EFFORT, client=client())
    w5.ask(chosen, lambda *_: api, Ledger(w5.LEDGER, min(json.loads(MARK.read_text())["spent_before"] + CAP, STOP)), RESULTS, "w6")


# ------------------------------------------------------------------------------------------------- scoring


def due_to_edits(m: dict, tests: list[tuple[str, list[str]]]) -> list[bool]:
    """For each accepted test: it no longer fails on the merge if either of the two planted edits is left out."""
    repo, python = w5.place(m)
    trees = Trees(repo)
    try:
        bench = rules.Bench(trees, Sandbox.select(WitnessConfig().limits, require_isolation=True), repo, python)
        states = [(m["a"], m["real"]["b"]), (m["real"]["a"], m["b"]), (m["real"]["a"], m["real"]["b"])]
        merged = [trees.commit(trees.merge(*x)[0], *x) for x in states]
        return [any(all(bench.run(c, code, [n])[n][0].state != "fails" for c in merged) for n in failing) for code, failing in tests]
    finally:
        trees.close()


def score() -> None:
    w5.from_copy("w6_run")
    stored = json.loads((OUT / "material.json").read_text())
    rows = {(r["sha"], r["arm"]): r for r in map(json.loads, RESULTS.read_text().splitlines()) if r["finished"]}
    out = []
    for m in stored["items"]:
        if (m["sha"], "witness") not in rows or (m["sha"], "asked") not in rows:
            continue
        one, two = rows[m["sha"], "witness"], rows[m["sha"], "asked"]
        tests = [(w["test"], w["failing"]) for w in one["report"]["witnesses"]]
        out.append({"item": m["sha"], "kind": m["kind"], "project": m["project"], "shown": stored["prompts"][m["sha"]]["shown"], "arm 1 accepted": len(tests),
                    "arm 1 due to the edits": due_to_edits(m, tests) if tests and m["kind"] != "natural" else [],
                    "arm 1 named, not accepted": 0 if tests else len(one["report"]["dropped"]), "arm 2 named": len(two["claims"]), "to read": {"arm 1": [w["reason"] for w in one["report"]["witnesses"]], "arm 2": two["claims"]}})  # fmt: skip
    table: dict = defaultdict(dict)
    for kind in ("planted", "twin", "natural"):
        for where, group in (("all", [r for r in out if r["kind"] == kind]), ("both edits in the prompt", [r for r in out if r["kind"] == kind and r["shown"] and all(r["shown"].values())])):
            for name, hit in (("arm 1", lambda r: any(r["arm 1 due to the edits"]) if r["kind"] == "planted" else r["arm 1 accepted"] > 0), ("arm 2", lambda r: r["arm 2 named"] > 0)):
                k, n = sum(map(hit, group)), len(group)
                table[f"{kind}, {where}"][name] = {"found": k, "of": n, "exact": exact(k, n) if n else None}
    (OUT / "score.json").write_text(json.dumps({"table": table, "items": out}, indent=1) + "\n")
    print(json.dumps(table, indent=1))


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("what", choices=["dry", "run", "score"])
    p.add_argument("--only", nargs="*", default=["planted", "twin", "natural"], choices=["planted", "twin", "natural"], help="dry: these kinds")
    p.add_argument("--paid", action="store_true")
    args = p.parse_args()
    if args.what == "run" and not args.paid:
        p.error("this costs money; add --paid")
    {"dry": lambda: dry(args.only), "run": run, "score": score}[args.what]()


if __name__ == "__main__":
    main()
