"""What the detector gets right and wrong on development cases, for whoever improves it.

Leave one repository out: the cut-off (or the learned ranker) is chosen on all other repositories and applied to
the one left out, so twins and cases with the same code are never on both sides.
Run: python -m helix.bench.devreport [dev dev2]. Refuses the held-out and blind splits.
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict

from ..conflict.ranking import LearnedRanker
from ..core.models import Signal
from . import stats
from .provenance import one_version
from .report import RESULTS, read


def _signals(r: dict) -> list[Signal]:
    return [Signal(name=s["name"], value=s["value"]) for f in r["late"]["full"]["findings"] for s in f["signals"]]


def _f1(rows: list[dict], cut: float) -> float:
    tp = sum(r["y"] and r["risk"] >= cut for r in rows)
    wrong = sum(r["y"] != (r["risk"] >= cut) for r in rows)
    return 2 * tp / (2 * tp + wrong) if tp + wrong else 0.0


def _summary(rows: list[dict], hit: str) -> dict:
    tp, fp = (sum(r[hit] and r["y"] == y for r in rows) for y in (True, False))
    pos, neg = sum(r["y"] for r in rows), sum(not r["y"] for r in rows)
    return {"recall": f"{tp}/{pos}", "false_alarms": f"{fp}/{neg}", "f1": round(2 * tp / (tp + fp + pos), 3) if pos + fp else None}


def leave_one_repository_out(rows: list[dict]) -> dict:
    rows = [{**r, "y": r["label"] == "conflict", "risk": r["late"]["full"]["risk"]} for r in rows if r["label"] != "joint"]
    cuts = {}
    for repo in sorted({r["repo"] for r in rows}):
        train, test = [r for r in rows if r["repo"] != repo], [r for r in rows if r["repo"] == repo]
        options = sorted({r["risk"] for r in train if r["risk"] > 0}) or [1.0]
        cuts[repo] = max(options, key=lambda c: (_f1(train, c), -c))
        model = LearnedRanker().fit([_signals(r) for r in train], [r["y"] for r in train])
        for r in test:
            r["any"], r["chosen"], r["learned"] = r["risk"] > 0, r["risk"] >= cuts[repo], model.score(_signals(r))

    def area(key):
        def f(rs):
            return stats.auroc([(r[key], r["y"]) for r in rs])

        return {"value": f(rows), "ci_repo": stats.cluster_bootstrap(rows, lambda r: r["repo"], f)}

    per_repo = {repo: _summary([r for r in rows if r["repo"] == repo], "any") for repo in cuts}
    return {"cases": len(rows), "any_report": _summary(rows, "any"), "cut_chosen_elsewhere": _summary(rows, "chosen"), "cuts": cuts,
            "auroc_rules": area("risk"), "auroc_learned": area("learned"), "by_repository": per_repo}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("splits", nargs="*", default=["dev", "dev2"])
    splits = ap.parse_args().splits
    if not set(splits) <= {"dev", "dev2"}:
        raise SystemExit("development splits only")
    rows = [r for s in splits for r in read(RESULTS / f"replay-{s}.jsonl")]
    version = one_version(rows, "development report")
    print("code", version)
    fired: dict[str, dict[str, list[str]]] = defaultdict(lambda: {"conflict": [], "control": []})
    for r in rows:
        for n in {s.name for s in _signals(r)}:
            fired[n][r["label"]].append(r["case"])
    total = {y: sum(r["label"] == y for r in rows) for y in ("conflict", "control")}
    print(f"\nsignals: conflicts (of {total['conflict']}) / controls (of {total['control']}), alone in")
    for n, got in sorted(fired.items(), key=lambda kv: -len(kv[1]["conflict"])):
        alone = [r["case"] for r in rows if {s.name for s in _signals(r)} == {n}]
        print(f"  {n:24} {len(got['conflict']):2} / {len(got['control']):2}   {', '.join(alone)}")
    for title, want in (("missed conflicts", ("conflict", False)), ("false alarms", ("control", True))):
        print(f"\n{title}")
        for r in rows:
            f = r["late"]["full"]
            if (r["label"], f["risk"] > 0) == want:
                top = max(f["findings"], key=lambda x: x["risk"], default=None)
                print(f"  {r['split']:4} {r['case']:28} {f['risk']:.2f}", f"{[s['name'] for s in top['signals']]} {top['symbols'][:3]}" if top else "")
    print("\nleave one repository out\n" + json.dumps(leave_one_repository_out(rows), indent=1))


if __name__ == "__main__":
    main()
