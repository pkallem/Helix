"""Runs the study: project funnel, merge selection, sandboxed suites, classification, detector scores.

Every step is checkpointed. Suite results are cached per tree, because neighbouring merges share parents.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import shutil
import sys
import threading
import time
import traceback
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import helix
from helix.conflict.detector import ConflictDetector
from helix.core.gitio import Git, GitError
from helix.core.models import Transaction, TxState
from helix.core.store import Store
from helix.genome.engine import GenomeEngine
from helix.verify.runner import parse_junit
from helix.verify.sandbox import Limits, Sandbox, read_untrusted, tool_grants
from helix.verify.trees import Trees

from . import projects
from .common import CACHE, CAP, DATA, HERE, MIN_ELIGIBLE, MIN_PASSING, MIN_TESTS, SINCE, append, classify, code_changed, is_source, kept_options, load, reproduced, share

HEAD_SECONDS, LIMITS = 90, Limits(timeout=240, cpu_seconds=240, memory_mb=2048, processes=64)
JOBS = 2
_RANK = {"skipped": 0, "passed": 1, "failed": 2, "error": 3}


# --------------------------------------------------------------------------- selection


def both_change_source(git: Git, base: str, sides: list[str]) -> bool:
    for side in sides:
        changed = [(s, new, old or new) for s, new, old in git.changed_files(base, side) if is_source(new) or (old and is_source(old))]
        before, after = git.ls_tree(base), git.ls_tree(side)
        blobs = git.read_blobs([x for _, new, old in changed for x in (before.get(old), after.get(new)) if x])
        if not any(new != old or code_changed(blobs.get(before.get(old)), blobs.get(after.get(new))) for _, new, old in changed):
            return False
    return True


def select(repo: Path, trees: Trees) -> tuple[list[dict], Counter]:
    """Eligible merges, most recent first, and the reasons for excluding the others that were examined."""
    git, out, why, seen = Git(repo), [], Counter(), set()
    log = git.run("log", "--min-parents=2", "--max-parents=2", f"--since={SINCE}", "--date-order", "--format=%H %P %ct", "HEAD")
    for line in log.splitlines():
        if len(out) >= CAP:
            break
        sha, a, b, ts = line.split()
        why["examined"] += 1
        bases = git.run("merge-base", "--all", a, b, check=False).split()
        if len(bases) != 1:
            why["no single merge base"] += 1
            continue
        base = bases[0]
        if base in (a, b):
            why["parents not diverged"] += 1
            continue
        if not both_change_source(git, base, [a, b]):
            why["one side changed no Python source"] += 1
            continue
        merged, conflicts = trees.merge(a, b)
        if conflicts:
            why["textual conflict" if any(c.endswith(".py") for c in conflicts) else "textual conflict outside Python files only"] += 1
            continue
        pair = frozenset((trees.tree(a), trees.tree(b)))
        if pair in seen:
            why["duplicate"] += 1
            continue
        seen.add(pair)
        recorded = trees.tree(sha)
        edited = trees.changed(trees.commit(merged), sha) if recorded != merged else []
        shared = {n for s, n, o in git.changed_files(base, a) if n.endswith(".py")} & {n for s, n, o in git.changed_files(base, b) if n.endswith(".py")}
        out.append({"sha": sha, "date": time.strftime("%Y-%m-%d", time.gmtime(int(ts))), "base": base, "a": a, "b": b, "merged_tree": merged,
                    "recorded_tree": recorded, "edited_files": edited, "file_overlap": len(shared)})  # fmt: skip
    return out, why


# --------------------------------------------------------------------------- execution


class Suite:
    """Runs a project's whole suite on trees, inside the sandbox."""

    def __init__(self, name: str, trees: Trees, env: dict, clear_warnings: bool = False):
        self.name, self.trees, self.env, self.clear = name, trees, env, clear_warnings
        self.sandbox = Sandbox.select(LIMITS, require_isolation=True)
        self.dir = CACHE / "runs" / name
        self.dir.mkdir(parents=True, exist_ok=True)
        self.executed, self._lock = 0, threading.Lock()

    def _generated(self, tree: Path) -> list[str]:
        """Write missing version files, never through a link that the repository contains."""
        done = []
        for rel, text in self.env["generated"].items():
            path = tree / rel
            if not path.parent.is_dir() or path.parent.resolve() != tree.resolve() / os.path.dirname(rel) or os.path.lexists(path):
                continue
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
            with os.fdopen(fd, "w") as f:
                f.write(text)
            done.append(rel)
        return done

    def run(self, tree: str, attempt: int = 0, only: tuple[str, str] | None = None) -> dict:
        """The whole suite; or, with ``only`` = (name, text), one additional test file at the root of the tree."""
        extra = "." + hashlib.sha256("\0".join(only).encode()).hexdigest()[:16] if only else ""
        path = self.dir / f"{tree}{extra}.{attempt}{'.w' if self.clear else ''}.json.gz"
        if path.exists():
            return json.loads(gzip.decompress(path.read_bytes()))
        with self.trees.box(tree) as box:
            work, report = box / "tree", box / "tmp" / "junit.xml"
            blobs = self.trees.files(tree)
            configs = {f: s for f, s in blobs.items() if "/" not in f and f.endswith((".toml", ".ini", ".cfg"))}
            texts = self.trees.blobs(list(configs.values()))
            options = kept_options({f: texts[s].decode(errors="replace") for f, s in configs.items()})
            files = [*blobs, *self._generated(work)]
            if only:
                if os.path.lexists(work / only[0]):
                    raise ValueError(f"the tree has a file {only[0]} already")
                (work / only[0]).write_text(only[1])
                files.append(only[0])
            roots = [str(work / d) for d in ("src", "lib") if (work / d).is_dir()] + [str(work)]
            python = self.env["python"]
            argv = [python, "-m", "pytest", "-p", "no:cacheprovider", "-p", "no:randomly", "-p", "no:xdist", f"--rootdir={work}",
                    f"--junitxml={report}", "-o", "junit_family=xunit1", "-o", "addopts=", *(["-o", "filterwarnings="] if self.clear else []),
                    "--maxfail=0", "--tb=short", "-q", "--continue-on-collection-errors", *options, *([only[0]] if only else [])]  # fmt: skip
            r = self.sandbox.run(argv, box, reads=tool_grants(python), env={"PYTHONPATH": os.pathsep.join(roots), "CI": "1"})
            found = parse_junit(read_untrusted(report), work, files)
        outcomes, messages = {}, {}
        for o in found or []:
            if _RANK[o.outcome] >= _RANK.get(outcomes.get(o.node_id, ""), -1):
                outcomes[o.node_id] = o.outcome
                if o.outcome in ("failed", "error"):
                    messages[o.node_id] = o.message[-600:]
        row = {"tree": tree, "report": found is not None, "timed_out": r.timed_out, "killed": r.killed, "code": r.returncode,
               "options": options, "seconds": round(r.seconds, 1), "outcomes": outcomes, "messages": messages, "tail": r.output[-2500:]}  # fmt: skip
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(gzip.compress(json.dumps(row).encode()))
        tmp.rename(path)
        with self._lock:
            self.executed += 1
        return row


def try_head(name: str, trees: Trees, env: dict, repo: Path) -> tuple[Suite | None, dict]:
    head = trees.tree(Git(repo).head())
    for clear in (False, True):
        suite = Suite(name, trees, env, clear)
        run = suite.run(head)
        good, ran = share(run)
        info = {"head_seconds": run["seconds"], "head_passed": good, "head_failed": ran - good, "filterwarnings_cleared": clear}
        if run["timed_out"] or run["seconds"] > HEAD_SECONDS:
            return None, {**info, "detail": "suite too slow"}
        if run["report"] and good >= MIN_TESTS and good >= MIN_PASSING * ran:
            return suite, {**info, "sandbox": suite.sandbox.describe()}
    reason = "fewer than 20 tests pass" if good < MIN_TESTS else "below 90% passing"
    return None, {**info, "detail": reason if run["report"] else "no report: " + (run["killed"] or run["tail"][-200:])}


# ---------------------------------------------------------------------------- one merge


def counts(run: dict) -> dict:
    c = Counter(run["outcomes"].values())
    return {"passed": c["passed"], "failed": c["failed"] + c["error"], "skipped": c["skipped"], "seconds": run["seconds"], "report": run["report"]}


def judge(m: dict, tree: str, suite: Suite, trees: Trees, pool: ThreadPoolExecutor) -> dict:
    """Classify the combination ``tree`` of the merge's parents, with two more runs if a candidate shows up."""
    ta, tb = trees.tree(m["a"]), trees.tree(m["b"])
    a, b, c = pool.map(suite.run, (ta, tb, tree))
    out = classify(a, b, c)
    if out["class"] == "candidate":
        jobs = [(t, n) for n in (1, 2) for t in (tree, ta, tb)]
        again = list(pool.map(lambda j: suite.run(*j), jobs))
        real = reproduced(out["candidates"], [a, again[1], again[4]], [b, again[2], again[5]], [c, again[0], again[3]])
        out["class"] = "interference" if real else "flaky"
        out["flaky"] = sorted(set(out["candidates"]) - set(real))
        out["interference"] = real
        out["messages"] = {t: c["messages"].get(t) or c["messages"].get(t.split("::")[0], c["tail"][-600:]) for t in real[:10]}
        del out["candidates"]
    return out


def evaluate(m: dict, suite: Suite, trees: Trees, pool: ThreadPoolExecutor) -> dict:
    tree = m["merged_tree"]
    names = {"base": trees.tree(m["base"]), "a": trees.tree(m["a"]), "b": trees.tree(m["b"]), "merge": tree}
    runs = dict(zip(names, pool.map(suite.run, names.values())))
    row = {**m, **judge(m, tree, suite, trees, pool), "runs": {k: counts(r) for k, r in runs.items()}}
    if any(f.endswith(".py") for f in m["edited_files"]):
        row["recorded"] = judge(m, m["recorded_tree"], suite, trees, pool)
        diff = trees.git("diff", trees.commit(tree), trees.tree(m["sha"]), "--", "*.py").decode(errors="replace")
        row["recorded_diff"] = diff[:20000]
    return row


# ----------------------------------------------------------------------------- detector


def score(m: dict, engine: GenomeEngine, detector: ConflictDetector) -> dict:
    """The default detector on base and both parents. It sees no test result and no history."""
    start = time.monotonic()
    snaps = {m["base"]: engine.snapshot(m["base"])}
    txs = []
    for i, side in enumerate("ab"):
        tx = Transaction(id=f"tx_{side}", agent_id=side, title=side, base_commit=m["base"], head_commit=m[side], state=TxState.PROPOSED,
                         created_at=float(i))  # fmt: skip
        snaps[tx.id] = engine.snapshot(m[side])
        txs.append(tx)
    found = sorted(detector.detect(*txs, snaps), key=lambda c: -c.risk)
    return {"risk": max((c.risk for c in found), default=0.0), "findings": len(found), "detected": any(c.status.value == "detected" for c in found),
            "seconds": round(time.monotonic() - start, 2),
            "top": [{"risk": c.risk, "status": c.status.value, "kind": c.kind.value, "symbols": c.symbols[:3],
                     "signals": sorted({s.name for s in c.signals})} for c in found[:3]]}  # fmt: skip


# -------------------------------------------------------------------------------- study


def admit(rank: int, name: str, seen: set[str]) -> dict:
    """Project rules 1 to 8. The row is final once it is written."""
    row = {"rank": rank, "project": name, **projects.screen(name, seen)}
    if "drop" in row:
        return row
    try:
        repo = projects.clone(name, row["url"])
    except GitError as e:
        return {**row, "drop": "metadata", "detail": str(e)[-200:]}
    if repo is None:
        return {**row, "drop": "size"}
    row["head"], row["clone_mb"] = Git(repo).head(), round(projects.megabytes(repo))
    trees = Trees(repo, publish=True)
    try:
        merges, why = select(repo, trees)
        row |= {"eligible": len(merges), "exclusions": dict(why)}
        if len(merges) < MIN_ELIGIBLE:
            return {**row, "drop": "eligible"}
        env = projects.build_env(name, row["version"], Git(repo))
        if "error" in env:
            return {**row, "drop": "environment", "detail": env["error"]}
        row |= {"dropped_requirements": env["dropped"], "generated": sorted(env["generated"]), "packages": env["versions"]}
        suite, info = try_head(name, trees, env, repo)
        row |= info
        return {**row, "selected": merges} if suite else {**row, "drop": "suite"}
    finally:
        trees.close()


def process(row: dict, deadline: float) -> bool:
    """Run every selected merge of an admitted project. False if time ran out first."""
    name = row["project"]
    done = {r["sha"] for r in load("merges") if r["project"] == name}
    todo = [m for m in row["selected"] if m["sha"] not in done]
    if not todo:
        return True
    repo = projects.clone(name, row["url"], row["head"])
    env = projects.build_env(name, row["version"], Git(repo))
    trees = Trees(repo, publish=True)
    try:
        suite = Suite(name, trees, env, row["filterwarnings_cleared"])
        with ThreadPoolExecutor(JOBS) as pool:
            for m in todo:
                if time.time() > deadline:
                    return False
                start, before = time.monotonic(), suite.executed
                again, conflicts = trees.merge(m["a"], m["b"])  # also stores the tree in a fresh clone
                assert again == m["merged_tree"] and not conflicts
                out = evaluate(m, suite, trees, pool)
                append("merges", {"project": name, **out, "wall": round(time.monotonic() - start, 1), "suites_run": suite.executed - before})
                print(f"{time.strftime('%H:%M:%S')} {name} {m['sha'][:10]} {out['class']} {out.get('reason', '')} "
                      f"{time.monotonic() - start:.0f}s", flush=True)  # fmt: skip
    finally:
        trees.close()
    return True


def contained() -> None:
    """Merges whose automatic merge equals one parent's tree: there is nothing to combine, so they cannot interfere."""
    rows = []
    for m in load("merges"):
        row = next(p for p in load("projects") if p["project"] == m["project"] and "selected" in p)
        git = Git(projects.clone(m["project"], row["url"], row["head"]))
        sides = [s for s in "ab" if git.run("rev-parse", m[s] + "^{tree}").strip() == m["merged_tree"]]
        if sides:
            rows.append({"project": m["project"], "sha": m["sha"], "equals": sides})
    (DATA / "contained.jsonl").write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))


def detector_version() -> str:
    """Hash of every module the scores depend on. Other people change them while this study runs."""
    top, h = Path(helix.__file__).parent, hashlib.sha256()
    for f in sorted([*top.glob("core/*.py"), *top.glob("genome/**/*.py"), *top.glob("conflict/*.py")]):
        h.update(f.relative_to(top).as_posix().encode() + f.read_bytes())
    return h.hexdigest()[:16]


def frozen() -> Path:
    """A copy of the current sources, so that scoring for an hour uses one version while others edit the original."""
    dest = CACHE / "frozen" / detector_version()
    if not dest.exists():
        shutil.copytree(Path(helix.__file__).parent, dest / "helix", ignore=shutil.ignore_patterns("__pycache__"))
    return dest


def score_all(only: list[str]) -> None:
    """Score the replayed merges with one version of the detector. Resumable; written to data/ when complete."""
    version = detector_version()
    part = CACHE / f"scores-{version}.jsonl"
    rows = [json.loads(x) for x in part.read_text().splitlines()] if part.exists() else []
    done = {(r["project"], r["sha"]) for r in rows}
    selected = {r["project"]: r for r in load("projects") if "selected" in r}
    wanted = load("merges")
    for name in only or dict.fromkeys(r["project"] for r in wanted):
        repo = projects.clone(name, selected[name]["url"], selected[name]["head"])
        store = Store(CACHE / "genome" / f"{name}-{version}.db")
        engine = GenomeEngine(repo, store)
        detector = ConflictDetector(engine, store)
        for m in wanted:
            if m["project"] == name and (name, m["sha"]) not in done:
                try:
                    got = score(m, engine, detector)
                except Exception as e:  # a crash is a result about the detector: recorded, and counted apart
                    where = traceback.extract_tb(e.__traceback__)[-1]
                    got = {"crash": f"{type(e).__name__}: {e} ({Path(where.filename).name}:{where.lineno})"[:300]}
                row = {"project": name, "sha": m["sha"], "code": version, **got}
                with part.open("a") as f:
                    f.write(json.dumps(row, sort_keys=True) + "\n")
        store.close()
        print(f"{time.strftime('%H:%M:%S')} scored {name}", flush=True)
    rows = [json.loads(x) for x in part.read_text().splitlines()]
    if {(r["project"], r["sha"]) for r in rows} == {(r["project"], r["sha"]) for r in wanted}:
        rows.sort(key=lambda r: (r["project"], r["sha"]))
        # The first scoring stays what the main table shows; a later version gets a file of its own beside it.
        first = DATA / "detector.jsonl"
        used = {json.loads(x)["code"] for x in first.read_text().splitlines()} if first.exists() else {version}
        (first if version in used else DATA / f"detector-{version}.jsonl").write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--projects", type=int, default=10**6, help="stop after this many admitted projects")
    p.add_argument("--usable", type=int, default=400, help="stop at the first project boundary with this many usable merges")
    p.add_argument("--minutes", type=float, default=360)
    p.add_argument("--score", action="store_true", help="only score the replayed merges with the detector")
    p.add_argument("--only", nargs="*", default=[], help="with --score: these projects")
    args = p.parse_args()
    if args.score:
        source = frozen()
        if not Path(helix.__file__).is_relative_to(source):
            os.environ["PYTHONPATH"] = f"{source}{os.pathsep}{HERE.parent}"
            os.execv(sys.executable, [sys.executable, "-m", "realmerges.study", *sys.argv[1:]])
        return score_all(args.only)
    deadline = time.time() + args.minutes * 60
    known = {r["project"]: r for r in load("projects")}
    admitted, seen = 0, set()
    for rank, name in enumerate(projects.frame(), 1):
        usable = sum(r["class"] != "unusable" for r in load("merges"))
        if admitted >= args.projects or usable >= args.usable or time.time() > deadline:
            break
        row = known.get(name)
        if row is None:
            start = time.monotonic()
            row = admit(rank, name, seen)
            row["admit_seconds"] = round(time.monotonic() - start)
            append("projects", row)
            print(f"{time.strftime('%H:%M:%S')} rank {rank} {name}: {row.get('drop') or 'ADMITTED'} {row.get('detail', '')[:150]!r}", flush=True)
            if "drop" in row:
                projects.forget(name)
        if row.get("url"):
            seen.add(row["url"])
        if "drop" not in row:
            admitted += 1
            if not process(row, deadline):
                break
    print(f"admitted {admitted}, usable merges {sum(r['class'] != 'unusable' for r in load('merges'))}")


if __name__ == "__main__":
    main()
