"""Statistics and the LaTeX table, from the JSONL records only."""

from __future__ import annotations

import json
import random
from collections import Counter, defaultdict

from scipy.stats import beta

from .common import HERE, load

TEX = HERE.parents[1] / "research" / "results" / "realmerges.tex"
DISCLOSURE = (
    "Before this version was written, the detector's owner was given two minimal reproductions that came from these merges, without the merges' names. "
    "The second one resembles the merge behind the one false 'detected' finding of the first version, so the new scores are not fully blind."
)
THRESHOLDS = {"any finding": 0.0, "risk >= 0.2 (check)": 0.2, "risk >= 0.5 (notify)": 0.5, "risk >= 0.6 (escalate)": 0.6}


def wilson(x: int, n: int, z: float = 1.959964) -> tuple[float, float]:
    if not n:
        return 0.0, 1.0
    p, d = x / n, 1 + z * z / n
    mid, half = (p + z * z / (2 * n)) / d, z * ((p * (1 - p) + z * z / (4 * n)) / n) ** 0.5 / d
    return max(0.0, mid - half) if x else 0.0, min(1.0, mid + half) if x < n else 1.0


def exact(x: int, n: int) -> tuple[float, float]:
    return (float(beta.ppf(0.025, x, n - x + 1)) if x else 0.0), (float(beta.ppf(0.975, x + 1, n - x)) if x < n else 1.0)


def bootstrap(groups: dict[str, list[bool]], reps: int = 10_000) -> tuple[float, float]:
    """Percentile interval of the pooled rate, resampling whole projects."""
    rng, rows = random.Random(0), [(sum(g), len(g)) for g in groups.values()]
    rates = []
    for _ in range(reps):
        pick = rng.choices(rows, k=len(rows))
        rates.append(sum(x for x, _ in pick) / sum(n for _, n in pick))
    rates.sort()
    return rates[int(0.025 * reps)], rates[int(0.975 * reps) - 1]


def auroc(pos: list[float], neg: list[float]) -> float | None:
    pairs = len(pos) * len(neg)
    return sum((p > n) + 0.5 * (p == n) for p in pos for n in neg) / pairs if pairs else None


def rate(flags: dict[str, list[bool]]) -> dict:
    x, n = sum(map(sum, flags.values())), sum(map(len, flags.values()))
    out = {"x": x, "n": n, "projects": len(flags), "rate": x / n if n else None, "wilson": wilson(x, n), "exact": exact(x, n) if n else None}
    if n:
        out["mean_of_project_rates"] = sum(sum(f) / len(f) for f in flags.values()) / len(flags)
    if x:
        out["cluster_bootstrap"] = bootstrap(flags)
    return out


def grouped(rows: list[dict], flag) -> dict[str, list[bool]]:
    out: dict[str, list[bool]] = defaultdict(list)
    for r in rows:
        out[r["project"]].append(bool(flag(r)))
    return dict(out)


def readings() -> dict[str, dict]:
    """Hand reading of every positive: sha -> {cause, groups, joint}. ``joint`` is false when one parent is broken alone."""
    path = HERE / "readings.json"
    return json.loads(path.read_text()) if path.exists() else {}


def summary(scores: str = "detector") -> dict:
    projects, merges = load("projects"), load("merges")
    detector = load(scores)
    risk = {(r["project"], r["sha"]): r for r in detector if "crash" not in r}
    one_sided = {(r["project"], r["sha"]) for r in load("contained")}  # the merge equals one parent (research/realmerges.md, 2.8)
    usable = [r for r in merges if r["class"] != "unusable" and (r["project"], r["sha"]) not in one_sided]
    clean = [r for r in usable if r["class"] != "interference"]
    bad = [r for r in usable if r["class"] == "interference"]
    edited = [r for r in merges if any(f.endswith(".py") for f in r["edited_files"])]
    why: Counter = Counter()
    for p in projects:
        if "selected" in p:
            why.update(p["exclusions"])
    out = {
        "projects": {"examined": len(projects), "admitted": sum("drop" not in p for p in projects),
                     "dropped": dict(Counter(p["drop"] for p in projects if "drop" in p)),
                     "suite_reasons": dict(Counter(p.get("detail", "").split(":")[0] for p in projects if p.get("drop") == "suite"))},
        "merges_examined": why.pop("examined", 0), "merges_excluded": dict(why), "eligible": len(merges),
        "unusable": dict(Counter(r["reason"] for r in merges if r["class"] == "unusable")),
        "classes": dict(Counter(r["class"] for r in merges)),
        "left_out_merge_equals_a_parent": sum(r["class"] != "unusable" for r in merges) - len(usable),
        "usable": rate(grouped(usable, lambda r: r["class"] == "interference")),
        "strict": rate(grouped([r for r in usable if r["strict"]], lambda r: r["class"] == "interference")),
        "edited_in_merge_commit": {"n": len(edited), "classes": dict(Counter(r["class"] for r in edited)),
                                   "recorded_classes": dict(Counter(r["recorded"]["class"] for r in edited if "recorded" in r))},
        "per_project": {p: dict(Counter(r["class"] for r in merges if r["project"] == p)) for p in dict.fromkeys(r["project"] for r in merges)},
        "wall_seconds": round(sum(r["wall"] for r in merges)), "suites_run": sum(r["suites_run"] for r in merges),
        "wall_per_merge": round(sum(r["wall"] for r in merges) / max(1, len(merges)), 1),
    }  # fmt: skip
    scored = [r for r in clean if (r["project"], r["sha"]) in risk]
    get = lambda r: risk[r["project"], r["sha"]]  # noqa: E731
    alarms = {k: rate(grouped(scored, lambda r, t=t: get(r)["findings"] and get(r)["risk"] >= t)) for k, t in THRESHOLDS.items()}
    alarms["status detected"] = rate(grouped(scored, lambda r: get(r)["detected"]))
    alarms["file overlap (baseline)"] = rate(grouped(scored, lambda r: r["file_overlap"]))
    out["false_alarms"] = alarms
    read = readings()
    joint = {r["sha"] for r in bad if read.get(r["sha"], {}).get("joint")}
    out["after_reading"] = {"unread": [r["sha"] for r in bad if r["sha"] not in read], **rate(grouped(usable, lambda r: r["sha"] in joint)),
                            "distinct_causes": len({g for x in joint for g in read[x]["groups"]}), "projects_with_one": len({r["project"] for r in bad if r["sha"] in joint}),
                            "per_day": dict(Counter(f"{r['project']} {r['date']}" for r in bad if r["sha"] in joint))}  # fmt: skip
    top = Counter(r["project"] for r in bad).most_common(1)
    out["without_top_project"] = {"left_out": top[0][0] if top else None, **rate(grouped([r for r in usable if not top or r["project"] != top[0][0]], lambda r: r["sha"] in joint))}
    out["span"] = [min((r["date"] for r in usable), default=""), max((r["date"] for r in usable), default="")]
    out["detector_code"] = sorted({r.get("code", "") for r in detector})
    out["detector_crashes"] = dict(Counter(r["crash"] for r in detector if "crash" in r))
    out["positives"] = [
        {"project": r["project"], "sha": r["sha"], "tests": len(r["interference"]), "risk": get(r)["risk"] if (r["project"], r["sha"]) in risk else None,
         "file_overlap": r["file_overlap"], "clean_merges_with_higher_or_equal_risk": sum(get(c)["risk"] >= get(r)["risk"] for c in scored)}
        for r in bad if (r["project"], r["sha"]) in risk]  # fmt: skip
    if len(bad) >= 10 and len({r["project"] for r in bad}) >= 3:
        out["auroc"] = {"detector": auroc([get(r)["risk"] for r in bad], [get(r)["risk"] for r in scored]),
                        "file_overlap": auroc([r["file_overlap"] for r in bad], [r["file_overlap"] for r in scored]), "random": 0.5}  # fmt: skip
    return out


def pct(v: float) -> str:
    return f"{100 * v:.1f}"


def table(s: dict) -> str:
    def row(label: str, r: dict) -> str:
        if not r["n"]:
            return rf"{label} & 0/0 & -- & -- & -- \\"
        boot = " to ".join(map(pct, r["cluster_bootstrap"])) if "cluster_bootstrap" in r else "--"
        return rf"{label} & {r['x']}/{r['n']} & {pct(r['rate'])} & {' to '.join(map(pct, r['wilson']))} & {boot} \\"

    names = {"any finding": "Any finding", "risk >= 0.2 (check)": r"Risk $\geq 0.2$ (check)", "risk >= 0.5 (notify)": r"Risk $\geq 0.5$ (announced from 0.45)",
             "risk >= 0.6 (escalate)": r"Risk $\geq 0.6$ (escalate)", "status detected": "Status \\emph{detected}",
             "file overlap (baseline)": "Same file edited (baseline)"}  # fmt: skip
    return "\n".join([
        "% Generated by benchmark/realmerges/report.py. Do not edit.",
        r"\begin{table}[t]\centering\small",
        rf"\caption{{Replay of real, textually clean Python merges from {s['usable']['projects']} projects. The bootstrap resamples projects. "
        r"An alarm on a merge that passed is counted as false, although its tests may miss a real problem. "
        r"The first version crashed on some merges, so the two versions are scored on different numbers of them.}\label{tab:realmerges}",
        r"\begin{tabular}{lrrrr}\toprule",
        r" & Count & \% & 95\% Wilson & 95\% bootstrap \\\midrule",
        r"\multicolumn{5}{l}{\emph{Interference: both parents pass a test and the merge fails it}} \\",
        row("Usable merges", s["usable"]), row("Without cases where one parent is broken alone", s["after_reading"]), row("As above, without Pygments" if s["without_top_project"]["left_out"] == "pygments" else "As above, without the top project", s["without_top_project"]), row("No failing test on either parent", s["strict"]), r"\midrule",
        r"\multicolumn{5}{l}{\emph{Alarms on usable merges without interference, first detector version}} \\",
        *(row(names[k], r) for k, r in s["false_alarms"].items()),
        *(line for v in s.get("other_detector_versions", {}).values() for line in [
            r"\midrule", r"\multicolumn{5}{l}{\emph{The same, corrected detector version, not fully blind}} \\", *(row(names[k], r) for k, r in v["false_alarms"].items())]),
        r"\bottomrule\end{tabular}\end{table}", ""])  # fmt: skip


def main() -> None:
    s = summary()
    s["other_detector_versions"] = {}  # totals only: which merges raise alarms must not reach whoever works on the detector
    for path in sorted((HERE / "data").glob("detector-*.jsonl")):
        other = summary(path.stem)
        s["other_detector_versions"][other["detector_code"][0]] = {"disclosure": DISCLOSURE, **{k: other[k] for k in ("false_alarms", "detector_crashes")}}
    (HERE / "data" / "summary.json").write_text(json.dumps(s, indent=1) + "\n")
    TEX.parent.mkdir(parents=True, exist_ok=True)
    TEX.write_text(table(s))
    print(json.dumps(s, indent=1))


if __name__ == "__main__":
    main()
