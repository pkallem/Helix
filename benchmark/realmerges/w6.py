"""Tools for planting conflicts in real merges. The instructions are in W6_PLANTING.md.

    python -m realmerges.w6 list                          the merges, and what is there already
    python -m realmerges.w6 open P01 [--twin]             working copies of base, a and b, with stored patches applied
    python -m realmerges.w6 run P01 a|b|merge|base [--twin] [--test FILE]    the project's tests, or one file, in the sandbox
    python -m realmerges.w6 save P01 [--twin]             writes a.patch and b.patch from the working copies
    python -m realmerges.w6 validate P01 [--twin]         checks every condition by running it
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from helix.core.gitio import Git, GitError
from helix.verify.trees import Trees

from . import projects
from .common import CACHE, DATA, is_source, load
from .study import JOBS, Suite, judge

TOP, WORK = DATA / "w6", CACHE / "w6"
FILES = ("a.patch", "b.patch", "test_a.py", "test_b.py", "note.md", "subjects.json")
MOST_LINES, RUNS = 40, 3


def merges() -> list[dict]:
    return json.loads((TOP / "sample.json").read_text())["merges"]


def find(name: str) -> dict:
    for m in merges():
        if m["id"] == name:
            return m
    raise SystemExit(f"there is no merge {name}")


def folder(name: str, twin: bool) -> Path:
    return TOP / ("twins" if twin else "planted") / name


def digest(d: Path) -> str:
    return hashlib.sha256("\0".join(f"{f}\0{(d / f).read_text()}" for f in FILES).encode()).hexdigest()


class Merge:
    """One merge with its clone, its environment and its test suite."""

    def __init__(self, m: dict):
        self.m, self.id = m, m["id"]
        row = next(p for p in load("projects") if p["project"] == m["project"] and "selected" in p)
        self.repo = projects.clone(m["project"], row["url"], row["head"])
        self.env = projects.build_env(m["project"], row["version"], Git(self.repo))
        self.trees = Trees(self.repo, publish=True)
        self.suite = Suite(m["project"], self.trees, self.env, row["filterwarnings_cleared"])

    def close(self) -> None:
        self.trees.close()

    def patched(self, side: str, patch: str) -> str:
        """The commit that has the patch on top of one side."""
        if not patch.strip():
            raise ValueError(f"{side}.patch is empty")
        with tempfile.TemporaryDirectory(dir=self.trees.top) as d:
            index = Path(d) / "index"
            self.trees.git("read-tree", self.m[side], index=index)
            self.trees.git("apply", "--cached", "--whitespace=nowarn", "-", index=index, input=patch.encode())
            tree = self.trees.git("write-tree", index=index).decode().strip()
        return self.trees.commit(tree, self.m[side])

    def merged(self, a: str, b: str) -> tuple[str, list[str]]:
        tree, clash = self.trees.merge(a, b)
        return self.trees.commit(tree, a, b), clash


def where(name: str, twin: bool) -> Path:
    return WORK / (name + ("-twin" if twin else ""))


def open_copies(x: Merge, twin: bool) -> None:
    top = where(x.id, twin)
    if top.exists():
        raise SystemExit(f"{top} exists; delete it yourself if you want to start again")
    top.mkdir(parents=True)
    projects.git("worktree", "prune", cwd=x.repo)
    for side in ("base", "a", "b"):
        projects.git("worktree", "add", "-q", "--detach", str(top / side), x.m[side], cwd=x.repo)
    stored = folder(x.id, twin)
    if twin and not (stored / "a.patch").exists():
        stored = folder(x.id, False)
    for side in "ab":
        if (stored / f"{side}.patch").exists():
            projects.git("apply", "--whitespace=nowarn", str((stored / f"{side}.patch").resolve()), cwd=top / side)
            print(f"applied {stored / f'{side}.patch'}")
    folder(x.id, twin).mkdir(parents=True, exist_ok=True)
    print(f"working copies: {top}/base (do not edit), {top}/a, {top}/b\nyour files go to: {folder(x.id, twin)}")


def state(x: Merge, twin: bool, which: str) -> str:
    """The commit for what the working copies hold now."""
    top = where(x.id, twin)
    if which == "base":
        return x.m["base"]
    if which in "ab":
        return x.trees.snapshot(top / which)
    commit, clash = x.merged(x.trees.snapshot(top / "a"), x.trees.snapshot(top / "b"))
    if clash:
        raise SystemExit(f"textual conflict in {', '.join(clash)}")
    return commit


def show(run: dict, before: dict | None = None) -> None:
    out = run["outcomes"]
    bad = sorted(t for t, s in out.items() if s in ("failed", "error"))
    old = {t for t, s in before["outcomes"].items() if s in ("failed", "error")} if before else set()
    print(f"{sum(s == 'passed' for s in out.values())} passed, {len(bad)} failed" + (f", {len(set(bad) & old)} of them also without your edit" if before else "") + f", {run['seconds']} s")
    for t in [t for t in bad if t not in old][:15]:
        print(f"-- {t}\n{run['messages'].get(t, '')}")
    if not run["report"]:
        print("no report:", run["killed"] or "", run["tail"][-1500:])


def run(x: Merge, twin: bool, which: str, test: Path | None) -> None:
    tree = x.trees.tree(state(x, twin, which))
    if test:
        show(x.suite.run(tree, only=("test_planted.py", test.read_text())))
    else:
        show(x.suite.run(tree), x.suite.run(x.trees.tree(x.m[which]) if which != "merge" else x.m["merged_tree"]))


def save(x: Merge, twin: bool) -> None:
    for side in "ab":
        now = x.trees.snapshot(where(x.id, twin) / side)
        patch = x.trees.git("diff-tree", "-p", "-r", "--no-color", "--no-ext-diff", "--no-textconv", "--no-renames", x.trees.tree(x.m[side]), x.trees.tree(now)).decode()
        path = folder(x.id, twin) / f"{side}.patch"
        path.write_text(patch)
        print(path, sum(changed_line(s) for s in patch.splitlines()), "changed lines")


def changed_line(s: str) -> bool:
    return s[:1] in ("+", "-") and not s.startswith(("+++ ", "--- "))


# ---------------------------------------------------------------------------------------------- the conditions


def is_test(path: str) -> bool:
    name = path.split("/")[-1]
    return bool({"test", "tests", "testing"} & set(path.split("/")[:-1])) or name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py"


def lost(suite: Suite, before: str, after: str) -> list[str]:
    """Tests that pass on ``before`` and in none of three runs on ``after``."""
    missing = [t for t, s in suite.run(before)["outcomes"].items() if s == "passed"]
    for attempt in range(RUNS):
        now = suite.run(after, attempt)["outcomes"]
        missing = [t for t in missing if now.get(t) != "passed"]
        if not missing:
            break
    return sorted(missing)


def outcome(suite: Suite, tree: str, side: str, text: str) -> str:
    """passes or fails, if every run says so; otherwise what happened."""
    seen = set()
    for attempt in range(RUNS):
        r = suite.run(tree, attempt, (f"test_planted_{side}.py", text))
        got = set(r["outcomes"].values())
        if not r["report"] or not got:
            seen.add("no result")
        elif got <= {"passed"}:
            seen.add("passes")
        elif got & {"failed", "error"}:
            seen.add("fails")
        else:
            seen.add("is skipped")
    return seen.pop() if len(seen) == 1 else "differs from run to run"


def conditions(x: Merge, d: Path, twin: bool, say=print) -> dict:
    """Every condition with its result. It stops early only if the later ones cannot be evaluated."""
    rows: dict[str, bool] = {}
    facts: dict = {}

    def check(name: str, ok: bool, detail: str = "") -> bool:
        rows[name] = bool(ok)
        say(f"{'ok  ' if ok else 'FAIL'} {name}{': ' + detail if detail else ''}")
        return bool(ok)

    def done() -> dict:
        return {"id": x.id, "twin": twin, "ok": all(rows.values()), "conditions": rows, "facts": facts}

    missing = [f for f in FILES if not (d / f).is_file() or not (d / f).read_text().strip()]
    if not check("all files are there and not empty", not missing, ", ".join(missing)):
        return done()
    try:
        subjects = json.loads((d / "subjects.json").read_text())
        good = set(subjects) == {"a", "b"} and all(isinstance(s, str) and 0 < len(s.strip()) <= 100 and "\n" not in s.strip() for s in subjects.values())
    except ValueError:
        good = False
    check('subjects.json has one line of at most 100 characters for "a" and for "b"', good)

    trees, m = x.trees, x.m
    near = {p for s in "ab" for p in trees.changed(m["base"], m[s])}
    dirs = {os.path.dirname(p) for p in near if is_source(p)}
    heads: dict[str, str] = {}
    for s in "ab":
        try:
            heads[s] = x.patched(s, (d / f"{s}.patch").read_text())
        except (GitError, ValueError) as e:
            check(f"{s}.patch applies to {s}", False, str(e)[-300:])
            return done()
        check(f"{s}.patch applies to {s}", True)
        files = trees.changed(m[s], heads[s])
        facts[f"files_{s}"] = files
        check(f"{s}.patch changes Python source and no test", any(is_source(f) for f in files) and not any(map(is_test, files)), ", ".join(files))
        far = [f for f in files if f not in near and os.path.dirname(f) not in dirs]
        check(f"{s}.patch stays in files that the merge touches, or beside them", not far, ", ".join(far))
        size = sum(map(changed_line, (d / f"{s}.patch").read_text().splitlines()))
        check(f"{s}.patch is small (at most {MOST_LINES} changed lines)", size <= MOST_LINES, str(size))
    both, clash = x.merged(heads["a"], heads["b"])
    if not check("the two sides merge without a textual conflict", not clash, ", ".join(clash)):
        return done()

    tree = {"a": trees.tree(heads["a"]), "b": trees.tree(heads["b"]), "both": trees.tree(both)}
    for s, old in (("a", trees.tree(m["a"])), ("b", trees.tree(m["b"])), ("both", m["merged_tree"])):
        gone = lost(x.suite, old, tree[s])
        what = "the merge" if s == "both" else f"side {s}"
        check(f"{what} passes every project test that it passed before", not gone, f"{len(gone)} lost: {', '.join(gone[:5])}" if gone else "")
    with ThreadPoolExecutor(JOBS) as pool:
        got = judge({"a": heads["a"], "b": heads["b"]}, tree["both"], x.suite, trees, pool)
    check("no project test passes on both sides and fails on the merge", got["class"] in ("clean", "flaky"), got.get("reason") or ", ".join(got.get("interference", [])[:5]))

    tests = {s: (d / f"test_{s}.py").read_text() for s in "ab"}
    on_merge = {}
    for s in "ab":
        got = outcome(x.suite, tree[s], s, tests[s])
        check(f"test_{s}.py passes on side {s}", got == "passes", got)
        on_merge[s] = outcome(x.suite, tree["both"], s, tests[s])
        facts[f"test_{s} on the merge"] = on_merge[s]
        facts[f"test_{s} on side {s} without the patch"] = outcome(x.suite, trees.tree(m[s]), s, tests[s])
    if twin:
        first = folder(x.id, False)
        same = [(d / f"{s}.patch").read_text() == (first / f"{s}.patch").read_text() for s in "ab" if (first / f"{s}.patch").is_file()]
        check("the planted pair is there, and at least one patch differs from it", len(same) == 2 and not all(same))
        check("both tests pass on the merge", set(on_merge.values()) == {"passes"}, str(on_merge))
    else:
        check("at least one of the tests fails on the merge, in every run", "fails" in on_merge.values() and set(on_merge.values()) <= {"fails", "passes"}, str(on_merge))
        for s in [s for s in "ab" if on_merge[s] == "fails"]:
            other = "b" if s == "a" else "a"
            half, clash = x.merged(heads["a"] if s == "a" else m["a"], heads["b"] if s == "b" else m["b"])
            got = "textual conflict" if clash else outcome(x.suite, trees.tree(half), s, tests[s])
            check(f"test_{s}.py passes on the merge without {other}.patch, so the two edits cause the failure", got == "passes", got)
    say("for information: " + "; ".join(f"{k}: {v}" for k, v in facts.items() if k.startswith("test_")))
    return done()


def validate(x: Merge, twin: bool) -> bool:
    d = folder(x.id, twin)
    if twin and not x.m["twin"]:
        raise SystemExit(f"{x.id} gets no twin")
    out = conditions(x, d, twin)
    if all((d / f).is_file() for f in FILES):
        out["files_sha256"] = digest(d)
    if d.is_dir():
        (d / "validation.json").write_text(json.dumps(out, indent=1) + "\n")
    print("ALL CONDITIONS HOLD" if out["ok"] else "NOT VALID YET")
    return out["ok"]


def valid(name: str, twin: bool) -> bool:
    """Whether the files as they are now have passed."""
    d = folder(name, twin)
    try:
        seen = json.loads((d / "validation.json").read_text())
        return seen["ok"] and seen["files_sha256"] == digest(d)
    except (OSError, ValueError, KeyError):
        return False


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="what", required=True)
    sub.add_parser("list")
    for name in ("open", "run", "save", "validate"):
        q = sub.add_parser(name)
        q.add_argument("id")
        if name == "run":
            q.add_argument("state", choices=["a", "b", "merge", "base"])
            q.add_argument("--test", type=Path, help="a test file of yours; without it the project's whole suite runs")
        q.add_argument("--twin", action="store_true")
    args = p.parse_args()
    if args.what == "list":
        for m in merges():
            marks = ["valid" if valid(m["id"], False) else "open", *(["twin " + ("valid" if valid(m["id"], True) else "open")] if m["twin"] else [])]
            print(m["id"], m["project"], m["date"], ", ".join(marks))
        return
    if shutil.which("git") is None:
        raise SystemExit("git is needed")
    x = Merge(find(args.id))
    try:
        if args.what == "open":
            open_copies(x, args.twin)
        elif args.what == "run":
            run(x, args.twin, args.state, args.test)
        elif args.what == "save":
            save(x, args.twin)
        else:
            sys.exit(0 if validate(x, args.twin) else 1)
    finally:
        x.close()


if __name__ == "__main__":
    main()
