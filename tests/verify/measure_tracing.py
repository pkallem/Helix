"""What does looking for interactions cost? Same samples as measure_selection.py.

    .venv/bin/python tests/verify/measure_tracing.py          # writes tracing_measurements.json

Pairs are (callee, caller) edges that the independent tracer of engine_accuracy.py saw in the package, so
each of them is known to be executed by some test. Reported: test time without tracing, with coverage, and
with coverage plus the pairs (three alternating runs each, the minimum), and how many pairs were found.
"""

import json
import os
import random
import shutil
import sys
import tempfile
from pathlib import Path

from measure_selection import ea, oracle

from helix.core.models import InteractionCoverage
from helix.core.store import Store
from helix.verify import Verifier, VerifyConfig
from helix.verify.interactions import Locator
from helix.verify.runner import Plan
from helix.verify.static import StaticChecker


def measure(name: str, top: Path, count: int = 20) -> dict:
    import importlib.util

    from conftest import Repo

    spec, repo = ea.SAMPLES[name], Repo(top)
    shutil.copytree(Path(importlib.util.find_spec(name).origin).parent, repo.root / name, ignore=shutil.ignore_patterns("__pycache__"))
    left = [str(p.relative_to(repo.root)) for p in (repo.root / name).rglob("test_*.py") if p.name not in spec["tests"]]
    head = repo.commit({"conftest.py": f"collect_ignore = {left!r}\n"})
    truth = oracle(repo.root, name, top / "trace.json")
    edges = sorted({(b, a) for a, b, how, _ in truth["pairs"]
                    if how == "direct" and "|" not in a and f"/{spec['dir']}/" not in a + b and a in truth["ran"] and b in truth["ran"]})  # fmt: skip
    v = Verifier(repo.root, Store(), None, VerifyConfig(policy="full"))
    runner = v._runner(v._settings(head)[0])
    locator = Locator(StaticChecker(v.trees, []), head)
    random.Random(1).shuffle(edges)
    chosen = [(c, r, w) for c, r in edges if (w := locator.locate(c, r))][:count]
    plans = {"plain": Plan(None, []), "coverage": Plan(None, [], cover=True),
             "coverage_and_pairs": Plan(None, [], cover=True, watch=[w for _, _, w in chosen])}  # fmt: skip
    v._execute(runner, head, "warm-up", plans["plain"])
    times: dict[str, list[float]] = {k: [] for k in plans}
    changed: set[str] = set()
    baseline = None
    for _ in range(3):
        for k, plan in plans.items():
            run = v._execute(runner, head, k, plan)
            times[k].append(run.result.seconds)
            baseline = baseline or dict(run.status)
            changed |= {t for t in baseline.keys() | run.status.keys() if baseline.get(t) != run.status.get(t)}
    a, b = repo.tx({"x_new.py": ""}), repo.tx({"y_new.py": ""})
    r = v.verify_pair(a, b, interactions=[InteractionCoverage(writer_tx=a.id, reader_tx=b.id, changed_symbol=c, reader_symbol=x) for c, x, _ in chosen])
    v.close()
    return {"tests": len(baseline or {}), "executed_edges": len(edges), "pairs_watched": len(chosen),
            "seconds_min_of_3": {k: min(t) for k, t in times.items()}, "outcomes_changed_by_tracing": sorted(changed),
            "covered": sum(i.covered is True for i in r.interactions), "wrongly_refuted": [f"{i.reader_symbol} -> {i.changed_symbol}" for i in r.interactions if i.covered is False],
            "undecided": [f"{i.reader_symbol} -> {i.changed_symbol}" for i in r.interactions if i.covered is None],
            "notes": [n for n in r.notes if "interaction" in n], "verdict": r.verdict, "load": round(os.getloadavg()[0], 1)}  # fmt: skip


def main() -> None:
    out = {"load_at_start": round(os.getloadavg()[0], 1), "packages": {}}
    for name in sys.argv[1:] or ea.SAMPLES:
        with tempfile.TemporaryDirectory(prefix="measure-") as d:
            out["packages"][name] = measure(name, Path(d).resolve())
    Path(__file__).with_name("tracing_measurements.json").write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
