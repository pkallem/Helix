"""Benchmark cases: loading them and turning them into Git repositories.

A case directory holds ``case.json``, the reference patches ``a.patch``, ``b.patch`` and
``reconcile.patch`` (applied on top of the merge of A and B), ``tests/{a,b}.py`` and, where the two
sides' own tests do not cover the integration, ``tests/hidden.py``.

Labels: ``conflict`` is interference (a test that passes on each side alone fails on the merge), ``joint``
is a requirement that needs both changes and that neither side meets alone, ``control`` is compatible.
Agents only ever see the task text and the base repository.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3] / "benchmark"
BLIND = ROOT / "cases-blind"  # written by an author who had not seen the detector; the same format
DEV2 = ROOT / "cases-dev2"  # more development cases, by another author; never part of a reported comparison
SPLITS = ("dev", "dev2", "heldout", "blind")
CATEGORIES = ("api_change", "db_schema", "concurrent_features", "refactor_feature", "configuration",
              "shared_utility", "contradictory_rules")
_ENV = {  # fixed identity and dates make every generated commit id reproducible
    "GIT_AUTHOR_NAME": "bench", "GIT_AUTHOR_EMAIL": "bench@example.invalid",
    "GIT_COMMITTER_NAME": "bench", "GIT_COMMITTER_EMAIL": "bench@example.invalid",
    "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z", "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z",
    "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C",
}


@dataclass(frozen=True)
class Case:
    id: str
    repo: str
    category: str
    label: str  # conflict | joint | control
    split: str  # one of SPLITS
    title_a: str
    task_a: str
    title_b: str
    task_b: str
    why: str
    dir: Path

    @property
    def synthetic(self) -> bool:
        return repos(self.split)[self.repo]["kind"] == "synthetic"

    @property
    def task_key(self) -> str:
        """Cases that share a task are related; matched controls reuse task B of a conflict."""
        return hashlib.sha256(self.task_b.encode()).hexdigest()[:12]

    def patch(self, name: str) -> bytes:
        return (self.dir / f"{name}.patch").read_bytes()

    def test_source(self, side: str) -> str:
        return (self.dir / "tests" / f"{side}.py").read_text()

    @property
    def graders(self) -> tuple[str, ...]:
        """The test files that judge an integration of both sides."""
        return ("a", "b", "hidden") if (self.dir / "tests" / "hidden.py").exists() else ("a", "b")

    def test_path(self, side: str) -> str:
        return f"tests/test_{self.id.replace('-', '_')}_{side}.py"


def repos(split: str | None = None) -> dict[str, dict]:
    """The base repositories by name. The list beside the blind cases is opened only for ``split="blind"``."""
    out: dict[str, dict] = {}
    for root in (ROOT, BLIND, DEV2) if split == "blind" else (ROOT, DEV2):
        if not (root / "repos.json").exists():
            continue
        for name, spec in json.loads((root / "repos.json").read_text()).items():
            name = f"dev2-{name}" if root == DEV2 else name  # two authors chose some of the same names
            known = out.setdefault(name, {**spec, "root": root})
            if known["root"] != root and (spec["kind"] == "synthetic" or spec["commit"] != known.get("commit")):
                raise ValueError(f"two different repositories are called {name}")
    return out


def check_seal() -> str:
    """Hash of the blind set by the rule in its SEAL.json (path order as pathlib sorts it, raw digests). Raises ValueError if anything differs from the sealed state."""
    seal = json.loads((BLIND / "SEAL.json").read_text())
    files = sorted(p for p in BLIND.rglob("*") if p.is_file() and p != BLIND / "SEAL.json"
                   and p.name != ".DS_Store" and not {".cache", "__pycache__"} & set(p.relative_to(BLIND).parts))
    h = hashlib.sha256()
    for f in files:
        h.update(f.relative_to(BLIND).as_posix().encode() + b"\0" + hashlib.sha256(f.read_bytes()).digest())
    if (h.hexdigest(), len(files)) != (seal["sha256"], seal["files"]):
        raise ValueError(f"the blind set is not in its sealed state ({len(files)} files, {h.hexdigest()[:16]})")
    return seal["sha256"]


def load_cases(split: str | None = None, ids: list[str] | None = None) -> list[Case]:
    """Cases of one split, or of dev and heldout together. Those of other authors have to be asked for by name."""
    out = []
    root = {"blind": BLIND, "dev2": DEV2}.get(split or "", ROOT)
    for f in sorted((root / "cases" if (root / "cases").is_dir() else root).glob("*/case.json")):
        data = json.loads(f.read_text())
        if root != ROOT:
            data = {k: data[k] for k in Case.__dataclass_fields__ if k != "dir" and k in data} | {"split": split}
            if split == "dev2" and f"dev2-{data['repo']}" in repos():
                data["repo"] = f"dev2-{data['repo']}"
        c = Case(dir=f.parent, **data)
        if (split is None or c.split == split) and (not ids or c.id in ids):
            out.append(c)
    if ids and len(out) != len(set(ids)):
        raise KeyError(f"unknown case in {ids}")
    return out


def git(cwd, *args: str, input: bytes | None = None, check: bool = True) -> subprocess.CompletedProcess:
    env = {"PATH": os.environ["PATH"], "HOME": "/nonexistent", **_ENV}
    p = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *args], cwd=cwd, env=env, input=input,
                       capture_output=True)
    if check and p.returncode:
        raise RuntimeError(f"git {' '.join(args[:3])} in {cwd}: {(p.stderr or p.stdout).decode(errors='replace')}")
    return p


def fetch(name: str, split: str | None = None) -> Path:
    """Directory with the pinned source of a repository, downloading it once."""
    spec = repos(split)[name]
    if spec["kind"] == "synthetic":
        return spec["root"] / spec["path"]
    cache = ROOT / ".cache" / "repos"
    cache.mkdir(parents=True, exist_ok=True)
    dest = cache / f"{name}-{spec['commit'][:12]}"
    with open(cache / f"{name}.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not dest.exists():
            tmp = cache / f"{name}.tmp"
            shutil.rmtree(tmp, ignore_errors=True)
            tmp.mkdir()
            git(tmp, "init", "-q")
            git(tmp, "fetch", "-q", "--depth", "1", spec["url"], spec["commit"])
            git(tmp, "checkout", "-q", "FETCH_HEAD")
            shutil.rmtree(tmp / ".git")
            tmp.rename(dest)
    return dest


def materialize(case_or_repo: Case | str, dest: Path) -> str:
    """Create the base repository at ``dest``. Returns the sha of its single commit on ``main``."""
    name, split = (case_or_repo, None) if isinstance(case_or_repo, str) else (case_or_repo.repo, case_or_repo.split)
    spec = repos(split)[name]
    shutil.copytree(fetch(name, split), dest, ignore=shutil.ignore_patterns("__pycache__", ".git", ".pytest_cache"))
    for rel in [*spec.get("remove", []), ".github"]:
        target = dest / rel
        shutil.rmtree(target) if target.is_dir() else target.unlink(missing_ok=True)
    if spec.get("pytest_ini"):
        (dest / "pytest.ini").write_text(spec["pytest_ini"])
    (dest / ".gitignore").write_text("__pycache__/\n*.pyc\n.pytest_cache/\n.helix-state/\n")
    git(dest, "init", "-q", "-b", "main")
    return commit_all(dest, "base")


def commit_all(repo: Path, message: str) -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--allow-empty", "-m", message)
    return git(repo, "rev-parse", "HEAD").stdout.decode().strip()


def build_branches(case: Case, dest: Path, tests: bool = True) -> dict[str, str]:
    """Base repository plus branches ``a`` and ``b`` holding the reference solution and, unless told otherwise, its tests."""
    shas = {"base": materialize(case, dest)}
    for side in ("a", "b"):
        git(dest, "checkout", "-q", "-b", side, "main")
        git(dest, "apply", "--index", "--whitespace=nowarn", "-", input=case.patch(side))
        if tests:
            path = dest / case.test_path(side)
            path.parent.mkdir(exist_ok=True)  # Git does not keep an empty directory
            path.write_text(case.test_source(side))
        shas[side] = commit_all(dest, getattr(case, f"title_{side}"))
    git(dest, "checkout", "-q", "main")
    return shas


def merge(repo: Path, a: str, b: str, message: str = "merge") -> tuple[str | None, list[str]]:
    """Three-way merge without touching any working tree: (commit sha, []) or (None, conflicted files)."""
    p = git(repo, "merge-tree", "--write-tree", "--name-only", "--no-messages", "-z", a, b, check=False)
    parts = [x for x in p.stdout.decode().split("\0") if x]
    if p.returncode == 1:
        return None, sorted(set(parts[1:]))
    if p.returncode:
        raise RuntimeError(p.stderr.decode(errors="replace"))
    sha = git(repo, "commit-tree", parts[0], "-p", a, "-p", b, "-m", message).stdout.decode().strip()
    return sha, []
