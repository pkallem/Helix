"""Do conflict predictions save test time in a merge queue? No model calls. Design and results: research/i3-queue.md.

Two halves that never mix. The first collects real outcomes: a change is a patch with its tests, a set of changes is
merged and its full test suite is run once per tree and stored. The second is pure: queue policies are generators that
ask for builds, and a simulated clock executes them against the stored outcomes.

    python -m helix.bench.queue pools      changes, tests, coverage-based selection, detector risk per pair
    python -m helix.bench.queue truth      run the suite of every tree the policies ask for (resumes)
    python -m helix.bench.queue simulate   the comparison, from stored outcomes only
    python -m helix.bench.queue audit      run a sample of the trees for which a secondary analysis used the rule
    python -m helix.bench.queue report     tables

Development cases only. The loader below opens the cases named ``dev`` in split.json and cases-dev2, nothing else;
``cases.load_cases`` and ``cases.repos`` are avoided because they also open files of the held-out and blind sets.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import heapq
import importlib.util
import json
import math
import os
import random
import shutil
import sys
import tempfile
import time
from collections import defaultdict
from collections.abc import Callable, Generator, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import cached_property, lru_cache
from pathlib import Path

from .cases import DEV2, ROOT, commit_all, git

OUT = Path(os.environ.get("QUEUE_OUT", ROOT / "results"))
GENERATED = 16  # harmless generated changes per repository
SEED = 20261226

# =================================================================== changes


@dataclass
class Change:
    id: str
    repo: str
    kind: str  # real | generated
    patch: bytes
    tests: dict[str, str]  # path -> source


@dataclass
class Family:
    """Development cases that share a change B. ``rival`` conflicts with it by label, ``twin`` does not."""

    b: str
    rival: str | None = None
    twin: str | None = None


def dev_cases() -> list[tuple[str, dict, Path]]:
    """(repository key, case.json, directory) of every development case."""
    dirs = [(ROOT / "cases" / i, "") for i in json.loads((ROOT / "split.json").read_text())["dev"]]
    dirs += [(p.parent, "dev2-") for p in (DEV2 / "cases").glob("*/case.json")]
    out = [(prefix + (c := json.loads((d / "case.json").read_text()))["repo"], c, d) for d, prefix in dirs]
    return sorted(out, key=lambda x: (x[0], x[1]["id"]))


def base_repo(key: str, dest: Path) -> None:
    """The base commit of a repository, as ``cases.materialize`` builds it."""
    root, name = (DEV2, key[5:]) if key.startswith("dev2-") else (ROOT, key)
    spec = json.loads((root / "repos.json").read_text())[name]
    if spec["kind"] == "synthetic":
        source = root / spec["path"]
    else:
        source = ROOT / ".cache" / "repos" / f"{name}-{spec['commit'][:12]}"
        if not source.is_dir():
            raise SystemExit(f"{source} is missing: run the development replay once to download it")
    shutil.copytree(source, dest, ignore=shutil.ignore_patterns("__pycache__", ".git", ".pytest_cache"))
    for rel in [*spec.get("remove", []), ".github"]:
        target = dest / rel
        shutil.rmtree(target) if target.is_dir() else target.unlink(missing_ok=True)
    if spec.get("pytest_ini"):
        (dest / "pytest.ini").write_text(spec["pytest_ini"])
    (dest / ".gitignore").write_text("__pycache__/\n*.pyc\n.pytest_cache/\n.helix-state/\n")
    git(dest, "init", "-q", "-b", "main")
    commit_all(dest, "base")


def package_of(key: str, tree: Path) -> Path:
    name = key.removeprefix("dev2-")
    spec = json.loads(((DEV2 if key.startswith("dev2-") else ROOT) / "repos.json").read_text())[name]
    return tree / spec.get("package", name)


def generated(key: str, tree: Path) -> list[Change]:
    """Small additions with their own test, in new files. Odd ones only add code of their own. Even ones also call one
    public function of the repository, drawn with a fixed seed, so that they depend on code others may change."""
    rng = random.Random(f"{SEED}:{key}")
    package = package_of(key, tree)
    targets = []
    for f in sorted(package.rglob("*.py")):
        module = ".".join(f.relative_to(package.parent).with_suffix("").parts)
        if f.stem.startswith("_") or "test" in f.stem:
            continue
        body = ast.parse(f.read_text())
        needs = [a.name for n in ast.walk(body) if isinstance(n, ast.Import) for a in n.names]
        needs += [n.module for n in ast.walk(body) if isinstance(n, ast.ImportFrom) and not n.level and n.module]
        if any(x.split(".")[0] != package.name and not importlib.util.find_spec(x.split(".")[0]) for x in needs):
            continue  # an optional dependency that is not installed here
        targets += [(module, n.name) for n in body.body
                    if isinstance(n, ast.FunctionDef) and not n.name.startswith("_") and not n.decorator_list]
    out = []
    for i in range(GENERATED):
        name, k = f"extra_{i:02d}", rng.randint(2, 9)
        source = f'"""Generated for the merge queue study."""\n\n\ndef scale_{i}(values):\n    return [v * {k} for v in values]\n'
        test = f"from {package.name}.{name} import scale_{i}\n\n\ndef test_scale_{i}():\n    assert scale_{i}([1, 2]) == [{k}, {2 * k}]\n"
        if i % 2 == 0 and targets:
            module, function = rng.choice(targets)
            source = source.replace('study."""\n', f'study."""\n\nfrom {module} import {function}\n')
            source += f"\n\ndef again_{i}(*args, **options):\n    return {function}(*args, **options)\n"
            test += f"\n\ndef test_again_{i}():\n    from {package.name}.{name} import again_{i}\n\n    assert callable(again_{i})\n"
        path = (package / f"{name}.py").relative_to(tree).as_posix()
        lines = source.splitlines()
        patch = (f"diff --git a/{path} b/{path}\nnew file mode 100644\n--- /dev/null\n+++ b/{path}\n@@ -0,0 +1,{len(lines)} @@\n"
                 + "".join(f"+{x}\n" for x in lines))
        out.append(Change(f"gen-{i:02d}", key, "generated", patch.encode(), {f"tests/test_{name}.py": test}))
    return out


@dataclass
class Pool:
    """All changes of one repository. A set of changes is a frozenset of their positions in ``changes``."""

    key: str
    changes: list[Change]
    families: list[Family]
    hidden: list[tuple[frozenset[int], str, str]]  # (both sides, path, source): run, but shown to no system

    @cached_property
    def index(self) -> dict[str, int]:
        return {c.id: i for i, c in enumerate(self.changes)}


def pools(only: Iterable[str] = ()) -> dict[str, Pool]:
    grouped: dict[str, list[tuple[dict, Path]]] = defaultdict(list)
    for key, case, d in dev_cases():
        grouped[key].append((case, d))
    out = {}
    for key, cases in grouped.items():
        if only and key not in only:
            continue
        changes: dict[str, Change] = {}  # digest of patch and tests -> change
        families: dict[str, Family] = {}
        pairs = []
        for case, d in cases:
            ids = {}
            for side in "ab":
                patch, test = (d / f"{side}.patch").read_bytes(), (d / "tests" / f"{side}.py").read_text()
                digest = hashlib.sha256(patch + test.encode()).hexdigest()
                path = f"tests/test_{case['id'].replace('-', '_')}_{side}.py"
                ids[side] = changes.setdefault(digest, Change(f"{case['id']}/{side}", key, "real", patch, {path: test})).id
            family = families.setdefault(ids["b"], Family(ids["b"]))
            slot = "rival" if case["label"] == "conflict" else "twin"
            if getattr(family, slot):
                raise ValueError(f"{case['id']}: the family of {ids['b']} already has a {slot}")
            setattr(family, slot, ids["a"])
            if (d / "tests" / "hidden.py").exists():
                pairs.append((ids["a"], ids["b"], f"tests/test_{case['id'].replace('-', '_')}_hidden.py", (d / "tests" / "hidden.py").read_text()))
        with tempfile.TemporaryDirectory() as t:
            base_repo(key, Path(t) / "r")
            extra = generated(key, Path(t) / "r")
        pool = Pool(key, [*changes.values(), *extra], list(families.values()), [])
        pool.hidden = [(frozenset((pool.index[a], pool.index[b])), p, s) for a, b, p, s in pairs]
        out[key] = pool
    return out


# =================================================================== trees


class Merger:
    """Contents of the base plus any set of changes.

    Git merges changes that touch a common file, one after the other in a fixed order. Changes without a common file
    cannot influence each other in a textual merge (``audit`` compares this with a chain of real merges)."""

    def __init__(self, pool: Pool, top: Path):
        from ..verify.trees import Trees

        self.pool, self.repo = pool, top / "repo"
        base_repo(pool.key, self.repo)
        self.base = git(self.repo, "rev-parse", "HEAD").stdout.decode().strip()
        self.heads = []
        for i, c in enumerate(pool.changes):
            git(self.repo, "checkout", "-q", "-B", f"c{i}", self.base)
            git(self.repo, "apply", "--index", "--whitespace=nowarn", "-", input=c.patch)
            for path, source in c.tests.items():
                target = self.repo / path
                target.parent.mkdir(exist_ok=True)
                target.write_text(source)
            self.heads.append(commit_all(self.repo, c.id))
        git(self.repo, "checkout", "-q", "main")
        self.trees = Trees(self.repo, publish=True)  # so that the verifier can read our merges
        self.files = dict(self.trees.files(self.base))
        self.touched = [frozenset(self.trees.changed(self.base, h)) for h in self.heads]
        self._merged: dict[frozenset[int], str | None] = {frozenset(): self.base}
        self._diff: dict[frozenset[int], dict[str, str | None] | None] = {}
        self._blobs: dict[str, bytes] = {}

    def commit(self, s: frozenset[int]) -> str | None:
        """A chain of real merges in index order; None for a textual conflict."""
        if s not in self._merged:
            last = max(s)
            before = self.commit(s - {last})
            if before is None or len(s) == 1:
                self._merged[s] = self.heads[last] if len(s) == 1 else None
            else:
                tree, conflicts = self.trees.merge(before, self.heads[last])
                self._merged[s] = None if conflicts else self.trees.commit(tree, before, self.heads[last])
        return self._merged[s]

    def groups(self, s: frozenset[int]) -> list[frozenset[int]]:
        out: list[tuple[set[int], set[str]]] = []
        for c in sorted(s):
            mine, files = {c}, set(self.touched[c])
            for g in [g for g in out if g[1] & self.touched[c]]:
                out.remove(g)
                mine |= g[0]
                files |= g[1]
            out.append((mine, files))
        return [frozenset(g) for g, _ in out]

    def listing(self, s: frozenset[int]) -> dict[str, str] | None:
        """path -> blob id, or None for a textual conflict."""
        out = dict(self.files)
        for g in self.groups(s):
            if g not in self._diff:
                commit = self.commit(g)
                if commit is None:
                    self._diff[g] = None
                else:
                    now = self.trees.files(commit)
                    self._diff[g] = {p: now.get(p) for p in self.trees.changed(self.base, commit)}
            diff = self._diff[g]
            if diff is None:
                return None
            for p, sha in diff.items():
                if sha is None:
                    out.pop(p, None)
                else:
                    out[p] = sha
        return out

    def tree_id(self, s: frozenset[int]) -> str | None:
        files = self.listing(s)
        return files and hashlib.sha1(json.dumps(sorted(files.items())).encode()).hexdigest()[:20]

    def write(self, s: frozenset[int], dest: Path) -> None:
        files = self.listing(s)
        assert files is not None
        missing = [x for x in files.values() if x not in self._blobs]
        if missing:
            self._blobs.update(self.trees.blobs(missing))
        for p, sha in files.items():
            target = dest / p
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(self._blobs[sha])
        for both, path, source in self.pool.hidden:
            if both <= s:
                (dest / path).parent.mkdir(exist_ok=True)
                (dest / path).write_text(source)


# ``python -m pytest`` in a fresh fork per tree: the import of pytest is paid once.
WORKER = '''
import json, os, sys, time
import pytest, _pytest.junitxml, _pytest.pastebin  # noqa
top = os.path.dirname(os.path.abspath(__file__))
class Seen:
    def __init__(self): self.state, self.seconds = {}, {}
    def note(self, name, state):
        if self.state.get(name) != "failed": self.state[name] = state
    def pytest_runtest_logreport(self, report):
        self.seconds[report.nodeid] = self.seconds.get(report.nodeid, 0) + report.duration
        if report.failed: self.note(report.nodeid, "failed")
        elif report.skipped: self.note(report.nodeid, "skipped")
        elif report.when == "call": self.note(report.nodeid, "passed")
    def pytest_collectreport(self, report):
        if report.failed: self.note(report.nodeid, "failed")
for n in json.load(open(os.path.join(top, "jobs.json"))):
    start = time.monotonic()
    pid = os.fork()
    if not pid:
        code = 3
        try:
            tmp = os.path.join(os.environ["TMPDIR"], str(n)); os.makedirs(tmp)
            os.environ["TMPDIR"] = os.environ["HOME"] = tmp
            tree = os.path.join(top, str(n)); os.chdir(tree); sys.path[0] = tree
            null = os.open(os.devnull, os.O_WRONLY); os.dup2(null, 1); os.dup2(null, 2)
            seen = Seen()
            code = int(pytest.main(["-q", "-p", "no:cacheprovider", "--tb=no", "--basetemp=" + os.path.join(tmp, "t")], [seen]))
            with open(os.path.join(top, f"{n}.json"), "w") as f:
                json.dump({"code": code, "state": seen.state, "seconds": seen.seconds}, f)
        finally:
            os._exit(code)
    os.waitpid(pid, 0)
    with open(os.path.join(top, f"{n}.time"), "w") as f: f.write(str(time.monotonic() - start))
'''


@lru_cache(1)
def _sandbox():
    from ..verify.sandbox import Limits, Sandbox

    return Sandbox.select(Limits(timeout=900, cpu_seconds=600), require_isolation=True)


def run_trees(merger: Merger, sets: list[frozenset[int]]) -> list[dict]:
    """The complete suite of each tree, in the project's sandbox."""
    from ..verify.sandbox import make_box, read_untrusted, tool_grants

    with tempfile.TemporaryDirectory(prefix="bench-queue-") as t:
        box = make_box(Path(t))
        for n, s in enumerate(sets):
            merger.write(s, box / "tree" / str(n))
        (box / "tree" / "worker.py").write_text(WORKER)
        (box / "tree" / "jobs.json").write_text(json.dumps(list(range(len(sets)))))
        r = _sandbox().run([sys.executable, str(box / "tree" / "worker.py")], box, reads=tool_grants(sys.executable), timeout=900)
        out = []
        for n in range(len(sets)):
            raw = read_untrusted(box / "tree" / f"{n}.json")
            if raw is None:
                raise RuntimeError(f"no result for {sorted(sets[n])}: {r.killed or r.output[-2000:]}")
            got = json.loads(raw)
            if got["code"] not in (0, 1, 2) or not got["state"]:
                raise RuntimeError(f"pytest ended with {got['code']} for {sorted(sets[n])}: {r.output[-1000:]}")
            out.append({**got, "wall": float(read_untrusted(box / "tree" / f"{n}.time") or 0)})
        return out


# =================================================================== what every system may know in advance


def _cpu() -> float:
    """Processor time of this process and of the ones it started and waited for."""
    return sum(os.times()[:4])


def describe(pool: Pool, top: Path) -> dict:
    """Outcomes of the base and of every change alone, coverage-based test selection, textual conflicts and detector risk."""
    from ..conflict.detector import ConflictDetector
    from ..core.models import Transaction, TxState
    from ..genome.linker import is_test_path
    from ..verify.engine import _CODE, PROSE, VerifyConfig
    from ..verify.runner import Plan
    from ..workspace import Workspace, WorkspaceConfig

    m, n = Merger(pool, top), len(pool.changes)
    single = [frozenset([i]) for i in range(n)]
    textual = [[i, j] for j in range(n) for i in range(j) if m.touched[i] & m.touched[j] and m.listing(frozenset((i, j))) is None]
    runs = [r for k in range(0, n + 1, 20) for r in run_trees(m, [frozenset(), *single][k : k + 20])]
    base_tests = set(runs[0]["state"])
    bad = [pool.changes[i].id for i in range(n) if any(s == "failed" for t, s in runs[i + 1]["state"].items())]
    if bad or "failed" in runs[0]["state"].values():
        raise RuntimeError(f"{pool.key}: fails alone: {bad}")
    out: dict = {"repo": pool.key, "changes": [[c.id, c.kind] for c in pool.changes], "textual": textual, "base": sorted(base_tests),
                 "added": [sorted(set(r["state"]) - base_tests) for r in runs[1:]],
                 "removed": [sorted(base_tests - set(r["state"])) for r in runs[1:]],
                 "suite_seconds": sorted(r["wall"] for r in runs), "test_seconds": {t: round(s, 5) for r in runs for t, s in r["seconds"].items()}}

    ok = {frozenset(x) for x in textual}
    with Workspace(m.repo, WorkspaceConfig(verify=VerifyConfig(policy="selective"))) as ws:
        v = ws.verifier
        runner = v._runner(v._settings(m.base)[0])
        coverage, genome = v._coverage(runner), v._private_genome()

        def record(commit: str, keep: Callable[[str], bool]) -> None:
            r = v._execute(runner, commit, "coverage", Plan(None, None, cover=True))
            r.cover.tests = {t: s for t, s in r.cover.tests.items() if keep(t)}
            coverage.record(commit, r.cover, r.status)

        function = {t: t.split("[")[0] for r in runs for t in r["state"]}
        base_functions = list(dict.fromkeys(function[t] for t in sorted(base_tests)))
        record(m.base, lambda t: True)
        own = [list(dict.fromkeys(function[t] for t in a)) for a in out["added"]]
        for i, h in enumerate(m.heads):  # what a change's own tests execute is known from the run its author made
            record(h, set(own[i]).__contains__)

        def files_of(i: int) -> set[str]:
            return {p for p in m.touched[i] if is_test_path(p)}

        opaque = [any(not _CODE.search(p) and not PROSE.search(p) or p.endswith("conftest.py") for p in m.touched[i]) for i in range(n)]
        base_snap = genome.snapshot(m.base)
        writes = [sorted(c.new_symbol_id or c.symbol_id for c in genome.diff(base_snap, genome.snapshot(h)).changes) for h in m.heads]

        def linked(commit: str, i: int) -> set[str]:
            snap = genome.snapshot(commit)
            return set(genome.tests_for(snap, [w for w in writes[i] if w in snap.nodes]))

        affected: dict[str, set[int]] = defaultdict(set)  # test function -> changes that can affect it
        for i, h in enumerate(m.heads):
            chosen = set(base_functions) if opaque[i] else set(coverage.select(h, base_functions)[0]) | linked(m.base, i) | linked(h, i)
            for t in base_functions:
                if t in chosen or t.split("::")[0] in files_of(i):
                    affected[t].add(i)
            for t in own[i]:
                affected[t].add(i)
            for j in range(n):
                # a generated change only adds files that nothing else imports, so it cannot be selected for others' tests
                if i == j or frozenset((i, j)) in ok or not own[j] or pool.changes[i].kind == "generated":
                    continue
                if opaque[i]:
                    chosen = set(own[j])
                else:
                    commit = m.commit(frozenset((i, j)))
                    picked, unknown = coverage.select(commit, own[j])
                    chosen = set(picked) | set(unknown) | linked(commit, i)
                for t in own[j]:
                    if t in chosen or t.split("::")[0] in files_of(i):
                        affected[t].add(i)
        out["affected"] = {t: sorted(affected[function[t]]) for t in sorted(function)}

    with Workspace(m.repo) as ws:  # a second, empty store, so that indexing is timed cold
        start = _cpu()
        snaps = {m.base: ws.engine.snapshot(m.base)}
        out["index_base"] = round(_cpu() - start, 4)
        txs, out["index_seconds"] = [], []
        for i, h in enumerate(m.heads):
            start = _cpu()
            snaps[f"tx{i}"] = ws.engine.snapshot(h)
            out["index_seconds"].append(round(_cpu() - start, 4))
            txs.append(Transaction(id=f"tx{i}", agent_id=str(i), title=pool.changes[i].id, base_commit=m.base, head_commit=h, created_at=i, state=TxState.PROPOSED))
        every = [(i, j) for j in range(n) for i in range(j) if frozenset((i, j)) not in ok]
        timed = []  # the detector as it is, on a sample: it starts one Git process for every piece of source it reads
        for i, j in random.Random(pool.key).sample(every, 25):
            start = _cpu()
            ConflictDetector(ws.engine, ws.store).detect(txs[i], txs[j], snaps)
            timed.append(round(_cpu() - start, 4))
        out["detect_uncached"] = timed
        # The same detector with those reads kept in memory. The answers are the same, only faster.
        ws.engine.git.show = lru_cache(None)(ws.engine.git.show)
        detector, pairs = ConflictDetector(ws.engine, ws.store), []
        for i, j in every:
            start = _cpu()
            found = detector.detect(txs[i], txs[j], snaps)
            pairs.append([i, j, round(max((c.risk for c in found), default=0.0), 4), any(c.status.value == "detected" for c in found), round(_cpu() - start, 5)])
        out["pairs"] = pairs
    return out



# =================================================================== the pure half: what a set of changes does


class Missing(KeyError):
    """The outcome of this set has not been collected."""


@dataclass
class World:
    """One repository: which tests a set has, which changes can affect a test, and which tests fail.

    ``failures`` answers from executed suites. ``rule`` is the prediction that a set fails a test exactly when it contains
    one of the known smallest failing sets; it is used only where the caller says so."""

    info: dict
    truth: dict[frozenset[int], tuple[frozenset[str], frozenset[str]]]  # set -> (failed, failed in hidden tests)
    rule: bool = False
    wanted: dict[frozenset[int], None] = field(default_factory=dict)  # asked for and not collected

    def __post_init__(self) -> None:
        self.base = frozenset(self.info["base"])
        self.added = [frozenset(x) for x in self.info["added"]]
        self.removed = [frozenset(x) for x in self.info["removed"]]
        self.affected = {t: frozenset(x) for t, x in self.info["affected"].items()}
        self.kind = [k for _, k in self.info["changes"]]
        self.textual = {frozenset(x) for x in self.info["textual"]}
        self.risk = {frozenset((i, j)): risk for i, j, risk, _, _ in self.info["pairs"]}
        self.detect_seconds = {frozenset((i, j)): s for i, j, _, _, s in self.info["pairs"]}
        self.smallest: list[tuple[frozenset[int], frozenset[str], frozenset[str]]] = []
        for s in sorted((s for s in self.truth if len(s) <= 2), key=lambda s: (len(s), sorted(s))):
            if any(self.truth[s]):
                self.smallest.append((s, *self.truth[s]))
        self._tests: dict = {}
        self._select: dict = {}

    def predicted(self, s: frozenset[int]) -> tuple[frozenset[str], frozenset[str]]:
        hit = [(f, h) for m, f, h in self.smallest if m <= s]
        return frozenset().union(*(f for f, _ in hit)), frozenset().union(*(h for _, h in hit))

    def failures(self, s: frozenset[int]) -> frozenset[str]:
        if s in self.truth:
            return self.truth[s][0]
        if not s:
            return frozenset()
        self.wanted[s] = None
        return self.predicted(s)[0]

    def hidden(self, s: frozenset[int]) -> frozenset[str]:
        return (self.truth.get(s) or self.predicted(s))[1]

    def tests(self, s: frozenset[int]) -> frozenset[str]:
        if s not in self._tests:
            self._tests[s] = self.base.union(*(self.added[i] for i in s)).difference(*(self.removed[i] for i in s))
        return self._tests[s]

    def select(self, s: frozenset[int], trunk: frozenset[int], scope: str) -> frozenset[str]:
        """Tests of a build of ``s`` when ``trunk`` has passed.

        full: all. select: those that coverage says a new change can affect. reuse: of these, those that at least two
        changes of ``s`` can affect; the others ran with the same content when their author tested the change alone."""
        key = (s, trunk, scope)
        if key not in self._select:
            tests, new = self.tests(s), s - trunk
            if scope != "full":
                tests = frozenset(t for t in tests if self.affected[t] & new and (scope == "select" or len(self.affected[t] & s) > 1))
            self._select[key] = tests
        return self._select[key]

    def shared(self, pair: frozenset[int], tests: Iterable[str]) -> frozenset[str]:
        return frozenset(t for t in tests if pair <= self.affected[t])


# ------------------------------------------------------------------- policies

UNKNOWN = frozenset({"?"})  # failing tests of a build whose failure is only assumed


@dataclass(frozen=True)
class Build:
    tree: frozenset[int]
    tests: frozenset[str]
    p: float = field(default=0.9, compare=False)  # believed chance of passing, used only for speculation


Policy = Generator[Build, frozenset[str], None]


@dataclass
class Queue:
    """What a policy sees: the waiting changes in order of arrival, selection, risk. Never an outcome it did not ask for."""

    order: tuple[int, ...]
    world: World
    scope: str = "full"  # full | select | reuse
    risk: Callable[[int, int], float] = lambda i, j: 0.0  # detector score of a pair
    chance: Callable[[int, int], float] = lambda i, j: 0.0  # the same as a probability of conflict
    trunk: frozenset[int] = frozenset()
    log: list[tuple] = field(default_factory=list)
    patient: bool = False  # a change is rejected for its partner only once the partner has landed
    held: dict[int, tuple[int, frozenset[str]]] = field(default_factory=dict)  # change -> (partner, failed tests)

    def build(self, items: Iterable[int], p: float, done: frozenset[str] = frozenset()) -> Build:
        s = self.trunk.union(items)
        return Build(s, self.world.select(s, self.trunk, self.scope) - done, p)

    def probe(self, items: Iterable[int], tests: frozenset[str], p: float = 0.5) -> Build:
        """Only the tests that failed before, on another tree."""
        s = self.trunk.union(items)
        return Build(s, tests if tests is UNKNOWN else tests & self.world.tests(s), p)

    def land(self, items: Iterable[int]) -> None:
        items = tuple(items)
        self.trunk = self.trunk.union(items)
        self.log.append(("land", items))
        for j, (i, failed) in list(self.held.items()):
            if i in self.trunk:
                del self.held[j]
                self.reject(j, (), failed, i)

    def reject(self, item: int, before: Iterable[int], failed: frozenset[str], partner: int | None = None) -> None:
        """``before``: what was in the failing tree besides ``item``, oldest first."""
        landed = [i for e in self.log if e[0] == "land" for i in e[1]]
        self.log.append(("reject", item, (*landed, *before), failed, partner))


def batching(q: Queue, size: int = 1, locate: str = "prefix", adaptive: bool = False, p: float = 0.9) -> Policy:
    """A merge queue that tests ``size`` changes at once. Size 1 is the serial queue.

    After a failure, ``halves`` splits recursively, ``prefix`` finds the first failing prefix by binary search (a prefix that
    passes lands), and ``probe`` searches with the failed tests only and then tests what is left. The rest of a batch
    returns to the head of the queue. ``adaptive`` doubles the size after a success and halves it after a failure."""
    left = list(q.order)
    while left:
        b = left[:size]
        failed = yield q.build(b, p ** len(b))
        if not failed:
            q.land(b)
            left = left[len(b):]
            size = min(2 * size, 16) if adaptive else size
            continue
        if adaptive:
            size = max(1, size // 2)
        if len(b) == 1:
            q.reject(b[0], (), failed)
        elif locate == "halves":
            yield from _halves(q, b, failed, p)
        elif locate == "prefix":
            yield from _prefix(q, b, failed, p)
        else:
            yield from _clean(q, b, failed)
        left = _rest(q, left)


def _rest(q: Queue, left: Iterable[int]) -> list[int]:
    """Those still waiting, in their order."""
    out = {e[1] for e in q.log if e[0] == "reject"}
    for j in [j for j, (i, _) in q.held.items() if i in out]:
        del q.held[j]  # its partner did not land after all, so it gets another chance
        left = [*left, j]
    return [i for i in left if i not in q.trunk | out | q.held.keys()]


def _halves(q: Queue, b: list[int], failed: frozenset[str], p: float) -> Policy:
    """``b`` is known to fail on the trunk. If its first half passes, the second is known to fail and is not run again."""
    if len(b) == 1:
        q.reject(b[0], (), failed)
        return
    first, second = b[: len(b) // 2], b[len(b) // 2 :]
    got = yield q.build(first, p ** len(first))
    if got:
        yield from _halves(q, first, got, p)
        failed = yield q.build(second, p ** len(second))
    else:
        q.land(first)
    if failed:
        yield from _halves(q, second, failed, p)
    else:
        q.land(second)


def _split(weights: list[float], low: int, high: int) -> int:
    """Length of the prefix to test next: the culprit is equally likely inside and after it."""
    half, total = sum(weights[low:high]) / 2, 0.0
    best = (math.inf, low + 1)
    for mid in range(low + 1, high):
        total += weights[mid - 1]
        best = min(best, (abs(total - half), mid))
    return best[1]


def _prefix(q: Queue, b: list[int], failed: frozenset[str], p: float, weights: list[float] | None = None) -> Policy:
    low, high, w = 0, len(b), weights or [1.0] * len(b)
    while high - low > 1:
        mid = _split(w, low, high)
        got = yield q.build(b[:mid], p ** (mid - low))
        low, high, failed = (low, mid, got) if got else (mid, high, failed)
    if low:
        q.land(b[:low])
    q.reject(b[low], (), failed)


def _clean(q: Queue, b: list[int], failed: frozenset[str], suspects: Callable[[list[int]], list[tuple[int, int]]] | None = None) -> Policy:
    """Reject changes until the failed tests pass on the rest, running only failed tests. Lands nothing.

    ``suspects`` names pairs (earlier, later), most suspicious first. They are tried on their own before the search."""
    b = list(b)
    while failed and b:
        if failed is UNKNOWN:
            yield Build(q.trunk.union(b), UNKNOWN)  # speculation ends here: nobody knows yet what to repeat
        culprit = None
        if len(b) == 1:
            q.reject(culprit := b[0], (), failed)
        for i, j in suspects(b) if suspects and culprit is None else ():
            tests = q.world.shared(frozenset((i, j)), failed)
            if tests and (got := (yield q.probe([x for x in (i, j) if x not in q.trunk], tests, 1 - q.chance(i, j)))):
                culprit = j
                q.log.append(("name", j, i))
                if q.patient and i not in q.trunk:
                    q.held[j] = (i, got)
                else:
                    q.reject(j, (i,) if i not in q.trunk else (), got, i)
                break
        if culprit is None:
            some, search = [x for x in b if any(x in q.world.affected[t] for t in failed)], b
            if q.scope != "full" and 0 < len(some) < len(b) and (yield q.probe(some, failed)):
                search = some  # coverage says that the others cannot be involved, and a run agrees
            low, high = 0, len(search)
            while high - low > 1:
                mid = (low + high) // 2
                low, high = (low, mid) if (yield q.probe(search[:mid], failed)) else (mid, high)
            q.reject(culprit := search[low], search[:low], failed)
        b.remove(culprit)
        failed = (yield q.probe(b, failed, 0.7)) if b else frozenset()


def _suspects(q: Queue, floor: float) -> Callable[[list[int]], list[tuple[int, int]]]:
    rank = {c: k for k, c in enumerate(q.order)}

    def pairs(b: list[int]) -> list[tuple[int, int]]:
        found = [(-q.risk(i, j), rank[j], i, j) for j in b for i in (*q.trunk, *b)
                 if (i in q.trunk or rank[i] < rank[j]) and i != j and q.risk(i, j) >= floor]
        return [(i, j) for *_, i, j in sorted(found)]

    return pairs


def guided(q: Queue, size: int = 16, first: str = "risk", floor: float = 0.15, p: float = 0.9, new: bool = False) -> Policy:
    """Batches whose build starts with the tests in which an interaction would show.

    first="risk" (Helix): the tests that both changes of a suspected pair can affect. first="coverage" (no detector):
    the tests that any two changes can affect. If these fail, the culprit is found and removed before the rest of the suite
    is paid for. If they pass, only the rest runs, on the same tree, so a false alarm costs no test time.
    With ``new``, of these first tests only those that a change of the suspected pair (without detector: of the batch)
    has brought itself, and a change waits for the fate of its partner before it is rejected."""
    q.patient = new
    left, pairs = list(q.order), _suspects(q, floor) if first == "risk" else None

    def brought(items: Iterable[int], tests: frozenset[str]) -> frozenset[str]:
        return tests & frozenset().union(*(q.world.added[i] for i in items)) if new else tests

    while left:
        b = left[:size]
        build = q.build(b, p)
        if pairs:
            named = pairs(b)
            early = frozenset().union(*(brought(x, q.world.shared(frozenset(x), build.tests)) for x in named))
            hope = math.prod(1 - q.chance(i, j) for i, j in named)
        else:
            early, hope = brought(b, frozenset(t for t in build.tests if len(q.world.affected[t] & build.tree) > 1)), p
        failed = (yield Build(build.tree, early, hope)) if early else frozenset()
        if not failed:
            failed = yield Build(build.tree, build.tests - early, p)
        if failed:
            yield from _clean(q, b, failed, pairs)
        else:
            q.land(b)
        left = _rest(q, left)


def grouped(q: Queue, size: int = 16, locate: str = "prefix", floor: float = 0.15) -> Policy:
    """Suspected pairs go to different batches. ``Queue.chance`` gives the probability that two changes conflict.

    The change least likely to fail on what is chosen so far comes next. The batch ends where the expected number of
    builds, for it and for what it leaves over, is smallest. A failure is searched for where it is most likely."""
    left = list(q.order)

    def search(k: int) -> float:
        return 1.0 if locate == "probe" else math.log2(k) + 1 if k > 1 else 0.0

    while left:
        pool, safe = left[:size], {}
        for i in pool:
            safe[i] = math.prod(1 - q.chance(i, j) for j in q.trunk)
        line, ok = [], []
        while pool:
            i = max(pool, key=lambda i: safe[i])  # the first of equals: order of arrival
            pool.remove(i)
            line.append(i)
            ok.append(safe[i])
            for j in pool:
                safe[j] *= 1 - q.chance(i, j)

        def cost(k: int) -> float:
            rest = len(line) - k
            later = min(rest, 1 + (1 - math.prod(ok[k:])) * search(rest)) if rest else 0.0
            return 1 + (1 - math.prod(ok[:k])) * search(k) + later

        k = min(range(len(line), 0, -1), key=cost)
        b, chance = line[:k], math.prod(ok[:k])
        failed = yield q.build(b, chance)
        if not failed:
            q.land(b)
        elif k == 1:
            q.reject(b[0], (), failed)
        elif locate == "prefix":
            weights = [math.prod(ok[:x]) * (1 - ok[x]) + 1e-9 for x in range(k)]
            yield from _prefix(q, b, failed, chance ** (1 / k), weights)
        else:
            yield from _clean(q, b, failed, _suspects(q, floor))
        left = _rest(q, left)


def oracle(q: Queue) -> Policy:
    """Knows every outcome: leaves out what would fail, without a run, and lands the rest with one build."""
    good: list[int] = []
    for i in q.order:
        if failed := q.world.failures(frozenset([*good, i])):
            q.reject(i, tuple(good), failed, next((j for j in good if q.world.failures(frozenset((i, j)))), None))
        else:
            good.append(i)
    yield q.build(good, 1.0)
    q.land(good)


# ------------------------------------------------------------------- the clock


@dataclass
class Outcome:
    executions: int = 0
    test_time: float = 0.0  # everything measured in suite durations
    landed_all: float = 0.0
    landed_mean: float = 0.0
    trunk: frozenset[int] = frozenset()
    lands: list[frozenset[int]] = field(default_factory=list)  # the trunk after each landing
    rejects: list[tuple] = field(default_factory=list)
    reject_times: list[float] = field(default_factory=list)
    named: dict[int, float] = field(default_factory=dict)  # change -> when a run confirmed the pair
    seen: int = 0  # entries of the policy's log that have been given a time


def cost(world: World, b: Build, overhead: float = 0.0) -> float:
    """In durations of the full suite of the same tree, every test counted alike. A build without tests is not started."""
    return len(b.tests) / len(world.tests(b.tree)) + overhead if b.tests else 0.0


def execute(policy: Callable[[Queue], Policy], fresh: Callable[[], Queue], runners: int = 1, start: float = 0.0,
            overhead: float = 0.0, floor: float = 0.01) -> Outcome:
    """Run a policy on ``runners`` parallel machines. ``start`` is analysis time before the first build.

    With more than one runner, spare ones build ahead: every policy is a function of the results so far, so the builds it
    would ask for next, under either result of the open ones, are known. The most probable are started first, down to a
    probability of ``floor``; what turns out not to be needed is stopped, and the time spent on it counts. With the serial
    policy and a constant chance of passing this is the speculation of SubmitQueue."""
    world, out, now = fresh().world, Outcome(test_time=start), start
    known: dict[Build, frozenset[str]] = {}

    def result(b: Build) -> frozenset[str]:
        return world.failures(b.tree) & b.tests

    def replay(assumed: dict[Build, frozenset[str]]) -> tuple[Build | None, Queue]:
        q = fresh()
        run, answer = policy(q), None
        try:
            while True:
                b = run.send(answer)
                answer = known.get(b, assumed.get(b)) if b.tests else b.tests
                if answer is None:
                    return b, q
        except StopIteration:
            return None, q

    def note(q: Queue) -> None:
        for e in q.log[out.seen :]:
            out.seen += 1
            if e[0] == "name":
                out.named[e[1]] = now
            elif e[0] == "land":
                out.lands.append((out.lands[-1] if out.lands else frozenset()).union(e[1]))
                out.landed_all = now
                out.landed_mean += now * len(e[1])
            else:
                out.rejects.append(e[1:])
                out.reject_times.append(now)

    if runners == 1:
        q = fresh()
        run, answer = policy(q), None
        try:
            while True:
                b = run.send(answer)
                note(q)
                spent = cost(world, b, overhead)
                out.executions += bool(b.tests)
                out.test_time += spent
                now += spent
                answer = result(b)
        except StopIteration:
            note(q)
    else:
        running: dict[Build, tuple[float, float]] = {}  # build -> (started, ends)
        while True:
            need, q = replay({})
            note(q)
            if need is None:
                break
            wanted, tick = [], 0
            heap: list[tuple[float, int, dict]] = [(-1.0, 0, {})]
            while heap and len(wanted) < runners:
                chance, _, assumed = heapq.heappop(heap)
                b = need if not assumed else replay(assumed)[0]
                if b is None or b.tests is UNKNOWN:
                    continue
                if b not in wanted:
                    wanted.append(b)
                for p, answer in ((b.p, frozenset()), (1 - b.p, UNKNOWN)):
                    if -chance * p >= floor:
                        tick += 1
                        heapq.heappush(heap, (chance * p, tick, {**assumed, b: answer}))
            for b in [b for b in running if b not in wanted]:
                out.test_time += now - running.pop(b)[0]
            for b in wanted:
                if b not in running:
                    running[b] = (now, now + cost(world, b, overhead))
                    out.executions += 1
            now = min(end for _, end in running.values())
            for b in [b for b, (_, end) in running.items() if end <= now]:
                out.test_time += now - running.pop(b)[0]
                known[b] = result(b)
        out.test_time += sum(now - began for began, _ in running.values())
    out.trunk = out.lands[-1] if out.lands else frozenset()
    out.landed_mean /= max(1, len(out.trunk))
    return out


def name_pair(q: Queue, reject: tuple, rerun: bool, floor: float | None) -> tuple[int | None, float, int]:
    """(partner, test time, builds) to find the change that a rejected one does not go with, one build after another.

    ``rerun``: only the failed tests are repeated; otherwise every step runs the whole suite. ``floor``: suspected
    partners are tried first. Then the shortest failing prefix of what was there before is found by binary search."""
    item, before, failed, partner = reject
    if partner is not None:
        return partner, 0.0, 0
    world, spent, builds = q.world, 0.0, 0

    def fails(items: Iterable[int]) -> bool:
        nonlocal spent, builds
        s = frozenset((*items, item))
        tests = world.tests(s)
        b = Build(s, failed & tests if rerun else tests)
        spent, builds = spent + cost(world, b), builds + 1
        return bool(world.failures(s) & failed)

    line = list(before)
    if rerun and q.scope != "full":
        line = [i for i in line if any(i in world.affected[t] for t in failed)] or line
    if floor is not None:
        for i in sorted((i for i in line if q.risk(i, item) >= floor), key=lambda i: -q.risk(i, item)):
            if fails([i]):
                return i, spent, builds
    low, high = 0, len(line)
    while high - low > 1:
        mid = (low + high) // 2
        low, high = (low, mid) if fails(line[:mid]) else (mid, high)
    return (line[low] if line else None), spent, builds


# =================================================================== streams


@dataclass(frozen=True)
class Stream:
    repo: str
    size: int
    number: int
    order: tuple[int, ...]
    returned: int  # changes that conflict textually with an earlier one: sent back before the queue, for every system


ORDERS = 30
SIZES = (4, 8, 16)


def streams(pool: Pool, world: World, size: int, count: int = ORDERS) -> list[Stream]:
    """Up to size/4 families, the rest generated. Each family brings its change B and, by the toss of a coin, the change A
    that conflicts with it or the compatible one (nothing, if no compatible twin exists). The order is random."""
    out = []
    spare = [i for i, c in enumerate(pool.changes) if c.kind == "generated"]
    for number in range(count):
        rng = random.Random(f"{SEED}:{pool.key}:{size}:{number}")
        chosen = []
        for f in rng.sample(pool.families, min(len(pool.families), size // 4)):
            a = f.rival if f.rival and rng.random() < 0.5 else f.twin
            chosen += [pool.index[x] for x in (f.b, a) if x]
        fill = rng.sample(spare, len(spare))
        chosen += [fill.pop() for _ in range(size - len(chosen))]
        rng.shuffle(chosen)
        accepted: list[int] = []
        returned = 0
        for i in chosen:
            while any(frozenset((i, j)) in world.textual for j in accepted):
                returned, i = returned + 1, fill.pop()
            accepted.append(i)
        out.append(Stream(pool.key, size, number, tuple(accepted), returned))
    return out


def conflicts(world: World, order: Iterable[int]) -> list[frozenset[int]]:
    """Pairs of the stream that fail together, by execution. Failures seen only by hidden tests are not included."""
    s = frozenset(order)
    return [m for m, failed, _ in world.smallest if len(m) == 2 and m <= s and failed]


# ------------------------------------------------------------------- systems


@dataclass(frozen=True)
class System:
    name: str
    family: str  # serial | batch | adaptive | RG-first | RG-group | coverage-first | oracle
    scope: str
    size: int = 16
    locate: str = "probe"
    p: float = 0.9

    def policy(self) -> Callable[[Queue], Policy]:
        if self.family in ("serial", "batch", "adaptive"):
            return lambda q: batching(q, self.size, self.locate, self.family == "adaptive", self.p)
        if self.family == "RG-group":
            return lambda q: grouped(q, self.size, self.locate)
        if self.family == "oracle":
            return oracle
        return lambda q: guided(q, self.size, "risk" if self.family.startswith("RG") else "coverage", p=self.p, new=self.family.endswith("new"))


SCOPES = ("full", "select", "reuse")


def baselines(scopes: Iterable[str] = SCOPES, p: float = 0.9) -> list[System]:
    out = []
    for scope in scopes:
        out.append(System(f"serial/{scope}", "serial", scope, 1, p=p))
        for locate in ("halves", "prefix", "probe"):
            out += [System(f"batch{n}-{locate}/{scope}", "batch", scope, n, locate, p) for n in (2, 4, 8, 16)]
            out += [System(f"adaptive{n}-{locate}/{scope}", "adaptive", scope, n, locate, p) for n in (4, 16)]
    return out


OURS = [System("RG-first/select", "RG-first", "select"), System("RG-first/reuse", "RG-first", "reuse"),
        *(System(f"RG-group-{x}/{s}", "RG-group", s, locate=x) for s in SCOPES for x in ("prefix", "probe")),
        System("coverage-first/select", "coverage-first", "select"), System("coverage-first/reuse", "coverage-first", "reuse"),
        *(System(f"{x}/{s}", x, s) for x in ("RG-new", "coverage-new") for s in ("select", "reuse")),  # exploratory, see 1.9
        *(System(f"oracle/{s}", "oracle", s) for s in SCOPES)]
PRIMARY = "RG-first/select"
SHOWN = (PRIMARY, "coverage-first/select", "RG-new/select", "coverage-new/select")

BINS = (0.0, 0.15, 0.5, 0.8)  # lower limits of the classes of risk


def calibrate(worlds: dict[str, World], leave_out: str) -> list[float]:
    """Share of truly conflicting pairs per class of risk, from the other repositories only."""
    hit, n = [0.5] * len(BINS), [1.0] * len(BINS)
    for key, w in worlds.items():
        if key != leave_out:
            for pair, risk in w.risk.items():
                k = max(k for k, x in enumerate(BINS) if risk >= x)
                n[k] += 1
                hit[k] += bool(w.failures(pair))
    return [h / m for h, m in zip(hit, n, strict=True)]


def queue_factory(world: World, order: tuple[int, ...], system: System, rates: list[float],
                  risk: dict[frozenset[int], float] | None = None) -> Callable[[], Queue]:
    scores = world.risk if risk is None else risk

    def score(i: int, j: int) -> float:
        return scores.get(frozenset((i, j)), 0.0)

    def chance(i: int, j: int) -> float:
        x = score(i, j)
        return rates[max(k for k, low in enumerate(BINS) if x >= low)]

    return lambda: Queue(order, world, system.scope, score, chance)


def analysis_seconds(world: World, order: Iterable[int], as_built: bool = True) -> float:
    """Processor time to index the base and every change from nothing and to compare all pairs. ``as_built`` uses the time of
    the detector as it is; otherwise source text it has read before comes from memory."""
    order = list(order)
    index = world.info["index_base"] + sum(world.info["index_seconds"][i] for i in order)
    if as_built:
        sample = world.info["detect_uncached"]
        return index + sum(sample) / len(sample) * len(order) * (len(order) - 1) / 2
    return index + sum(world.detect_seconds.get(frozenset((i, j)), 0.0) for k, j in enumerate(order) for i in order[:k])


def measure(world: World, order: tuple[int, ...], system: System, rates: list[float], runners: int = 1, overhead: float = 0.0,
            risk: dict[frozenset[int], float] | None = None, naming: bool = True) -> dict:
    """One system on one stream. Times are in suite durations, without the detector's analysis (reported beside it)."""
    fresh = queue_factory(world, order, system, rates, risk)
    out = execute(system.policy(), fresh, runners, overhead=overhead)
    row = {"system": system.name, "runners": runners, "executions": out.executions, "time": out.test_time,
           "landed_all": out.landed_all, "landed_mean": out.landed_mean, "landed": len(out.trunk), "rejected": len(out.rejects)}
    seen: frozenset[str] = frozenset()
    escaped = hidden = 0
    for trunk in out.lands:
        now = world.failures(trunk)
        escaped, seen = escaped + bool(now - seen), seen | now
    if out.lands:
        hidden = len({t.split("::")[0] for t in world.hidden(out.trunk)} - {t.split("::")[0] for t in seen})
    row |= {"escaped": escaped, "escaped_hidden": hidden,
            "wrong": sum(not world.failures(out.trunk | {r[0]}) for r in out.rejects)}
    if naming:
        times, spent, right = [], 0.0, 0
        rerun = system.family in ("RG-first", "RG-new", "coverage-first", "coverage-new", "oracle") or system.locate == "probe"
        for r, at in zip(out.rejects, out.reject_times, strict=True):
            who, more, _ = name_pair(fresh(), r, rerun, 0.15 if system.family.startswith("RG") else None)
            times.append(out.named.get(r[0], at) + more)
            spent += more
            right += who is not None and bool(world.failures(frozenset((who, r[0]))))
        row |= {"name_first": min(times, default=None), "name_all": max(times, default=None), "name_time": spent, "named_right": right}
    return row


def planted(n: int, pairs: Iterable[tuple[int, int]], suite: int = 400, touch: float = 0.05, mixed: float = 0.2, seed: int = 0) -> World:
    """A synthetic repository, for shares of conflicts that the real cases do not reach.

    Every change affects a random ``touch`` of the suite and brings one test, which any other change can affect with
    probability ``mixed``. For a planted pair the test of the later change fails when both are present."""
    rng, pairs = random.Random(seed), [tuple(sorted(x)) for x in pairs]
    affected = {f"t{k}": {i for i in range(n) if rng.random() < touch} for k in range(suite)}
    for j in range(n):
        affected[f"own{j}"] = {j} | {i for i in range(n) if rng.random() < mixed}
    for i, j in pairs:
        affected[f"own{j}"].add(i)
    info = {"repo": "planted", "changes": [[str(i), "planted"] for i in range(n)], "textual": [], "base": [f"t{k}" for k in range(suite)],
            "added": [[f"own{i}"] for i in range(n)], "removed": [[]] * n, "affected": {t: sorted(x) for t, x in affected.items()}, "pairs": []}
    return World(info, {frozenset(x): (frozenset({f"own{x[1]}"}), frozenset()) for x in pairs})


def degraded(world: World, order: Iterable[int], recall: float, alarms: float, seed: str) -> dict[frozenset[int], float]:
    """A detector that flags a truly conflicting pair with chance ``recall`` and any other pair with chance ``alarms``."""
    rng, order = random.Random(seed), sorted(order)
    return {s: 0.6 for k, j in enumerate(order) for i in order[:k]
            if (s := frozenset((i, j))) and rng.random() < (recall if world.predicted(s)[0] else alarms)}


# =================================================================== collecting and storing


def _rows(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []


def collect_pools(only: list[str]) -> None:
    path = OUT / "queue-pools.jsonl"
    have = {r["repo"] for r in _rows(path)}
    todo = [p for k, p in pools(only).items() if k not in have]

    def one(pool: Pool) -> None:
        with tempfile.TemporaryDirectory(prefix="bench-queue-") as t:
            t0 = time.monotonic()
            row = describe(pool, Path(t).resolve())
        with path.open("a") as f:
            f.write(json.dumps(row) + "\n")
        print(f"{pool.key}: {len(pool.changes)} changes, {time.monotonic() - t0:.0f} s", flush=True)

    with ThreadPoolExecutor(1) as pool_:  # processor time is measured per process, so one at a time
        list(pool_.map(one, todo))


def load(only: Iterable[str] = (), rule: bool = False) -> dict[str, World]:
    truth: dict[str, dict] = defaultdict(dict)
    for r in _rows(OUT / "queue-truth.jsonl"):
        truth[r["repo"]][frozenset(r["set"])] = (frozenset(r["failed"]), frozenset(r["hidden"]))
    infos = {r["repo"]: r for r in _rows(OUT / "queue-pools.jsonl")}
    return {k: World(i, truth[k], rule) for k, i in sorted(infos.items()) if not only or k in only}


def whole_modules(world: World, s: frozenset[int], failed: Iterable[str]) -> list[str]:
    """A module that cannot be imported fails all tests it would have had."""
    out: set[str] = set()
    for t in failed:
        inside = {x for x in world.tests(s) if x.startswith(t + "::")} if "::" not in t else set()
        out |= inside or {t}
    return sorted(out)


def collect_truth(only: list[str], jobs: int = 2, chunk: int = 24) -> None:
    """Every single change and pair, then every tree that a system of the comparison asks for with one runner."""
    all_pools = pools(only)
    with tempfile.TemporaryDirectory(prefix="bench-queue-") as t, ThreadPoolExecutor(jobs) as executor:
        mergers = {k: Merger(p, Path(t).resolve() / k) for k, p in all_pools.items()}
        while True:
            worlds = load()
            todo: dict[str, list[frozenset[int]]] = {}
            for k, p in all_pools.items():
                w, n = worlds[k], len(p.changes)
                pairs = [s for j in range(n) for i in range(j) if (s := frozenset((i, j))) not in w.textual]
                todo[k] = [s for s in [frozenset(), *(frozenset([i]) for i in range(n)), *pairs] if s not in w.truth]
            if not any(todo.values()):
                for size in (16, 8, 4):  # the streams of the pass mark first
                    for k, p in all_pools.items():
                        rates = calibrate(worlds, k)
                        for stream in streams(p, worlds[k], size):
                            for system in [*baselines(), *OURS]:
                                measure(worlds[k], stream.order, system, rates, naming=False)
                        todo[k] = list(worlds[k].wanted)
                    if any(todo.values()):
                        break
            left = sum(map(len, todo.values()))
            print(f"{time.strftime('%H:%M:%S')} {left} trees to run: { {k: len(v) for k, v in todo.items() if v} }", flush=True)
            if not left:
                return
            run_sets(all_pools, mergers, worlds, todo, executor, jobs, chunk)


def run_sets(all_pools: dict[str, Pool], mergers: dict[str, Merger], worlds: dict[str, World], todo: dict[str, list[frozenset[int]]],
             executor: ThreadPoolExecutor, jobs: int, chunk: int) -> None:
    work = [(k, v[i : i + chunk]) for k, v in todo.items() for i in range(0, len(v), chunk)]
    random.Random(0).shuffle(work)

    def one(item: tuple[str, list[frozenset[int]]]) -> list[dict]:
        key, sets = item
        m, w, rows = mergers[key], worlds[key], []
        hidden = {p for _, p, _ in all_pools[key].hidden}
        if broken := [sorted(s) for s in sets if m.listing(s) is None]:
            raise RuntimeError(f"{key}: requested sets that do not merge: {broken[:3]}")
        for s, r in zip(sets, run_trees(m, sets), strict=True):
            failed = [x for x, state in r["state"].items() if state == "failed"]
            seen = {x for x in r["state"] if x.split("::")[0] not in hidden}
            rows.append({"repo": key, "set": sorted(s), "tree": m.tree_id(s),
                         "failed": whole_modules(w, s, [x for x in failed if x.split("::")[0] not in hidden]),
                         "hidden": sorted(x for x in failed if x.split("::")[0] in hidden),
                         "tests": len(seen), "expected": len(w.tests(s)), "wall": round(r["wall"], 3)})
        return rows

    done, total = 0, sum(map(len, todo.values()))
    with (OUT / "queue-truth.jsonl").open("a") as f:
        for rows in _in_order(executor, one, work, jobs):
            f.writelines(json.dumps(r, separators=(",", ":")) + "\n" for r in rows)
            f.flush()
            done += len(rows)
            if done // 480 != (done - len(rows)) // 480:
                print(f"{time.strftime('%H:%M:%S')} {done} of {total}", flush=True)


def _in_order(executor: ThreadPoolExecutor, f: Callable, work: list, jobs: int):
    """Like map, with only ``jobs`` calls submitted ahead, so that an interruption loses little."""
    waiting: list = []
    for item in work:
        waiting.append(executor.submit(f, item))
        if len(waiting) > jobs:
            yield waiting.pop(0).result()
    for x in waiting:
        yield x.result()


# =================================================================== the comparison


FIELDS = ("executions", "time", "landed_all", "landed_mean", "landed", "rejected", "escaped", "escaped_hidden", "wrong", "name_time", "named_right")
SPECULATION = [*(System(f"serial-p{p}/{s}", "serial", s, 1, p=p) for s in ("full", "select") for p in (0.5, 0.7, 0.9, 0.98)),
               *(System(f"batch{n}-{x}-p{p}/{s}", "batch", s, n, x, p) for s in ("full", "select") for n in (4, 16) for x in ("prefix", "probe") for p in (0.9,)),
               *(x for x in OURS if x.scope != "reuse")]
DEGRADED = [x for x in OURS if x.name in ("RG-first/select", "RG-new/select", "RG-first/reuse", "RG-group-prefix/full", "RG-group-probe/select")]
RECALL, ALARMS, DRAWS = (0.0, 0.25, 0.5, 0.75, 0.9, 1.0), (0.0, 0.02, 0.05, 0.1, 0.25, 0.5), 5


def _simulate(job: tuple[str, str]) -> list[dict]:
    """One part of the comparison for one repository: sums per group of streams."""
    part, key = job
    worlds = load(rule=True)
    world, pool = worlds[key], pools([key])[key]
    rates, sums = calibrate(worlds, key), {}
    base = [bool(w.predicted(s)[0]) for k, w in worlds.items() if k != key for s in w.risk]
    prior = (sum(base) + 0.5) / (len(base) + 1)

    def add(stream: Stream, row: dict, **more) -> None:
        pairs = conflicts(world, stream.order)
        group = {"part": part, "repo": key, "n": stream.size, "pairs": len(pairs), "members": len(frozenset().union(*pairs)),
                 "system": row["system"], "runners": row["runners"], **more}
        total = sums.setdefault(json.dumps(group), {**group, "count": 0, "named": 0, "returned": 0, "analysis": 0.0, "analysis_cached": 0.0, **dict.fromkeys((*FIELDS, "name_first"), 0)})
        total["count"] += 1
        total["returned"] += stream.returned
        if row["system"].startswith("RG"):
            total["analysis"] += analysis_seconds(world, stream.order)
            total["analysis_cached"] += analysis_seconds(world, stream.order, as_built=False)
        for f in FIELDS:
            total[f] += row[f]
        if row["name_first"] is not None:
            total["named"] += 1
            total["name_first"] += row["name_first"]

    if part == "one":
        for size in SIZES:
            for stream in streams(pool, world, size):
                for system in [*baselines(), *OURS]:
                    add(stream, measure(world, stream.order, system, rates))
    elif part == "overhead":  # every build also needs a tenth of a suite to be set up
        for stream in streams(pool, world, 16):
            for system in [*baselines(), *OURS]:
                add(stream, measure(world, stream.order, system, rates, overhead=0.1))
    elif part == "runners":
        for stream in streams(pool, world, 16)[:10]:  # building ahead on 64 machines is slow to simulate
            for runners in (1, 4, 64):
                for system in SPECULATION:
                    add(stream, measure(world, stream.order, system, rates, runners))
    elif part == "degraded":
        for stream in streams(pool, world, 16):
            for recall in RECALL:
                for alarms in ALARMS:
                    flagged, silent = recall * prior + alarms * (1 - prior), (1 - recall) * prior + (1 - alarms) * (1 - prior)
                    hit = recall * prior / flagged if flagged else 0.0
                    miss = (1 - recall) * prior / silent if silent else 0.0
                    for draw in range(DRAWS):
                        risk = degraded(world, stream.order, recall, alarms, f"{key}:{stream.number}:{recall}:{alarms}:{draw}")
                        for system in DEGRADED:
                            add(stream, measure(world, stream.order, system, [miss, miss, hit, hit], risk=risk, naming=False) | {"name_time": 0, "named_right": 0, "name_first": None},
                                recall=recall, alarms=alarms)
    else:
        raise ValueError(part)
    audit = [sorted(s) for s in random.Random(key).sample(sorted(world.wanted, key=sorted), min(40, len(world.wanted)))]
    return [*sums.values(), {"part": f"{part}-audit", "repo": key, "asked_by_rule": len(world.wanted), "sample": audit}]


def simulate(parts: list[str]) -> None:
    from concurrent.futures import ProcessPoolExecutor

    for part in parts or ["one", "overhead", "runners", "degraded"]:
        with ProcessPoolExecutor(2) as executor:
            rows = [r for got in executor.map(_simulate, [(part, k) for k in load()]) for r in got]
        (OUT / f"queue-sim-{part}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        print(part, len(rows), "groups", flush=True)


def audit(only: list[str]) -> None:
    """Run a random sample of the trees for which a secondary analysis used the rule."""
    all_pools, worlds = pools(only), load()
    todo: dict[str, list[frozenset[int]]] = defaultdict(list)
    for f in sorted(OUT.glob("queue-sim-*.jsonl")):
        for r in _rows(f):
            if r["part"].endswith("-audit") and r["repo"] in all_pools:
                todo[r["repo"]] += [s for x in r["sample"] if (s := frozenset(x)) not in worlds[r["repo"]].truth and s not in todo[r["repo"]]]
    with tempfile.TemporaryDirectory(prefix="bench-queue-") as t, ThreadPoolExecutor(2) as executor:
        mergers = {k: Merger(p, Path(t).resolve() / k) for k, p in all_pools.items()}
        run_sets(all_pools, mergers, worlds, todo, executor, 2, 24)


def rule_check(worlds: dict[str, World]) -> dict:
    """The rule against every executed tree of more than two changes."""
    out: dict = {"trees": 0, "larger": 0, "larger_failing": 0, "wrong_verdict": 0, "wrong_tests": 0, "wrong_count": 0, "examples": []}
    counts = {(r["repo"], tuple(r["set"])): r["tests"] == r["expected"] for r in _rows(OUT / "queue-truth.jsonl")}
    for k, w in worlds.items():
        for s, (failed, hidden) in w.truth.items():
            out["trees"] += 1
            if len(s) > 2:
                guess = w.predicted(s)
                out["larger"] += 1
                out["larger_failing"] += bool(failed)
                out["wrong_verdict"] += bool(failed) != bool(guess[0])
                out["wrong_tests"] += failed != guess[0]
                out["wrong_count"] += not failed and not counts[k, tuple(sorted(s))]
                if bool(failed) != bool(guess[0]) and len(out["examples"]) < 20:
                    out["examples"].append([k, sorted(s), sorted(failed), sorted(guess[0])])
    return out


# =================================================================== tables


def _mean(rows: list[dict], field: str = "time", minutes: float | None = None, per: str = "count", analysis: str = "analysis") -> float | None:
    """Mean per stream. With ``minutes`` (the declared suite) the analysis time is added, in suite durations."""
    n = sum(r[per] for r in rows)
    if not n:
        return None
    return sum(r[field] + (r[analysis] / (60 * minutes) if minutes else 0.0) for r in rows) / n


def _by_system(rows: Iterable[dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        out[r["system"]].append(r)
    return out


def _best(groups: dict[str, list[dict]], scopes: tuple[str, ...], field: str = "time") -> str:
    names = [n for n, rows in groups.items() if n.split("/")[1] in scopes and n.startswith(("serial", "batch", "adaptive"))]
    return min(names, key=lambda n: (_mean(groups[n], field), n))


def saving(ours: list[dict], theirs: list[dict], field: str = "time", minutes: float | None = 10, analysis: str = "analysis") -> dict:
    """1 - ours / theirs, with a 95% interval from drawing repositories."""
    from .stats import cluster_bootstrap

    def stat(rows: list[dict]) -> float | None:
        a, b = [r for r in rows if r["side"]], [r for r in rows if not r["side"]]
        base = _mean(b, field)
        return 1 - _mean(a, field, minutes, analysis=analysis) / base if a and base else None

    rows = [{**r, "side": True} for r in ours] + [{**r, "side": False} for r in theirs]
    low, high = cluster_bootstrap(rows, lambda r: r["repo"], stat, n=2000) or (None, None)
    return {"saving": stat(rows), "low": low, "high": high}


def report(_: list[str]) -> None:
    """Every table of research/i3-queue.md, as text and in queue-summary.json."""
    sim = {p: [r for r in _rows(OUT / f"queue-sim-{p}.jsonl") if r["part"] == p] for p in ("one", "overhead", "runners", "degraded")}
    out: dict = {}

    def table(key: str, head: list[str], rows: list[list]) -> None:
        out[key] = [dict(zip(head, r, strict=True)) for r in rows]
        print(f"\n### {key}\n\n| {' | '.join(head)} |\n|{'---|' * len(head)}")
        for r in rows:
            print("| " + " | ".join("" if x is None else f"{x:.3f}" if isinstance(x, float) else str(x) for x in r) + " |")

    def compare(rows: list[dict], label: list, minutes: float | None = 10) -> list[list]:
        groups, lines = _by_system(rows), []
        for name in [_best(groups, ("full",)), _best(groups, ("full", "select")), _best(groups, ("reuse",)), *(x.name for x in OURS)]:
            g = groups[name]
            fair = ("full", "select") if not name.endswith("reuse") else ("reuse",)
            s = saving(g, groups[_best(groups, fair)], minutes=minutes)
            lines.append([*label, name, _mean(g, "executions"), _mean(g), s["saving"], s["low"], s["high"], sum(r["escaped"] for r in g),
                          sum(r["escaped_hidden"] for r in g), sum(r["wrong"] for r in g), _mean(g, "name_first", per="named"), _mean(g, "name_time")])
        return lines

    head = ["system", "executions", "test time", "saving at 10 min", "low", "high", "bad on trunk", "hidden", "wrongly rejected", "first pair named", "naming"]
    table("by size", ["n", *head], [x for n in SIZES for x in compare([r for r in sim["one"] if r["n"] == n], [n])])
    table("all baselines at 16", ["system", "executions", "test time"], sorted(
        ([k, _mean(g, "executions"), _mean(g)] for k, g in _by_system(r for r in sim["one"] if r["n"] == 16).items()), key=lambda r: r[2]))

    lines = []
    for n in SIZES:
        rows = [r for r in sim["one"] if r["n"] == n]
        for what, keys in (("pairs", sorted({r["pairs"] for r in rows})), ("members", sorted({r["members"] for r in rows}))):
            for k in keys:
                g = _by_system(r for r in rows if r[what] == k)
                b = _best(g, ("full", "select"))
                lines.append([n, what, k, sum(r["count"] for r in g[b]), len({r["repo"] for r in g[b]}), b, _mean(g[b]),
                              *(_mean(g[x]) for x in SHOWN), _mean(g["oracle/select"]), *(saving(g[x], g[b])["saving"] for x in SHOWN)])
    table("by conflicts", ["n", "group", "value", "streams", "repositories", "best baseline", "its time", *SHOWN, "oracle", *(f"saving {x}" for x in SHOWN)], lines)

    big = _by_system(r for r in sim["one"] if r["n"] == 16)
    base = big[_best(big, ("full", "select"))]
    table("suite duration", ["system", "minutes", "analysis as built (s)", "analysis with cache (s)", "saving as built", "low", "high", "saving with cache", "low ", "high "], [
        [x, m, _mean(big[x], "analysis"), _mean(big[x], "analysis_cached"), *saving(big[x], base, minutes=m).values(),
         *saving(big[x], base, minutes=m, analysis="analysis_cached").values()] for x in (PRIMARY, "RG-new/select") for m in (1 / 60, 1, 10, 30, None)])
    calm, busy = ({k: [r for r in g if bool(r["pairs"]) == x] for k, g in big.items()} for x in (False, True))
    names = [k for k in big if k.split("/")[1] != "reuse" and k.startswith(("serial", "batch", "adaptive"))]
    lines = []
    for f in (0.0, 0.01, 0.05, 0.1, 0.2, 0.3, 0.5, 0.75, 1.0):  # the best baseline is chosen again for every mixture
        def mixed(k: str, analysis: str = "analysis", minutes: float | None = 10) -> float:
            return (1 - f) * _mean(calm[k], "time", minutes, analysis=analysis) + f * _mean(busy[k], "time", minutes, analysis=analysis)  # noqa: B023

        b = min(names, key=mixed)
        lines.append([f, b, mixed(b), *(1 - mixed(x, a) / mixed(b) for x in (PRIMARY, "RG-new/select") for a in ("analysis", "analysis_cached")),
                      1 - mixed("coverage-new/select") / mixed(b)])
    table("share of streams with a conflict (16 changes, 10 min)", ["share", "best baseline", "its time", "RG-first as built", "RG-first with cache", "RG-new as built",
                                                                     "RG-new with cache", "coverage-new"], lines)
    table("by repository", ["repository", "streams", "pairs per stream", "its best baseline", "its time", "best baseline overall", *SHOWN, "oracle"], [
        [k, sum(r["count"] for r in g[PRIMARY]), sum(r["pairs"] * r["count"] for r in g[PRIMARY]) / sum(r["count"] for r in g[PRIMARY]),
         (b := _best(g, ("full", "select"))), _mean(g[b]), _mean(g[base[0]["system"]]), *(_mean(g[x]) for x in SHOWN), _mean(g["oracle/select"])]
        for k in sorted({r["repo"] for r in sim["one"]}) for g in [_by_system(r for r in sim["one"] if r["n"] == 16 and r["repo"] == k)]])
    if sim["overhead"]:
        table("a tenth of a suite to set up every build", head, compare(sim["overhead"], []))
    if sim["runners"]:
        lines = []
        for runners in (1, 4, 64):
            g = _by_system(r for r in sim["runners"] if r["runners"] == runners)
            quick, cheap = _best(g, ("full", "select"), "landed_all"), _best(g, ("full", "select"))
            for name in dict.fromkeys([quick, cheap, *(x.name for x in OURS if x.name in g)]):
                s = saving(g[name], g[quick], "landed_all")
                lines.append([runners, name, _mean(g[name], "executions"), _mean(g[name]), _mean(g[name], "landed_all"), _mean(g[name], "landed_mean"),
                              s["saving"], s["low"], s["high"], sum(r["escaped"] for r in g[name])])
        table("runners", ["runners", "system", "executions", "test time", "all landed", "mean landed", "sooner than the quickest baseline", "low", "high", "bad on trunk"], lines)
    if sim["degraded"]:
        lines = []
        for x in DEGRADED:
            best = big[_best(big, ("reuse",) if x.scope == "reuse" else ("full", "select"))]
            for recall in RECALL:
                rows = [[r for r in sim["degraded"] if r["system"] == x.name and r["recall"] == recall and r["alarms"] == a] for a in ALARMS]
                lines.append([x.name, recall, *(1 - _mean(g) / _mean(best) for g in rows)])
        table("degraded detector: saving in test time, without analysis", ["system", "recall", *(f"alarms {a}" for a in ALARMS)], lines)

    worlds = load()
    lines = []
    for k, w in worlds.items():
        flags = [(bool(w.truth[s][0]), risk >= 0.15, w.kind[min(s)] == w.kind[max(s)] == "real") for s, risk in w.risk.items() if s in w.truth]
        lines.append([k, len(flags), sum(c for c, _, _ in flags), sum(c and f for c, f, _ in flags), sum(f and not c for c, f, _ in flags),
                      sum(not c for c, _, _ in flags), sum(f and not c and real for c, f, real in flags), sum(not c and real for c, _, real in flags),
                      sum(w.info["detect_uncached"]) / 25])
    lines.append(["all", *(sum(x[i] for x in lines) for i in range(1, 8)), sum(x[8] for x in lines) / len(lines)])
    table("detector on all pairs", ["repository", "pairs", "conflicts", "found", "false alarms", "compatible pairs", "false alarms, both real", "compatible, both real", "seconds per pair"], lines)
    out["rule"] = rule_check(worlds)
    print("\nrule:", json.dumps(out["rule"]))
    out["planted"] = planted_sweep()
    table("planted (synthetic)", list(out["planted"][0]), [list(r.values()) for r in out["planted"]])
    (OUT / "queue-summary.json").write_text(json.dumps(out, indent=1) + "\n")


def planted_sweep(n: int = 16, draws: int = 60) -> list[dict]:
    """Shares of conflicting changes from none to all, with disjoint planted pairs."""
    out = []
    systems = [*baselines(("full", "select")), *(x for x in OURS if x.scope != "reuse")]
    for k in range(n // 2 + 1):
        for recall, alarms in ((1.0, 0.0), (0.8, 0.1), (0.5, 0.1)):
            total: dict[str, float] = defaultdict(float)
            for d in range(draws):
                rng = random.Random(f"{SEED}:{k}:{d}")
                line = rng.sample(range(n), n)
                w = planted(n, [(line[2 * i], line[2 * i + 1]) for i in range(k)], seed=d)
                order = tuple(rng.sample(range(n), n))
                risk = degraded(w, order, recall, alarms, f"{k}:{d}:{recall}")
                for x in systems:
                    total[x.name] += measure(w, order, x, [0.005, 0.005, 0.5, 0.5], risk=risk, naming=False)["time"] / draws
            best = min((x for x in total if not x.startswith(("RG", "cov", "ora"))), key=lambda x: total[x])
            out.append({"share": 2 * k / n, "recall": recall, "alarms": alarms, "best baseline": best, "its time": total[best], "oracle": total["oracle/select"],
                        **{f"saving {x}": 1 - total[x] / total[best] for x in SHOWN}})
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    steps = {"pools": collect_pools, "truth": collect_truth, "simulate": simulate, "audit": audit, "report": report}
    ap.add_argument("step", choices=steps)
    ap.add_argument("names", nargs="*", help="repositories, or parts of the simulation")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    steps[args.step](args.names)


if __name__ == "__main__":
    main()
