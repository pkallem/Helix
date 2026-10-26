"""Establishes by execution that every case is what it claims to be. Run: python -m helix.bench.validate"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .cases import ROOT, Case, build_branches, commit_all, git, check_seal, load_cases, merge, repos
from .runner import TestRun, grade


def _all_ok(runs: dict[str, TestRun]) -> bool:
    return all(r.ok and r.outcomes for r in runs.values())


def validate(case: Case) -> dict:
    """Runs base, A, B, A+B and the reconciliation. ``problems`` is empty for an accepted case."""
    problems: list[str] = []
    hidden = case.graders[2:]
    passed: dict[str, set[str]] = {"a": set(), "b": set()}  # hidden tests that pass on one side alone
    with tempfile.TemporaryDirectory(prefix="bench-validate-") as t:
        repo = Path(t).resolve() / "repo"
        shas = build_branches(case, repo)

        base = grade(repo, shas["base"], case, ("a", "b"), full_suite=True)
        if not base["suite"].ok:
            problems.append(f"base suite fails: {base['suite'].tail[-300:]}")
        for side in ("a", "b"):
            if base[side].ok:
                problems.append(f"tests of {side} already pass on the base, so they test nothing")
            alone = grade(repo, shas[side], case, (side, *hidden), full_suite=True)
            if hidden:
                passed[side] = {k for k, v in alone.pop("hidden").outcomes.items() if v == "passed"}
            if not _all_ok(alone):
                problems.append(f"{side} fails alone: {[k for k, r in alone.items() if not r.ok]}")

        merged, conflicted = merge(repo, shas["a"], shas["b"])
        row = {
            "id": case.id, "repo": case.repo, "category": case.category, "label": case.label, "split": case.split,
            "task_key": case.task_key, "synthetic": case.synthetic, "license": repos(case.split)[case.repo]["license"],
            "fingerprint": fingerprint(case), "textual_conflict": conflicted,
        }
        if merged is None:
            problems.append(f"git merge conflicts in {conflicted}")
            return {**row, "accepted": False, "problems": problems}

        combined = grade(repo, merged, case, hidden, full_suite=True)
        # Both sides pass their whole suite alone, so whatever fails in the suite of the merge is interference.
        # A hidden test is interference only if it passes on A alone and on B alone.
        interference, joint = combined["suite"].failed, []
        if hidden and not combined["hidden"].ok:
            bad = combined["hidden"].failed or ["(no outcome)"]
            interference += [t for t in bad if t in passed["a"] & passed["b"]]
            joint = [t for t in bad if t not in passed["a"] & passed["b"]]
        found = ("conflict" if interference or not combined["suite"].ok else "joint" if joint else "control")
        if found != case.label:
            problems.append(f"execution says {found} but the label is {case.label}")

        patch = case.patch("reconcile")
        fixed = merged
        if patch.strip():
            git(repo, "checkout", "-q", "--detach", merged)
            git(repo, "apply", "--index", "-", input=patch)
            fixed = commit_all(repo, "reconcile")
        if not _all_ok(grade(repo, fixed, case, case.graders, full_suite=True)):
            problems.append("the reference reconciliation does not satisfy both sides")
        return {
            **row, "accepted": not problems, "problems": problems,
            "interference": interference, "unmet_joint_requirements": joint,
            "hidden_tests": bool(hidden), "hidden_pass_alone": {k: sorted(v) for k, v in passed.items()},
        }


def fingerprint(case: Case) -> str:
    h = hashlib.sha256()
    for f in sorted(p for p in case.dir.rglob("*") if p.is_file() and p.suffix in (".json", ".patch", ".py")):
        h.update(f.relative_to(case.dir).as_posix().encode() + b"\0" + f.read_bytes() + b"\0")
    return h.hexdigest()[:16]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("ids", nargs="*")
    ap.add_argument("--split", choices=("blind", "dev2"), help="validate the cases of another author instead")
    ap.add_argument("--jobs", type=int, default=2)
    args = ap.parse_args(argv)
    if args.split == "blind":
        check_seal()
    with ThreadPoolExecutor(args.jobs) as pool:
        rows = list(pool.map(validate, load_cases(args.split, args.ids)))
    for r in rows:
        print(f"{'ok  ' if r['accepted'] else 'FAIL'} {r['id']:32} {r['category']:20} {r['label']:8} "
              f"{r['split']:8} {len(r.get('interference', []))}/{len(r.get('unmet_joint_requirements', []))}")
        for p in r["problems"]:
            print("      ", p)
    if not args.ids:
        out = ROOT / "results" / f"validation{f'-{args.split}' if args.split else ''}.json"
        out.parent.mkdir(exist_ok=True)
        out.write_text(json.dumps(rows, indent=1) + "\n")
    return 0 if all(r["accepted"] for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
