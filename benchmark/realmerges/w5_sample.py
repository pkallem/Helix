"""Draws the sample of study W5 once. Rule: docs/RESEARCH_AGENDA.md, W5.

All usable merges without interference, sorted by project and commit, are shuffled with seed 0 and taken in that order;
a merge is passed over if its project already has 10. The file is written once and never replaced.
"""

import hashlib
import json
import random
import time
from collections import Counter

from .common import DATA, load

SIZE, PER_PROJECT, SEED = 100, 10, 0
SAMPLE = DATA / "w5" / "sample.json"


def draw(rows: list[dict]) -> list[dict]:
    pool = sorted((r for r in rows if r["class"] in ("clean", "flaky")), key=lambda r: (r["project"], r["sha"]))
    random.Random(SEED).shuffle(pool)
    taken, count = [], Counter()
    for r in pool:
        if len(taken) < SIZE and count[r["project"]] < PER_PROJECT:
            count[r["project"]] += 1
            taken.append({k: r[k] for k in ("project", "sha", "base", "a", "b", "merged_tree", "date")})
    return taken


def main() -> None:
    rows = load("merges")
    out = {"drawn": time.strftime("%Y-%m-%dT%H:%M:%S"), "seed": SEED, "per_project": PER_PROJECT, "rule": " ".join(__doc__.split()),
           "pool": sum(r["class"] in ("clean", "flaky") for r in rows),
           "merges_jsonl_sha256": hashlib.sha256((DATA / "merges.jsonl").read_bytes()).hexdigest(), "merges": draw(rows)}  # fmt: skip
    with SAMPLE.open("x") as f:
        f.write(json.dumps(out, indent=1) + "\n")
    print(len(out["merges"]), "of", out["pool"], Counter(m["project"] for m in out["merges"]))


if __name__ == "__main__":
    main()
