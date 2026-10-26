"""Time and memory against repository size and number of open transactions, on generated code (labelled synthetic).

Every repetition is a fresh process with an empty store. Run: python -m helix.bench.scalability
"""

from __future__ import annotations

import argparse
import json
import os
import resource
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .cases import ROOT, commit_all, git
from .provenance import versions

OUT = ROOT / "results" / "scalability.jsonl"
SIZES = (25, 100, 400, 1000)  # files, at two transactions
TRANSACTIONS = (2, 4, 8, 16, 32)  # at 100 files
REPEATS = 5


def generate(dest: Path, files: int) -> None:
    """Modules of eight functions and a class; each uses up to three earlier modules. One test file per four modules."""
    (dest / "app").mkdir(parents=True)
    (dest / "tests").mkdir()
    (dest / "app" / "__init__.py").write_text("")
    for i in range(files):
        deps = sorted({(i * 7 + k * 13) % i for k in range(3)}) if i else []
        lines = [f"from app.m{d} import f{d}_0, C{d}" for d in deps] + [f"LIMIT_{i} = {i}", ""]
        for j in range(8):
            call = f" + f{deps[j % len(deps)]}_0(x)" if deps else ""
            lines += [f"def f{i}_{j}(x: int, y: int = {j}) -> int:", f"    if x > LIMIT_{i}:", "        return x",
                      f"    return x + y{call}", ""]
        lines += [f"class C{i}:", "    def __init__(self, size: int):", "        self.size = size", "",
                  "    def grow(self) -> int:", f"        return f{i}_1(self.size)", ""]
        (dest / "app" / f"m{i}.py").write_text("\n".join(lines))
        if i % 4 == 0:
            (dest / "tests" / f"test_m{i}.py").write_text(
                f"from app.m{i} import f{i}_0\n\n\ndef test_f():\n    assert f{i}_0(10**9) == 10**9\n")
    git(dest, "init", "-q", "-b", "main")
    commit_all(dest, "base")


def measure(files: int, count: int) -> dict:
    from ..core.models import Transaction, TxState
    from ..workspace import Workspace

    with tempfile.TemporaryDirectory(prefix="bench-scale-") as t:
        repo = Path(t).resolve() / "repo"
        generate(repo, files)
        base = git(repo, "rev-parse", "HEAD").stdout.decode().strip()
        heads = []
        for n in range(count):  # each changes a default in one module and calls the function its neighbour changes
            git(repo, "checkout", "-q", "-B", f"t{n}", base)
            i, other = n * files // count, (n + 1) % count * files // count
            p = repo / "app" / f"m{i}.py"
            p.write_text(p.read_text().replace(f"def f{i}_0(x: int, y: int = 0)", f"def f{i}_0(x: int, y: int = 5)")
                         + f"\n\ndef added(x):\n    from app.m{other} import f{other}_0\n    return f{other}_0(x)\n")
            heads.append(commit_all(repo, f"t{n}"))
        git(repo, "checkout", "-q", "main")
        seconds: dict = {}

        def clock(name: str, fn):
            t0 = time.perf_counter()
            r = fn()
            seconds[name] = round(time.perf_counter() - t0, 5)
            return r

        with Workspace(repo) as ws:
            snap = clock("index_cold", lambda: ws.engine.snapshot(base))
            first = clock("index_one_change", lambda: ws.engine.snapshot(heads[0]))
            clock("diff", lambda: ws.engine.diff(snap, first))
            txs = [Transaction(id=f"tx_{n}", agent_id=str(n), title=f"t{n}", base_commit=base, head_commit=h,
                               created_at=n, state=TxState.PROPOSED) for n, h in enumerate(heads)]
            snaps = {base: snap, **{x.id: ws.engine.snapshot(x.head_commit) for x in txs}}
            clock("detect_one_pair", lambda: ws.detector.detect(txs[0], txs[1], snaps))
            clock("detect_all_peers", lambda: [ws.detector.detect(txs[-1], x, snaps) for x in txs[:-1]])
            clock("plan", lambda: ws.scheduler.plan(txs, max_parallel=4))
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return {"files": files, "transactions": count, "symbols": len(snap.nodes), "edges": len(snap.edges),
                "seconds": seconds, "peak_mb": round(rss / (1 << 20 if sys.platform == "darwin" else 1 << 10), 1)}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--worker", nargs=2, type=int, metavar=("FILES", "TRANSACTIONS"))
    args = ap.parse_args()
    if args.worker:
        print(json.dumps(measure(*args.worker)))
        return
    version, rows = versions(), []
    points = [(f, 2) for f in SIZES] + [(100, n) for n in TRANSACTIONS if n != 2]
    for repeat in range(REPEATS):  # whole sweeps, so that a busy minute does not hit one point only
        for files, count in points:
            r = subprocess.run([sys.executable, "-m", "helix.bench.scalability", "--worker", str(files), str(count)],
                               capture_output=True, text=True, timeout=1200)
            if r.returncode:
                raise SystemExit(r.stderr[-2000:])
            rows.append({**version, "synthetic": True, "repeat": repeat, "load": round(os.getloadavg()[0], 1),
                         **json.loads(r.stdout)})
            print(repeat, files, count, rows[-1]["seconds"], flush=True)
    if versions() != version:
        raise SystemExit("the code changed during the run; nothing was written")
    OUT.write_text("".join(json.dumps(r) + "\n" for r in rows))


if __name__ == "__main__":
    main()
