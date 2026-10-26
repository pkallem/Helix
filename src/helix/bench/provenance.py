"""Which code and which cases a result belongs to.

    python -m helix.bench.provenance --cases    freeze the split: hash of every case (before any scoring)
    python -m helix.bench.provenance --freeze   name the code that may score the held-out and blind splits

Results of different versions are never put into one table (``one_version``).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from pathlib import Path

from .cases import ROOT, check_seal, load_cases

SPLIT = ROOT / "split.json"
SRC = Path(__file__).resolve().parents[1]
# files of this package that decide what a run does; the others only read results
HARNESS = ("cases.py", "runner.py", "replay.py", "clearing.py", "agent.py", "conditions.py", "live.py")


def _hash(files: list[Path]) -> str:
    h = hashlib.sha256()
    for f in sorted(files):
        h.update(f.relative_to(SRC).as_posix().encode() + b"\0" + f.read_bytes() + b"\0")
    return h.hexdigest()[:16]


def versions() -> dict[str, str]:
    """``code``: src/helix without this benchmark package. ``harness``: the benchmark's own running parts."""
    bench = SRC / "bench"
    return {"code": _hash([f for f in SRC.rglob("*.py") if bench not in f.parents]),
            "harness": _hash([bench / n for n in HARNESS if (bench / n).exists()])}


def one_version(rows: list[dict], what: str) -> dict[str, str]:
    """The version all rows share. Raises ValueError for a mixture."""
    seen = {(r.get("code"), r.get("harness")) for r in rows}
    if len(seen) != 1 or None in next(iter(seen)):
        raise ValueError(f"{what}: refusing to mix results of different versions: {sorted(map(str, seen))}")
    code, harness = seen.pop()
    return {"code": code, "harness": harness}


def main() -> None:
    from .validate import fingerprint

    ap = argparse.ArgumentParser(description=__doc__)
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--cases", action="store_true")
    group.add_argument("--freeze", action="store_true")
    args = ap.parse_args()
    now = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    if args.cases:
        accepted = {r["id"]: r for r in json.loads((ROOT / "results" / "validation.json").read_text())}
        out: dict = {"frozen": now}
        for split in ("dev", "heldout"):
            out[split] = {c.id: fingerprint(c) for c in load_cases(split)}
            for i, f in out[split].items():
                if not accepted[i]["accepted"] or accepted[i]["fingerprint"] != f:
                    raise SystemExit(f"{i} was not validated in its present form")
        out["sha256"] = hashlib.sha256(json.dumps([out["dev"], out["heldout"]], sort_keys=True).encode()).hexdigest()
    else:
        out = json.loads(SPLIT.read_text())
        out["blind_seal"] = check_seal()
        blind = {c.id: fingerprint(c) for c in load_cases("blind")}
        if out.setdefault("blind", blind) != blind:
            raise SystemExit("the blind cases changed after they were frozen")
        out["scoring_code"], out["scoring_code_frozen"] = versions(), now
    SPLIT.write_text(json.dumps(out, indent=1) + "\n")
    print({k: v for k, v in out.items() if k not in ("dev", "heldout", "blind")})


if __name__ == "__main__":
    main()
