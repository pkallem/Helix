"""Draws the 20 merges of study W6 once. Rule: docs/RESEARCH_AGENDA.md, W6.

The merges of the W5 sample, sorted by project and commit, are shuffled with seed 1 and taken in that order; a merge is passed
over if its project already has 2. They are named P01 to P20 in the order drawn. Twins are written for P01 to P10, so that
nobody chooses them. The file is written once and never replaced; a merge that cannot be used is counted, not replaced.
"""

import hashlib
import json
import random
import time
from collections import Counter

from .common import DATA
from .w5_sample import SAMPLE as FROM

SIZE, PER_PROJECT, SEED, TWINS = 20, 2, 1, 10
SAMPLE = DATA / "w6" / "sample.json"


def draw(rows: list[dict]) -> list[dict]:
    pool = sorted(rows, key=lambda r: (r["project"], r["sha"]))
    random.Random(SEED).shuffle(pool)
    taken, count = [], Counter()
    for r in pool:
        if len(taken) < SIZE and count[r["project"]] < PER_PROJECT:
            count[r["project"]] += 1
            taken.append({"id": f"P{len(taken) + 1:02}", "twin": len(taken) < TWINS, **r})
    return taken


def main() -> None:
    out = {"drawn": time.strftime("%Y-%m-%dT%H:%M:%S"), "seed": SEED, "per_project": PER_PROJECT, "rule": " ".join(__doc__.split()),
           "drawn_from_sha256": hashlib.sha256(FROM.read_bytes()).hexdigest(), "merges": draw(json.loads(FROM.read_text())["merges"])}  # fmt: skip
    with SAMPLE.open("x") as f:
        f.write(json.dumps(out, indent=1) + "\n")
    for m in out["merges"]:
        print(m["id"], m["project"], m["sha"][:8], "twin" if m["twin"] else "")


if __name__ == "__main__":
    main()
