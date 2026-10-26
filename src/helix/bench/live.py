"""Live runs: real agents, every condition on the same cases. Costs money; see budget.py for the cap.

    HELIX_KEY_FILE=... python -m helix.bench.live --split dev --limit 1 --conditions independent
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

from .agent import EFFORT, MAX_COST, MAX_TURNS, MODEL
from .budget import SHARES, BudgetExceeded, Ledger, Share, load_key
from .cases import ROOT, SPLITS, Case, build_branches, check_seal, commit_all, git, load_cases, merge
from .conditions import CONDITIONS, MAX_ROUNDS, VARIANTS, head_of
from .provenance import SPLIT, versions
from .runner import commit_box, pytest_in, suite
from .stats import SEED
from .validate import fingerprint

RUNS = ROOT / "live" / "runs.jsonl"
PATCHES = ROOT / "live" / "patches"
PATIENCE = 0.01  # USD that must be left per remaining run before another case is started


def _is_test_file(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return path.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py"
                                     or "/tests/" in f"/{path}" or "/testing/" in f"/{path}")


@lru_cache(None)
def reference_tests(case: Case) -> dict[str, bytes]:
    """The base repository's test files and test settings as the reference reconciliation leaves them.

    A task may have to update existing tests, so the versions of the base cannot judge the result, and
    those the agents wrote must not.
    """
    with tempfile.TemporaryDirectory(prefix="bench-ref-") as t:
        repo = Path(t).resolve() / "repo"
        shas = build_branches(case, repo)
        names = git(repo, "ls-tree", "-r", "--name-only", "-z", shas["base"]).stdout.decode().split("\0")
        merged, _ = merge(repo, shas["a"], shas["b"])
        git(repo, "checkout", "-q", "--detach", merged)
        if patch := case.patch("reconcile").strip():
            git(repo, "apply", "--index", "-", input=patch + b"\n")
            commit_all(repo, "reconcile")
        return {n: (repo / n).read_bytes() for n in names
                if n and (_is_test_file(n) or n in ("pytest.ini", "pyproject.toml", "tox.ini", "setup.cfg")) and (repo / n).is_file()}


def judge(case: Case, repo: Path, sha: str, sides: tuple[str, ...], suite: bool = True) -> dict[str, dict]:
    """Outcomes of the graders' tests on a commit. Agents never see these files."""
    with commit_box(repo, sha) as box:
        out, targets = {}, []
        reference = reference_tests(case)
        for name, data in reference.items():
            p = box / "tree" / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.unlink(missing_ok=True)
            p.write_bytes(data)
            if name.rsplit("/", 1)[-1].startswith("test_"):
                targets.append(name)
        if suite and targets:
            r = pytest_in(box, targets)
            out["suite"] = {"ok": r.ok, "failed": r.failed, "passed": [k for k, v in r.outcomes.items() if v == "passed"]}
        for side in sides:
            p = box / "tree" / case.test_path(side)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.unlink(missing_ok=True)
            p.write_text(case.test_source(side))
            r = pytest_in(box, [case.test_path(side)])
            out[side] = {"ok": r.ok, "failed": r.failed, "passed": [k for k, v in r.outcomes.items() if v == "passed"]}
        return out


@lru_cache(None)
def conflict_tests(case_id: str) -> frozenset[str]:
    """Conf_T of the protocol: the tests that pass with either reference patch and fail with both, from the validation."""
    for f in sorted((ROOT / "results").glob("validation*.json")):
        for r in json.loads(f.read_text()):
            if r["id"] == case_id:
                return frozenset(r["interference"])
    raise KeyError(f"{case_id} was not validated")


def test_gap(case: Case, cond, solo: dict) -> dict:
    """Did the changes collide as each agent first finished them, and would the tests a team has notice?

    A team has the repository's tests and those the agents wrote. This runs after the condition is over and only measures.
    """
    commits = {s: w.solo for s, w in cond.workers.items()}
    if None in commits.values():
        return {"arose": None}
    merged, _ = merge(cond.repo, commits["a"], commits["b"])
    if merged is None:
        return {"arose": None, "textual": True}
    graded = judge(case, cond.repo, merged, case.graders, suite=False)
    broken = [t for s in "ab" for t in solo[s]["passed"] if t not in graded[s]["passed"]]
    if "hidden" in case.graders and not graded["hidden"]["ok"]:  # interference only if it passes on either side alone
        alone = [set(judge(case, cond.repo, sha, ("hidden",), suite=False)["hidden"]["passed"]) for sha in commits.values()]
        broken += sorted((alone[0] & alone[1]) - set(graded["hidden"]["passed"]))
    if not broken:
        return {"arose": False}

    def failing(sha: str) -> tuple[bool, set[str]]:
        r = suite(cond.repo, cond.base, sha)
        return r.ok, set(r.failed)

    alone = [failing(sha) for sha in commits.values()]
    ok, together = failing(merged)
    new = together - alone[0][1] - alone[1][1]
    return {"arose": True, "broken": broken, "caught": bool(new) or (not ok and not together and all(x[0] for x in alone)),
            "failing_visible": sorted(new)[:10]}


def collision(case: Case, cond, final: str, graded: dict, landed: bool) -> dict:
    """Did the two agents' own patches conflict, and did a conflict land? The definition is in benchmark/README.md, 2026-12-26, "What became of the conflicts".

    ``solo`` in ``test_gap`` may already contain the other side's change if it was merged in while the agent worked.
    Here such a side is represented by its last content before that merge, which is usually unfinished.
    """
    repo, hidden = cond.repo, "hidden" in case.graders

    def apart(sha: str) -> bool:
        return git(repo, "merge-base", sha, final).stdout.decode().strip() == cond.base

    own: dict[str, str] = {}
    unfinished = []
    for s, w in cond.workers.items():
        if w.solo and apart(w.solo):
            own[s] = w.solo
            continue
        unfinished.append(s)
        if early := [i["mine"] for i in cond.invalidations if i["side"] == s and apart(i["mine"])]:
            own[s] = early[-1]
    known = conflict_tests(case.id)
    out: dict = {"arose": None, "textual": False, "broken": [], "unfinished": unfinished, "landed_broken": None, "visible_ok": None}
    good: set[str] = set()  # tests that pass without the other change
    if len(own) == 2:
        alone = {s: judge(case, repo, sha, (s, *(["hidden"] if hidden else [])), suite=False) for s, sha in own.items()}
        good = {t for s in "ab" for t in alone[s][s]["passed"]}
        if hidden:
            good |= set(alone["a"]["hidden"]["passed"]) & set(alone["b"]["hidden"]["passed"])
        merged, _ = merge(repo, own["a"], own["b"])
        if merged is None:
            out["textual"] = True
        else:
            out["broken"] = sorted(good - {t for r in judge(case, repo, merged, case.graders, suite=False).values() for t in r["passed"]})
            if out["broken"]:
                out["arose"] = True
            elif not unfinished and known <= good:  # otherwise the tests that would show it cannot tell
                out["arose"] = False
    if landed:
        passed = {t for s in case.graders for t in graded[s]["passed"]}
        out["landed_broken"] = sorted((good | (known if unfinished else set())) - passed)
        out["visible_ok"] = suite(repo, cond.base, final).ok
    return out


def keep_patches(case: Case, cond, seed: int, folder: Path) -> str:
    """Every version of the agents' work as a patch against the base, for later studies. Returns the file's name."""
    repo = cond.repo
    versions = {f"{kind}_{s}": getattr(w, kind) for s, w in cond.workers.items() for kind in ("solo", "last")}
    versions |= {f"{i['side']}_{n}_{i['how'].split(':')[0]}_{x}": i[x] for n, i in enumerate(cond.invalidations) for x in ("mine", "other")}
    versions["final"] = head_of(repo)
    text = {k: git(repo, "diff", "--binary", "--full-index", cond.base, sha).stdout.decode(errors="surrogateescape") for k, sha in versions.items() if sha}
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{case.id}--{cond.name}--{seed}--{time.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:6]}.json"
    path.write_text(json.dumps({"case": case.id, "fingerprint": fingerprint(case), "condition": cond.name, "seed": seed, "model": MODEL, "effort": EFFORT,
                                "base": cond.base, "states": {s: w.state for s, w in cond.workers.items()}, "patches": text}) + "\n")
    return path.name


_TEST = re.compile(r"^\s*(?:async\s+)?def (test_\w+)", re.M)


def outcome_of_request(repo: Path, req: dict, alone: str | None = None) -> dict:
    """What a requested test was worth: tests added, and whether they fail on the combination as it was when asked.

    The agent may have repaired the code in the same round, so its new test files are run on the earlier code. ``alone`` is
    the agent's own version before the merge: a test that fails even there blames nothing on the combination.
    """
    if "after" not in req:
        return {**req, "finished": False}

    def tests(sha: str) -> dict[str, bytes]:
        names = git(repo, "ls-tree", "-r", "--name-only", "-z", sha).stdout.decode().split("\0")
        return {n: git(repo, "show", f"{sha}:{n}").stdout for n in names if n and _is_test_file(n)}

    def functions(files: dict[str, bytes]) -> set[tuple[str, str]]:
        return {(f, t) for f, data in files.items() for t in _TEST.findall(data.decode(errors="replace"))}

    old, new = tests(req["before"]), tests(req["after"])
    added = functions(new) - functions(old)
    out = {**req, "finished": True, "tests_added": len(added), "found": False, "passes_alone": None}

    def failing(sha: str) -> tuple[set[str], set[str]]:
        with commit_box(repo, sha) as box:
            for f in new:
                p = box / "tree" / f
                p.parent.mkdir(parents=True, exist_ok=True)
                p.unlink(missing_ok=True)
                p.write_bytes(new[f])
            r = pytest_in(box, sorted({f for f, _ in added}))
        wanted = {t for _, t in added}
        return tuple({t.split("::")[-1].split("[")[0] for t, o in r.outcomes.items() if o == state} & wanted for state in ("failed", "passed"))

    if added:
        out["found"] = bool(failing(req["before"])[0])
        if alone:
            bad, good = failing(alone)
            out["passes_alone"] = bool(good) and not bad
    return out


def order_of(case: Case) -> str:
    """Which task goes first when work is sequential: fixed per case, balanced over cases."""
    return "ab" if hashlib.sha256(case.id.encode()).digest()[0] % 2 else "ba"


def one(case: Case, name: str, seed: int, ledger: Ledger, patches: Path = PATCHES) -> dict:
    with tempfile.TemporaryDirectory(prefix="bench-live-") as t:
        cond = {**CONDITIONS, **VARIANTS}[name](case, Path(t).resolve(), ledger, order_of(case))
        cond.name = name
        load = [round(os.getloadavg()[0], 1)]
        try:
            wall = cond.run()
            load.append(round(os.getloadavg()[0], 1))
            verify, basis, coverage = cond.verification_seconds(), cond.verification_basis(), cond.pair_coverage()
        finally:
            cond.close()
        ws, repo = cond.workers, cond.repo
        kept = keep_patches(case, cond, seed, patches)  # first, so that a fault in the grading cannot lose what was paid for
        final = git(repo, "rev-parse", "main").stdout.decode().strip()
        graded = judge(case, repo, final, case.graders)
        landed = all(w.state == "landed" for w in ws.values())
        solo, regressions = {}, []
        for side, w in ws.items():
            if w.solo is None:
                continue
            solo[side] = judge(case, repo, w.solo, (side,), suite=False)[side]
            if landed:
                bad = set(graded[side]["failed"]) or (set() if graded[side]["ok"] else set(solo[side]["passed"]))
                regressions += sorted(bad & set(solo[side]["passed"]))
        judged = []
        for inv in cond.invalidations:
            merged, _ = merge(repo, inv["other"], inv["mine"])
            fine = merged is not None and all(r["ok"] for r in judge(case, repo, merged, case.graders).values())
            judged.append({"side": inv["side"], "how": inv["how"], "finished": inv["finished"], "unnecessary": fine})
        return {
            "case": case.id, "repo": case.repo, "label": case.label, "split": case.split, "category": case.category, "task_key": case.task_key,
            "fingerprint": fingerprint(case), "condition": name, "seed": seed, "model": MODEL, "effort": EFFORT,
            "limits": {"turns": MAX_TURNS, "usd": MAX_COST, "rounds": MAX_ROUNDS},
            "date": time.strftime("%Y-%m-%dT%H:%M:%S"), "invalid": cond.broken,
            "complete": landed and all(r["ok"] for r in graded.values()), "landed": landed,
            "graded": {k: {"ok": v["ok"], "failed": v["failed"][:20]} for k, v in graded.items()},
            "conflict_tests_failed": sorted(conflict_tests(case.id) - {t for v in graded.values() for t in v["passed"]}),
            "solo_ok": {k: v["ok"] for k, v in solo.items()}, "regressions": regressions,
            "patches": kept, "collision": collision(case, cond, final, graded, landed), "test_gap": test_gap(case, cond, solo), "requests": [outcome_of_request(repo, q, cond.workers[q["side"]].solo) for q in cond.requests],
            "pair_coverage": coverage, "clearing_rule": cond.ws.manager.config.clearing_rule if getattr(cond, "ws", None) else None,
            "reports": cond.reports, "messages": cond.messages, "invalidations": judged, "conflicts": list(getattr(cond, "seen", {}).values()),
            "modes": getattr(cond, "modes", None), "plans": getattr(cond, "plans", None),
            "wall_seconds": round(wall, 2), "load_average": load, "cpus": os.cpu_count(), "verification_seconds": round(verify, 2), "verification_basis": basis,
            "agents": {s: {"state": w.state, "reason": w.reason[:500], "rounds": w.rounds, "seconds": round(w.seconds, 2),
                           "usage": {**vars(w.agent.usage), "tokens": w.agent.usage.tokens}, "first_done": w.first_done,
                           "test_runs": w.agent.test_runs, "test_seconds": round(w.agent.test_seconds, 2),
                           "log": w.agent.log} for s, w in ws.items()},
        }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--split", choices=SPLITS, required=True)
    ap.add_argument("--conditions", nargs="+", default=list(CONDITIONS))
    ap.add_argument("--cases", nargs="*", default=[])
    ap.add_argument("--limit", type=int, help="only the first n cases of the fixed random order")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--jobs", type=int, default=1, help="pairs at the same time")
    ap.add_argument("--stop-at", type=float, default=3.60, help="start no case once this many USD are spent; the cap itself is fixed")
    ap.add_argument("--share", choices=SHARES, help="charge the part of the budget set aside for this comparison as well")
    ap.add_argument("--labels", nargs="+", default=["conflict", "control", "joint"])
    ap.add_argument("--costs-only", action="store_true", help="print cost, not outcomes (for planning)")
    ap.add_argument("--out", type=Path, default=RUNS)
    args = ap.parse_args()
    if "helix_lean" in args.conditions and args.split.startswith("dev") and args.share != "lean":
        ap.error("development runs of helix_lean belong to the comparison with --share lean")
    load_key()  # fail early
    if args.split == "blind":
        check_seal()
    version = versions()
    if not args.split.startswith("dev") and json.loads(SPLIT.read_text()).get("scoring_code") != version:
        raise SystemExit("the code is not the version frozen for scoring")
    cases = [c for c in load_cases(args.split, args.cases) if c.label in args.labels]
    random.Random(SEED).shuffle(cases)
    done = [json.loads(line) for line in args.out.read_text().splitlines()] if args.out.exists() else []
    have = {(r["case"], r["condition"], r["seed"]) for r in done if {k: r[k] for k in version} == version and not r["invalid"]}
    ledger, lock, stop = Share(args.share) if args.share else Ledger(), threading.Lock(), threading.Event()
    total = ledger.whole if args.share else ledger
    args.out.parent.mkdir(exist_ok=True)

    def go(job: tuple[Case, str]) -> None:
        case, name = job
        if stop.is_set():
            return
        try:
            row = {**version, **one(case, name, args.seed, ledger)}
        except BudgetExceeded:
            stop.set()
            return
        if "BudgetExceeded" in row["invalid"]:
            stop.set()
        with lock:
            with open(args.out, "a") as f:
                f.write(json.dumps(row) + "\n")
            usd = sum(a["usage"]["usd"] for a in row["agents"].values())
            print(f"{case.id:28} {name:22} {'-' if args.costs_only else 'complete' if row['complete'] else 'FAILED  '} {row['wall_seconds']:6.0f}s "
                  f"{usd:.4f} USD, total {total.spent():.3f} {row['invalid']}", flush=True)

    for case in cases[: args.limit]:
        jobs = [(case, n) for n in args.conditions if (case.id, n, args.seed) not in have]
        random.Random(f"{SEED}:{case.id}:{args.seed}").shuffle(jobs)
        if jobs and min(args.stop_at - total.spent(), ledger.left()) < PATIENCE * len(jobs):
            print("not enough budget left for this case in every condition")
            break  # whole cases are dropped, never the runs of one condition
        with ThreadPoolExecutor(args.jobs) as pool:
            list(pool.map(go, jobs))
        if stop.is_set():
            break
        if versions() != version and not args.costs_only:
            raise SystemExit("the code changed; stopping, because results of two versions cannot be combined")


if __name__ == "__main__":
    main()
