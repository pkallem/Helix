"""The scored evaluation with intervals that resample whole repositories. Reads recorded rows only.

Written before any blind or held-out case was scored; it decides nothing and changes no rule. ``bench.report`` gives
intervals over cases; with few repositories those are too narrow, so the figures to quote are the ones made here.

- Main result: blind. Second: held-out, whole and without repositories that also serve development.
- "Merge queue" is the run of the merged reference patches with the tests of both authors. Those tests define
  the labels, so on conflicts that no author test shows (hidden tests only) it can fail, and elsewhere it cannot.
  "Existing tests only" is the same run without the tests written for the two tasks.
- An interval of a share of 0 or 1 has no width under resampling, so the exact one over cases stands beside it.

    PYTHONPATH=src .venv/bin/python benchmark/studies/evaluation.py     (after bench.report; adds to summary.json)
"""

from __future__ import annotations

import json
from collections import Counter

from helix.bench import report as rep
from helix.bench import stats
from helix.bench.provenance import one_version

METHODS = {**rep._flags(),
           "merge_queue": ("Merge queue (C8), authors' tests", lambda r: r["verify"]["verdict"] == "verified_regression",
                           lambda r: float(r["verify"]["verdict"] == "verified_regression")),
           "merge_queue_existing": ("Merge queue, existing tests only", lambda r: r["without_task_tests"]["verdict"] == "verified_regression",
                                    lambda r: float(r["without_task_tests"]["verdict"] == "verified_regression")),
           "full_existing": ("Full, late, without the tasks' tests", lambda r: r["without_task_tests"]["risk"] > 0, lambda r: r["without_task_tests"]["risk"])}


def by_repo(rows, stat):
    return {"value": stat(rows), "ci": stats.cluster_bootstrap(rows, lambda r: r["repo"], stat), "n": len(rows)}


def data(rows, flag, risk):
    return [{"y": r["label"] == "conflict", "hit": bool(flag(r)), "risk": risk(r), "repo": r["repo"], "case": r["case"]} for r in rows]


def recall(rs):
    return rep.mean(r["hit"] for r in rs if r["y"])


def false_alarm(rs):
    return rep.mean(r["hit"] for r in rs if not r["y"])


def precision(rs):
    return rep.mean(r["y"] for r in rs if r["hit"])


def f1(rs):
    tp, wrong = sum(r["y"] and r["hit"] for r in rs), sum(r["y"] != r["hit"] for r in rs)
    return 2 * tp / (2 * tp + wrong) if tp + wrong else None


def area(rs):
    return stats.auroc([(r["risk"], r["y"]) for r in rs])


def method(rows, flag, risk):
    d = data(rows, flag, risk)
    out = {k: by_repo(d, f) for k, f in (("recall", recall), ("false_alarm", false_alarm), ("precision", precision), ("f1", f1), ("auroc", area))}
    out["recall"] |= {"n": sum(x["y"] for x in d), "k": sum(x["y"] and x["hit"] for x in d)}
    out["false_alarm"] |= {"n": sum(not x["y"] for x in d), "k": sum(not x["y"] and x["hit"] for x in d)}
    for k in ("recall", "false_alarm"):
        out[k]["exact"] = stats.clopper_pearson(out[k]["k"], out[k]["n"])
    return out


def versus(rows, a, b, stat):
    """stat(a) - stat(b), paired: the same repositories are drawn for both."""
    pairs = [{"a": x, "b": y, "repo": x["repo"]} for x, y in zip(data(rows, *a), data(rows, *b), strict=True)]

    def diff(ps):
        x, y = stat([p["a"] for p in ps]), stat([p["b"] for p in ps])
        return None if x is None or y is None else x - y

    return by_repo(pairs, diff)


def group(rows):
    rows = [r for r in rows if r["label"] != "joint"]
    full = METHODS["full"][1:]
    out = {"cases": len(rows), "repositories": len({r["repo"] for r in rows}), "methods": {k: method(rows, f, x) for k, (_, f, x) in METHODS.items()}}
    out["full_minus"] = {k: {n: versus(rows, full, METHODS[k][1:], s) for n, s in (("recall", recall), ("false_alarm", false_alarm), ("f1", f1), ("auroc", area))}
                         for k in ("file_level", "scheduler_c5", "graph_only", "contracts_only", "merge_queue")}
    out["ablations"] = {}
    for name in rows[0]["late"]:
        if name == "full":
            continue
        one = rep._late(name)
        out["ablations"][name] = {"recall": by_repo(data(rows, *one), recall), "false_alarm": by_repo(data(rows, *one), false_alarm), "auroc": by_repo(data(rows, *one), area),
                                  **{f"{n}_change": versus(rows, one, full, s) for n, s in (("recall", recall), ("false_alarm", false_alarm), ("auroc", area))},
                                  "cases_changed": [r["case"] for r in rows if r["late"][name]["risk"] != r["late"]["full"]["risk"]]}
    y = [r for r in rows if r["label"] == "conflict"]
    lost = [r["case"] for r in y if METHODS["full"][1](r) and not METHODS["full_confirmed"][1](r)]
    out["h5"] = {"auroc": out["methods"]["full"]["auroc"], "false_alarms_removed_by_running": versus(rows, full, METHODS["full_confirmed"][1:], false_alarm), "conflicts_lost_by_running": lost}
    ci, gone = out["h5"]["auroc"]["ci"], out["h5"]["false_alarms_removed_by_running"]["ci"]
    out["h5"]["holds"] = bool(ci and ci[0] > 0.5 and gone and gone[0] > 0 and not lost)
    out["missed"] = [r["case"] for r in y if not METHODS["full"][1](r)]
    out["false_alarms"] = [r["case"] for r in rows if r["label"] == "control" and METHODS["full"][1](r)]
    out["missed_by_merge_queue"] = [r["case"] for r in y if not METHODS["merge_queue"][1](r)]
    out["verdicts"] = {n: dict(Counter(r["verify"]["verdict"] for r in rows if r["label"] == n)) for n in ("conflict", "control")}
    out["verification"] = {k: {"conflicts_confirmed": sum(r[k]["verdict"] == "verified_regression" for r in y), "conflicts": len(y),
                               "controls_blamed": sum(r[k]["verdict"] == "verified_regression" for r in rows if r["label"] == "control"),
                               "seconds": rep.mean(r[k]["seconds"] for r in rows), "tests": rep.mean(r[k]["selected"] for r in rows)}
                           for k in ("verify", "verify_auto", "verify_selective_cold", "verify_selective_warm")}
    return out


def drop_condition() -> dict:
    """D1 of the protocol: rule 3 (the original R6) on blind and held-out together, by point estimates."""
    from helix.bench.clearing import APART, LEFT, RULES, analyse, variants, what_is_left

    rows = [r for s in ("blind", "heldout") for r in rep.read(rep.RESULTS / f"clearing-{s}.jsonl")]
    one_version(rows, "clearing")
    yes, no = ([r for r in rows if r["label"] == y and r["case"] not in APART and r["suspicions"]] for y in ("conflict", "control"))
    share = {rule: {"conflicts_cleared": sum(bool(variants(r)[0]["cleared"][rule]) for r in yes), "controls_left_open": sum(not variants(r)[0]["cleared"][rule] for r in no)} for rule in RULES}
    pair, lines = share["pair"]["conflicts_cleared"], share["changed_lines"]["conflicts_cleared"]
    both = analyse([{**r, "split": "both"} for r in rows])
    return {"suspected_conflicts": len(yes), "suspected_controls": len(no), "rules": share, "left": {x: sum(what_is_left(r) == x for r in yes) for x in LEFT},
            "ci_repo": {rule: {"conflicts_cleared": both["both_conflict"]["keep_1.0"][rule]["ci_repo"], "controls_cleared": both["both_control"]["keep_1.0"][rule]["ci_repo"]} for rule in RULES},
            "rule_3_dropped": pair > len(yes) / 2 or pair >= lines}


def main() -> None:
    rows = {s: rep.read(rep.RESULTS / f"replay-{s}.jsonl") for s in rep.SPLITS}
    one_version([r for rs in rows.values() for r in rs], "evaluation")
    known = {r["repo"].removeprefix("dev2-") for s in ("dev", "dev2") for r in rows[s]}
    groups = {"blind": ("Blind (main result)", rows["blind"]),
              "blind_unshared": ("Blind without two repositories whose names an early dev2 shared", [r for r in rows["blind"] if r["repo"] not in rep.SHARED_NAMES]),
              "heldout": ("Held-out", rows["heldout"]),
              "heldout_new_repositories": ("Held-out, repositories not used in development", [r for r in rows["heldout"] if r["repo"] not in known]),
              "heldout_shared_repositories": ("Held-out, repositories also used in development", [r for r in rows["heldout"] if r["repo"] in known]),
              "development": ("Development (rules were designed on it)", rows["dev"] + rows["dev2"])}
    out = {k: group(rs) | {"title": t} for k, (t, rs) in groups.items() if {"conflict", "control"} <= {r["label"] for r in rs}}
    out["d1"] = drop_condition()
    path = rep.RESULTS / "summary.json"
    summary = json.loads(path.read_text())
    summary["evaluation"] = out
    path.write_text(json.dumps(summary, indent=1) + "\n")

    def cells(m):
        return [rep.num(m[k]) for k in ("recall", "false_alarm", "precision", "f1", "auroc")]

    order = ("merge_queue", "merge_queue_existing", "file_level", "scheduler_c5", "graph_only", "contracts_only", "full_early_writes", "full_early", "full", "full_existing", "full_confirmed")
    rep.table("evaluation", "Detection on the fixed reference patches. Brackets: 95\\% intervals that resample whole repositories; with few repositories they are "
              "rough, and a share of 0 or 1 gets no width. The tests of both authors define the labels, so the merge queue in the first row is right nearly by construction. " + rep.AUTHORSHIP,
              ["Method", "Recall", "False alarms", "Precision", "F1", "AUROC"],
              [(f"{out[g]['title']}: {out[g]['methods']['full']['recall']['n']} conflicts, {out[g]['methods']['full']['false_alarm']['n']} controls, {out[g]['repositories']} repositories",
                [[rep.esc(METHODS[k][0]), *cells(out[g]["methods"][k])] for k in order]) for g in ("blind", "heldout", "heldout_new_repositories") if g in out])

    def show(m):
        return "--" if m["value"] is None else f"{m['value']:.2f}" + (f" [{m['ci'][0]:.2f}, {m['ci'][1]:.2f}]" if m["ci"] else "")

    for g, o in out.items():
        if g == "d1":
            continue
        print(f"\n== {o['title']}: {o['cases']} cases, {o['repositories']} repositories")
        for k in order:
            m = o["methods"][k]
            print(f"  {METHODS[k][0]:40} recall {m['recall']['k']}/{m['recall']['n']} {show(m['recall']):19} FA {m['false_alarm']['k']}/{m['false_alarm']['n']} {show(m['false_alarm']):19} F1 {show(m['f1']):19} AUROC {show(m['auroc'])}")
        for k, v in o["full_minus"].items():
            print(f"  full minus {k:15}", {n: show(x) for n, x in v.items()})
        for k, v in o["ablations"].items():
            print(f"  {k:32} recall {show(v['recall_change'])} FA {show(v['false_alarm_change'])} AUROC {show(v['auroc_change'])} changed {len(v['cases_changed'])}")
        print("  H5", {k: show(v) if isinstance(v, dict) else v for k, v in o["h5"].items()})
        print("  missed", o["missed"], "\n  false alarms", o["false_alarms"], "\n  missed by queue", o["missed_by_merge_queue"], "\n  verdicts", o["verdicts"], "\n  verification", o["verification"])
    print("\nD1", json.dumps(out["d1"], indent=1))


if __name__ == "__main__":
    main()
