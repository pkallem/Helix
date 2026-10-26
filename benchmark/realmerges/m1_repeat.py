"""Repeats the scored merges of M1 that were measured while the machine slept, with the frozen m1.py. The first rows are kept in score-superseded.jsonl.

    python -m realmerges.m1_repeat     (needs data/m1/repeat.json, chosen by time only; see research/realmerges.md, 7.5)
"""

import json
import os
import time

from . import m1
from .common import load


def main() -> None:
    chosen = json.loads((m1.OUT / "repeat.json").read_text())["merges"]
    rows = [json.loads(x) for f in ("score-a", "score-b") for x in (m1.OUT / f"{f}.jsonl").read_text().splitlines()]
    first = {r["sha"]: r for r in rows if r["sha"] in chosen}
    assert first.keys() == set(chosen)
    path = m1.OUT / "score-repeated.jsonl"
    done = {json.loads(x)["sha"] for x in path.read_text().splitlines()} if path.exists() else set()
    for name in dict.fromkeys(r["project"] for r in first.values()):
        lab = m1.bench(name)
        try:
            for k, m in enumerate([m for m in load("merges") if m["project"] == name and m["class"] != "unusable"]):
                if m["sha"] not in chosen or m["sha"] in done:
                    continue
                start, begun = time.monotonic(), time.time()
                row = lab.merge(m["a"], m["b"], plain=k < m1.PLAIN_FILES)
                row = {"project": name, "sha": m["sha"], "class": m["class"], "wall": round(time.monotonic() - start, 1), "load": round(os.getloadavg()[0], 1), "begun": begun, "ended": time.time(), **row}
                with path.open("a") as f:
                    f.write(json.dumps(row) + "\n")
                print(name, m["sha"][:8], row.get("why", "ok"), flush=True)
        finally:
            lab.close()
    again = {(r := json.loads(x))["sha"]: r for x in path.read_text().splitlines()}
    (m1.OUT / "score-superseded.jsonl").write_text("".join(json.dumps(r) + "\n" for r in first.values()))
    (m1.OUT / "score.jsonl").write_text("".join(json.dumps(again.get(r["sha"], r)) + "\n" for r in rows))


if __name__ == "__main__":
    main()
