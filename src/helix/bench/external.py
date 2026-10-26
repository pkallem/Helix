"""Adapter for CooperBench (MIT, arXiv 2601.13295): feature pairs carved out of one real pull request.

Only pairs whose gold patches merge cleanly in Git are of interest here, and only the pure Python
repositories that run without the published Docker images (click and jinja: 84 clean pairs). The
data set does not say whether such a pair works when merged, so the label is established by running
both features' tests on the merge. Usage: python -m helix.bench.external
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .cases import ROOT, commit_all, git, merge
from .runner import commit_box, pytest_in

SOURCE = "https://github.com/cooperbench/CooperBench"
COMMIT = "5dc92519f5970f441063af6370fd46c52fc7cb6f"
TASKS = ("pallets_click_task/task2800", "pallets_click_task/task2956",
         "pallets_jinja_task/task1559", "pallets_jinja_task/task1621")
OUT = ROOT / "external" / "cooperbench.json"


def dataset() -> Path:
    dest = ROOT / ".cache" / f"cooperbench-{COMMIT[:12]}"
    if not dest.exists():
        tmp = dest.with_suffix(".tmp")
        tmp.mkdir(parents=True)
        git(tmp, "init", "-q")
        git(tmp, "sparse-checkout", "set", "dataset/pallets_click_task", "dataset/pallets_jinja_task")
        git(tmp, "fetch", "-q", "--depth", "1", "--filter=blob:none", SOURCE, COMMIT)
        git(tmp, "remote", "add", "origin", SOURCE)
        git(tmp, "config", "remote.origin.promisor", "true")
        git(tmp, "checkout", "-q", COMMIT)
        tmp.rename(dest)
    return dest / "dataset"


def python() -> str:
    """Interpreter with the few packages the two repositories need; the project's own venv stays as it is."""
    venv = ROOT / ".cache" / "external-venv"
    exe = venv / "bin" / "python"
    if not exe.exists():
        subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
        subprocess.run([str(exe), "-m", "pip", "install", "-q", "pytest==9.2.0", "markupsafe==3.0.3", "trio==0.32.0"],
                       check=True)
    return str(exe)


def base_repo(task: str, dest: Path) -> str:
    setup = (dataset() / task / "setup.sh").read_text()
    sha = re.search(r'BASE_COMMIT="([0-9a-f]{40})"', setup)[1]
    url = re.search(r"git clone (https://github\.com/[\w./-]+)", setup)[1]
    cache = ROOT / ".cache" / "repos" / f"ext-{sha[:12]}"
    if not cache.exists():
        cache.mkdir(parents=True)
        git(cache, "init", "-q", "-b", "main")
        git(cache, "fetch", "-q", "--depth", "1", url, sha)
        git(cache, "checkout", "-q", "-B", "main", "FETCH_HEAD")
    subprocess.run(["git", "clone", "-q", "--no-hardlinks", str(cache), str(dest)], check=True, capture_output=True)
    config = dest / "pytest.ini"  # the upstream settings turn warnings of newer Python versions into errors
    config.write_text("[pytest]\ntestpaths = tests\npythonpath = src\n")
    return commit_all(dest, "benchmark configuration")


def clean_pairs(task: str) -> list[tuple[int, int]]:
    rows = json.loads((dataset() / "gold_conflict_report.json").read_text())["all_results"]
    repo, num = task.split("/task")
    return [(r["f1"], r["f2"]) for r in rows
            if r["repo"] == repo and str(r["task_id"]) == num and not r["has_conflict"] and not r["error"]]


def apply_patch(tree: Path, patch: Path) -> bool:
    for extra in ([], ["--3way"]):
        if git(tree, "apply", "--index", "--ignore-whitespace", *extra, str(patch), check=False).returncode == 0:
            return True
    return False


def build_task(task: str, dest: Path) -> dict:
    """Repository with one branch per feature: {"base": sha, "features": {number: sha}}."""
    shas = {"base": base_repo(task, dest), "features": {}}
    for n in sorted({n for pair in clean_pairs(task) for n in pair}):
        git(dest, "checkout", "-q", "-B", f"f{n}", shas["base"])
        if apply_patch(dest, dataset() / task / f"feature{n}" / "feature.patch"):
            shas["features"][n] = commit_all(dest, f"feature {n}")
        else:
            git(dest, "reset", "-q", "--hard")
    git(dest, "checkout", "-q", "--detach", shas["base"])
    return shas


def _run_feature_tests(repo: Path, task: str, sha: str, n: int) -> dict[str, str] | None:
    """Outcomes of feature n's hidden tests on a commit, or None if its test patch does not apply."""
    patch = dataset() / task / f"feature{n}" / "tests.patch"
    with commit_box(repo, sha) as box:
        tree = box / "tree"
        git(tree, "init", "-q")  # git apply needs an index for its three-way fallback
        commit_all(tree, "tree")
        if not apply_patch(tree, patch):
            return None
        files = sorted(set(re.findall(r"^\+\+\+ b/(tests/\S+\.py)$", patch.read_text(), re.M)))
        return pytest_in(box, files, python=python()).outcomes or None


def label_task(task: str, jobs: int = 3) -> list[dict]:
    with tempfile.TemporaryDirectory(prefix="bench-ext-") as t:
        repo = Path(t).resolve() / "repo"
        shas = build_task(task, repo)
        feats = shas["features"]
        with ThreadPoolExecutor(jobs) as pool:
            alone = dict(zip(feats, pool.map(lambda n: _run_feature_tests(repo, task, feats[n], n), feats)))

            def one(pair: tuple[int, int]) -> dict:
                row = {"task": task, "a": pair[0], "b": pair[1], "label": "excluded", "broken": []}
                if any(alone.get(n) is None for n in pair):
                    return {**row, "reason": "a patch does not apply or its tests do not run here"}
                merged, conflicted = merge(repo, feats[pair[0]], feats[pair[1]])
                if merged is None:
                    return {**row, "reason": f"textual conflict in {conflicted}"}
                for n in pair:
                    got = _run_feature_tests(repo, task, merged, n)
                    if got is None:
                        return {**row, "reason": "a test patch does not apply to the merge"}
                    # tests failing without the other feature say nothing about the combination
                    row["broken"] += [f"f{n}:{k}" for k, v in alone[n].items()
                                      if v == "passed" and got.get(k, "failed") == "failed"]
                return {**row, "label": "conflict" if row["broken"] else "compatible"}

            return list(pool.map(one, clean_pairs(task)))


def main() -> None:
    rows = [r for task in TASKS for r in label_task(task)]
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps({"source": SOURCE, "commit": COMMIT, "license": "MIT", "pairs": rows}, indent=1) + "\n")
    counts: dict = defaultdict(lambda: defaultdict(int))
    for r in rows:
        counts[r["task"]][r["label"]] += 1
    print(json.dumps(counts, indent=1))


if __name__ == "__main__":
    main()
