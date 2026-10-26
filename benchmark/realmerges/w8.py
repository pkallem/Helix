"""W8, stage 1: merges that Git makes without a conflict, and whose recorded tree differs from Git's in program code.

Rules: docs/RESEARCH_AGENDA.md, W8, and research/realmerges.md, section 6. Only Git runs here, no code of a project.

    python -m realmerges.w8 pilot            the 20 projects of R4 (clones exist)
    python -m realmerges.w8 frame [WORKERS]  the ranked frame, until the time limit
    python -m realmerges.w8 summary
"""

from __future__ import annotations

import ast
import io
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tokenize
import warnings
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

from . import projects
from .common import CACHE, DATA, append, is_source, load, permissive

MIN_MERGES, LIMIT_SECONDS, KEEP_FREE = 50, 3 * 3600, 4e9
ROOM = 1.2e9  # what the clones that run side by side may need on top of KEEP_FREE
PATCHES = CACHE / "w8" / "patches"
VERSION = re.compile(r"_*(version|version_info|version_tuple)_*", re.I)


# ----------------------------------------------------------------------------- the filter


class _Plain(ast.NodeTransformer):
    """Removes statements that give a literal to a name such as ``__version__``."""

    def _drop(self, node, targets):
        names = [t.id if isinstance(t, ast.Name) else t.attr if isinstance(t, ast.Attribute) else "" for t in targets]
        if node.value is not None and all(VERSION.fullmatch(n) for n in names):
            try:
                ast.literal_eval(node.value)
                return None
            except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
                pass
        return self.generic_visit(node)

    def visit_Assign(self, node):
        return self._drop(node, node.targets)

    def visit_AnnAssign(self, node):
        return self._drop(node, [node.target])


def _words(source: bytes) -> list[str]:
    """For files that today's Python cannot parse (Python 2): the tokens without comments and blank lines, else the lines without them."""
    text = source.decode("latin-1").replace("\r\n", "\n")
    lines = [x for x in text.split("\n") if not re.match(r"\s*_*(version|version_info)_*\s*=\s*[\"'(]", x, re.I)]
    skip = {tokenize.COMMENT, tokenize.NL}
    try:
        return [t.string for t in tokenize.generate_tokens(io.StringIO("\n".join(lines)).readline) if t.type not in skip]
    except (tokenize.TokenError, SyntaxError):
        return [x.rstrip() for x in lines if x.strip() and not x.strip().startswith("#")]


def differs(before: bytes | None, after: bytes | None) -> bool:
    """Whether the program code differs, beyond comments, blank lines and version strings."""
    if before is None or after is None:
        return any(w.strip() for w in _words(before or after or b""))
    if before == after:
        return False
    try:
        one, two = (ast.dump(_Plain().visit(ast.parse(x))) for x in (before, after))
        return one != two
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return _words(before) != _words(after)


def only_docstrings(before: bytes | None, after: bytes | None) -> bool:
    """Recorded, not used to drop anything."""
    if before is None or after is None:
        return False

    def bare(source: bytes) -> str:
        tree = ast.parse(source)
        for n in ast.walk(tree):
            if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and ast.get_docstring(n, clean=False) is not None:
                n.body = n.body[1:]
        return ast.dump(_Plain().visit(tree))

    try:
        return bare(before) == bare(after)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return False


# --------------------------------------------------------------------------------- merges


class Repo:
    """A bare clone. New objects go to a directory of their own, so that the clone stays as it is."""

    def __init__(self, path: Path):
        self.path, self.tmp = path, tempfile.TemporaryDirectory(dir=CACHE / "w8")
        (Path(self.tmp.name) / "pack").mkdir()
        self.env = {"PATH": os.environ["PATH"], "HOME": str(CACHE), "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "LC_ALL": "C",
                    "GIT_DIR": str(path if (path / "objects").is_dir() else path / ".git"), "GIT_OBJECT_DIRECTORY": self.tmp.name,
                    "GIT_ALTERNATE_OBJECT_DIRECTORIES": str((path if (path / "objects").is_dir() else path / ".git") / "objects"), "GIT_NO_LAZY_FETCH": "1"}  # fmt: skip

    def __call__(self, *args: str, input: bytes | None = None, ok: tuple[int, ...] = (0,)) -> bytes:
        p = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *args], env=self.env, input=input, capture_output=True, timeout=1800)
        if p.returncode not in ok:
            raise projects.GitError(p.stderr.decode(errors="replace")[-300:])
        return p.stdout

    def blob(self, tree: str, path: str) -> bytes | None:
        try:
            return self("cat-file", "blob", f"{tree}:{path}")
        except projects.GitError:  # the path is not there, or is a submodule
            return None


def automatic(repo: Repo, pairs: list[tuple[str, str]]) -> list[tuple[bool, str]]:
    """(clean, tree) for each pair of commits."""
    if not pairs:
        return []
    out = repo("merge-tree", "--write-tree", "--allow-unrelated-histories", "--no-messages", "--name-only", "--stdin", input="".join(f"{a} {b}\n" for a, b in pairs).encode(), ok=(0, 1))
    parts, i, rows = out.split(b"\0"), 0, []
    while i + 1 < len(parts):
        rows.append((parts[i] == b"1", parts[i + 1].decode()))
        i += 2
        while parts[i]:  # files with a textual conflict
            i += 1
        i += 1
    if len(rows) != len(pairs):
        raise projects.GitError(f"{len(pairs)} merges, {len(rows)} answers")
    return rows


def sift(repo: Repo, name: str) -> tuple[dict, list[dict]]:
    """Counts, and the merges whose recorded code is not Git's."""
    count: Counter = Counter()
    merges = []
    for line in repo("log", "--min-parents=2", "--format=%H %T %cs %P", "HEAD").decode().splitlines():
        sha, tree, date, *parents = line.split()
        count["merges"] += 1
        if len(parents) != 2:
            count["more than two parents"] += 1
        else:
            merges.append((sha, tree, date, *parents))
    found = []
    for (sha, tree, date, a, b), (clean, auto) in zip(merges, automatic(repo, [(m[3], m[4]) for m in merges]), strict=True):
        if not clean:
            count["textual conflict"] += 1
            continue
        if auto == tree:
            count["clean, same tree"] += 1
            continue
        bases = repo("merge-base", "--all", a, b, ok=(0, 1)).decode().split()
        if not bases:
            count["no common history"] += 1
            continue
        paths = [os.fsdecode(p) for p in repo("diff-tree", "-r", "-z", "--no-renames", "--name-only", auto, tree).split(b"\0") if p]
        source = [p for p in paths if is_source(p)]
        if not source:
            count["clean, no program file differs"] += 1
            continue
        files = {p: (repo.blob(auto, p), repo.blob(tree, p)) for p in source}
        code = [p for p in source if differs(*files[p])]
        if not code:
            count["clean, only comments, layout or version differ"] += 1
            continue
        count["clean, code differs"] += 1
        patch = repo("diff-tree", "-p", "--no-renames", "--no-ext-diff", "--no-textconv", auto, tree, "--", *code)
        body = [x for x in patch.split(b"\n") if x[:1] in b"+-" and x[:3] not in (b"+++", b"---") and x]
        found.append({"project": name, "sha": sha, "date": date, "a": a, "b": b, "bases": bases, "automatic": auto, "recorded": tree, "code": code, "other": len(paths) - len(code),
                      "plus": sum(x[:1] == b"+" for x in body), "minus": sum(x[:1] == b"-" for x in body),
                      "only docstrings": all(only_docstrings(*files[p]) for p in code), "recorded equals a parent": tree in repo("rev-parse", a + "^{tree}", b + "^{tree}").decode().split(),
                      "one side in the other": a in bases or b in bases})  # fmt: skip
        PATCHES.mkdir(parents=True, exist_ok=True)
        (PATCHES / f"{name}-{sha[:12]}.diff").write_bytes(patch)
    return dict(count), found


# ------------------------------------------------------------------------------- projects


def free() -> float:
    return shutil.disk_usage(CACHE).free


def examine(name: str, url: str, version: str) -> tuple[dict, list[dict]]:
    """Clone if needed, sift, and delete what was cloned here."""
    path, new = CACHE / "repos" / f"{name}.git", False
    if not path.exists():
        with tempfile.TemporaryDirectory(dir=CACHE / "w8") as t:  # commits only: cheap, and most projects end here
            projects.git("clone", "-q", "--bare", "--single-branch", "--no-tags", "--filter=tree:0", url, f"{t}/r", timeout=600)
            merges = len(projects.git("rev-list", "--min-parents=2", "--max-parents=2", "HEAD", cwd=Path(t) / "r").split())
        if merges < MIN_MERGES:
            return {"drop": "fewer than 50 merges", "merges": merges}, []
        if free() < KEEP_FREE + ROOM:
            return {"drop": "disk", "merges": merges}, []
        path, new = projects.clone(f"w8-{name}", url), True
        if path is None:
            return {"drop": "clone over 300 MB or 10 minutes", "merges": merges}, []
    try:
        repo = Repo(path)
        counts, found = sift(repo, name)
        repo.tmp.cleanup()
        head = projects.git("rev-parse", "HEAD", cwd=path).strip()
        if counts.get("merges", 0) - counts.get("more than two parents", 0) < MIN_MERGES:
            return {"drop": "fewer than 50 merges", "head": head, **counts}, found
        return {"head": head, **counts}, found
    finally:
        if new:
            shutil.rmtree(path, ignore_errors=True)


def one(name: str, rank: int, seen: set[str]) -> dict:
    start = time.monotonic()
    row: dict = {"project": name, "rank": rank}
    found: list[dict] = []
    try:
        info = projects.pypi(name)
        url = projects.repository(info["info"])
        row |= {"url": url, "version": info["info"]["version"]}
        if not url or url in seen:
            row["drop"] = "repository already seen" if url else "no GitHub repository"
        elif not permissive(info["info"]):
            row["drop"] = "license"
        elif not any(re.search(r"-(py2\.)?py3-none-any\.whl$", f["filename"]) for f in info["urls"]):
            row["drop"] = "no pure wheel"
        else:
            seen.add(url)
            more, found = examine(name, url, row["version"])
            row |= more
    except (projects.GitError, OSError, subprocess.TimeoutExpired) as e:
        row["drop"] = f"error: {type(e).__name__}: {str(e)[-200:]}"
    for f in found:
        append("w8/differences", f)
    append("w8/projects", {**row, "seconds": round(time.monotonic() - start, 1)})
    return row


def go(names: list[tuple[int, str]], workers: int) -> None:
    """In list order. The limit is on the sum of the projects' times, whatever runs side by side."""
    (DATA / "w8").mkdir(parents=True, exist_ok=True)
    (CACHE / "w8").mkdir(exist_ok=True)
    rows = load("w8/projects")
    done, seen = {r["project"] for r in rows}, {r["url"] for r in rows if r.get("url")}
    todo = iter([(k, n) for k, n in names if n not in done])
    with ThreadPoolExecutor(workers) as pool:
        running: set = set()
        while True:
            while len(running) < workers and sum(r["seconds"] for r in load("w8/projects")) < LIMIT_SECONDS and free() > KEEP_FREE + ROOM and (nxt := next(todo, None)):
                running.add(pool.submit(one, nxt[1], nxt[0], seen))
            if not running:
                break
            ready, running = wait(running, return_when=FIRST_COMPLETED)
            for r in ready:
                row = r.result()
                print(row["rank"], row["project"], row.get("drop") or {k: v for k, v in row.items() if k not in ("head", "url", "version", "project", "rank")}, flush=True)


def summary(draw: int = 0) -> None:
    rows, found, total = load("w8/projects"), load("w8/differences"), Counter()
    kept = [r for r in rows if "drop" not in r]
    print("looked at", len(rows), "up to rank", max(r["rank"] for r in rows), "| time", round(sum(r["seconds"] for r in rows)), "s |", Counter(re.sub(r"(error: \w+).*", r"\1", r.get("drop", "used"), flags=re.S) for r in rows))
    for r in sorted(kept, key=lambda r: r["rank"]):
        c = {k: v for k, v in r.items() if isinstance(v, int) and k not in ("rank", "seconds")}
        total.update(c)
        print(r["rank"], r["project"], c)
    names = {r["project"] for r in kept}
    found = [f for f in found if f["project"] in names]
    print("ALL", len(kept), dict(total))
    print("differences", len(found), "in", len({f["project"] for f in found}), "projects;", {k: sum(f[k] for f in found) for k in ("only docstrings", "recorded equals a parent", "one side in the other")})
    print("by year", sorted(Counter(f["date"][:4] for f in found).items()))
    for f in random.Random(0).sample(sorted(found, key=lambda f: (f["project"], f["sha"])), min(draw, len(found))):
        print(json.dumps({k: f[k] for k in ("project", "sha", "date", "code", "plus", "minus")}))


def main() -> None:
    warnings.simplefilter("ignore", SyntaxWarning)  # from parsing old code
    names = list(enumerate(projects.frame(), 1))
    if sys.argv[1] == "pilot":
        pilot = {p["project"] for p in load("projects") if "head" in p and "drop" not in p}
        go([(k, n) for k, n in names if n in pilot], 1)
    elif sys.argv[1] == "frame":
        go(names, int(sys.argv[2]) if len(sys.argv) > 2 else 3)
    else:
        summary(int(sys.argv[2]) if len(sys.argv) > 2 else 0)


if __name__ == "__main__":
    main()
