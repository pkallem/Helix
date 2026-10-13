"""How many of the relevant tests does each policy run, and what does it save?

    .venv/bin/python tests/verify/measure_selection.py        # writes selection_measurements.json next to this file

Samples and oracle are those of research/scripts/engine_accuracy.py: its own tracer, independent of ours,
says which tests execute a function. For every function that a test executes, one statement is added to
its body, and each policy is asked which tests to run. Times per test come from one recorded run.
End to end: verify_pair on one such edit and an unrelated new file, with the policies full and selective.
"""

import ast
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "research/scripts"), str(ROOT / "tests/verify")]

import engine_accuracy as ea  # noqa: E402
from conftest import Repo  # noqa: E402

from helix.core.store import Store  # noqa: E402
from helix.genome.engine import GenomeEngine  # noqa: E402
from helix.verify import Verifier, VerifyConfig  # noqa: E402
from helix.verify.coverage import _FP, fingerprint  # noqa: E402
from helix.verify.runner import Plan  # noqa: E402


def mutate(source: bytes, qualname: str) -> bytes | None:
    """The file with one more statement in the named function, or None if it cannot be found."""
    tree = ast.parse(source)
    node: ast.AST = tree
    for part in qualname.split("."):
        node = next((n for n in ast.walk(node) if n is not node and getattr(n, "name", None) == part), None)
        if node is None:
            return None
    if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
        return None
    node.body.append(ast.Expr(ast.Constant(0)))
    return ast.unparse(tree).encode()


def oracle(repo: Path, name: str, out: Path) -> dict:
    env = {**os.environ, "EA_OUT": str(out), "EA_REPO": str(repo), "PYTHONDONTWRITEBYTECODE": "1",
           "PYTHONPATH": f"{repo}:{ROOT / 'research/scripts'}", "JOBLIB_MULTIPROCESSING": "0"}  # fmt: skip
    spec = ea.SAMPLES[name]
    subprocess.run([sys.executable, "-m", "pytest", "-q", "--assert=plain", "-p", "engine_accuracy", "-p", "no:cacheprovider",
                    "--rootdir", str(repo), *[f"{name}/{spec['dir']}/{t}" for t in spec["tests"]]],
                   cwd=repo, env=env, capture_output=True, timeout=300)  # fmt: skip
    return json.loads(out.read_text())


def measure(name: str, top: Path) -> dict:
    import importlib.util

    spec = ea.SAMPLES[name]
    repo = Repo(top)
    shutil.copytree(Path(importlib.util.find_spec(name).origin).parent, repo.root / name, ignore=shutil.ignore_patterns("__pycache__"))
    # Left-out test files stay importable, because others use their helpers, but are not collected.
    left = [str(p.relative_to(repo.root)) for p in (repo.root / name).rglob("test_*.py") if p.name not in spec["tests"]]
    head = repo.commit({"conftest.py": f"collect_ignore = {left!r}\n"})
    truth = oracle(repo.root, name, top / "trace.json")
    store = Store()
    engine = GenomeEngine(repo.root, store)
    v = Verifier(repo.root, store, engine, VerifyConfig(policy="selective"))
    runner = v._runner(v._settings(head)[0])
    bare = v._execute(runner, head, "warm-up", Plan(None, None))
    bare = v._execute(runner, head, "plain", Plan(None, None))
    run = v._execute(runner, head, "coverage", Plan(None, None, cover=True))
    v._learn(runner, head, run, full=True)
    coverage, trees = v._coverage(runner), v.trees
    seconds: dict[str, float] = {}
    for o in run.result.outcomes:
        t = o.node_id.split("[")[0]
        seconds[t] = seconds.get(t, 0) + o.seconds
    tests = set(truth["tests"]) & set(seconds)
    files = trees.files(head)
    blobs = trees.blobs(list(files.values()))
    snap = engine.snapshot(head)
    real_files = trees.files
    rows = {k: {"pairs": 0, "hit": 0, "none": 0, "all": 0, "tests": [], "time": []} for k in ("static", "coverage", "both")}
    assert tests, (len(truth["tests"]), truth["tests"][:3], list(seconds)[:3], run.result.log_tail[-1500:])
    skipped, slow, functions, example = 0, 0.0, 0, None
    for fid, by in sorted(truth["ran"].items()):
        by = set(by) & tests
        path, _, qual = fid.partition("::")
        if re.search(r"/tests?/", fid) or not by or fid not in snap.nodes:
            continue
        text = mutate(blobs[files[path]], qual) if path in files else None
        if text is None:
            skipped += 1
            continue
        functions += 1
        coverage._put(_FP, "mutant", fingerprint(text))
        trees.files = lambda c, path=path: {**real_files(head), path: "mutant"}
        t0 = time.perf_counter()
        chosen, unknown = coverage.select("mutant", sorted(tests))
        slow += time.perf_counter() - t0
        trees.files = real_files
        got = engine.tests_for(snap, [fid])
        whole = {x for x in got if "::" not in x}
        static = {t for t in tests if t in got or t.split("::")[0] in whole}
        picks = {"static": static, "coverage": set(chosen) | set(unknown)}
        picks["both"] = picks["static"] | picks["coverage"]
        for k, pick in picks.items():
            r = rows[k]
            r["pairs"] += len(by)
            r["hit"] += len(by & pick)
            r["none"] += not by & pick
            r["all"] += by <= pick
            r["tests"].append(len(pick) / len(tests))
            r["time"].append(sum(seconds[t] for t in pick) / sum(seconds[t] for t in tests))
        if example is None or abs(rows["both"]["tests"][-1] - 0.15) < abs(example[0] - 0.15):
            example = (rows["both"]["tests"][-1], path, text)
    stored = [coverage._get(coverage.ns, t) for t in tests]
    out = {
        "functions": functions, "functions_skipped": skipped, "test_functions": len(tests),
        "always_selected_tests": sum(1 for e in stored if e and e["opaque"]), "without_record": sum(1 for e in stored if not e),
        "suite_seconds": {"plain": bare.result.seconds, "recording_coverage": run.result.seconds},
        "select_seconds_per_edit": round(slow / functions, 3),
        "policies": {k: {
            "relevant_tests_chosen": round(r["hit"] / r["pairs"], 4), "pairs": r["pairs"],
            "functions_with_none_chosen": r["none"], "functions_with_all_chosen": r["all"],
            "mean_share_of_tests_run": round(statistics.mean(r["tests"]), 3),
            "median_share_of_test_time": round(statistics.median(r["time"]), 3),
            "mean_share_of_test_time": round(statistics.mean(r["time"]), 3)} for k, r in rows.items()},
    }  # fmt: skip
    a, b = repo.tx({}), repo.tx({"unrelated.py": "U = 1\n"})
    (Path(a.worktree) / example[1]).write_bytes(example[2])
    out["end_to_end"] = {"share_of_tests": round(example[0], 3)}
    for policy in ("full", "selective"):
        v.config.policy = policy
        r = v.verify_pair(a, b)
        out["end_to_end"][policy] = {"seconds": r.seconds, "verdict": r.verdict, "tests": f"{r.selected_tests}/{r.total_tests}",
                                     "load": round(os.getloadavg()[0], 1), "basis": next(n for n in r.notes if n.startswith("basis"))}  # fmt: skip
    v.close()
    return out


def main() -> None:
    result = {"load_at_start": round(os.getloadavg()[0], 1), "cpus": os.cpu_count(), "packages": {}}
    start = time.time()
    for name in sys.argv[1:] or ea.SAMPLES:
        with tempfile.TemporaryDirectory(prefix="measure-") as d:
            result["packages"][name] = measure(name, Path(d).resolve())
    result |= {"seconds": round(time.time() - start, 1), "load_at_end": round(os.getloadavg()[0], 1)}
    Path(__file__).with_name("selection_measurements.json").write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
