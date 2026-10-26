"""Runs the project's validator on this directory and, with --manifest, writes MANIFEST.json.

    .venv/bin/python -B benchmark/cases-blind/validate_blind.py [--repeat N] [--manifest] [ids]

Nothing is reimplemented here: the case loader is pointed at this directory and ``validate`` is called as it is.
"""

import argparse
import hashlib
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "src"))

from helix.bench import cases  # noqa: E402

cases.ROOT = HERE  # repos.json, repos/ and cases/ are looked up below ROOT

from helix.bench.validate import validate  # noqa: E402

KEYS = ("accepted", "problems", "textual_conflict", "interference", "unmet_joint_requirements", "hidden_pass_alone")


def digest(folder: Path) -> str:
    """sha256 over the relative path and the bytes of every file, each followed by a NUL, in path order."""
    h = hashlib.sha256()
    files = (p for p in folder.rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    for f in sorted(files, key=lambda p: p.relative_to(folder).as_posix()):
        h.update(f.relative_to(folder).as_posix().encode() + b"\0" + f.read_bytes() + b"\0")
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("ids", nargs="*")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--manifest", action="store_true")
    args = ap.parse_args()
    chosen = cases.load_cases(ids=args.ids)
    mechanisms = json.loads((HERE / "mechanisms.json").read_text())

    def run(case):
        rows = [validate(case) for _ in range(args.repeat)]
        stable = all({k: r.get(k) for k in KEYS} == {k: rows[0].get(k) for k in KEYS} for r in rows)
        row = {**rows[0], "stable": stable}
        print("ok  " if row["accepted"] and stable else "FAIL", case.id, case.label, row.get("interference"),
              row.get("unmet_joint_requirements"), *row["problems"], "" if stable else "UNSTABLE", flush=True)
        return row

    with ThreadPoolExecutor(2) as pool:
        rows = list(pool.map(run, chosen))
    good = all(r["accepted"] and r["stable"] for r in rows)
    if args.manifest and good and not args.ids:
        specs = cases.repos()
        entries = []
        for case, row in zip(chosen, rows):
            spec = specs[case.repo]
            source = {k: spec[k] for k in ("url", "commit") if k in spec}
            entries.append({
                "id": case.id, "category": case.category, "label": case.label, "mechanism": mechanisms[case.id],
                "repo": case.repo, **source, "license": spec["license"], "sha256": digest(case.dir),
                "failing_tests_on_merge": row["interference"], "validated_runs": args.repeat,
            })
        bases = {n: {"license": s["license"], "sha256": digest(HERE / s["path"])} for n, s in specs.items() if "path" in s}
        out = {"cases": entries, "purpose_written_repos": bases,
               "repos_json_sha256": hashlib.sha256((HERE / "repos.json").read_bytes()).hexdigest()}
        (HERE / "MANIFEST.json").write_text(json.dumps(out, indent=1) + "\n")
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
