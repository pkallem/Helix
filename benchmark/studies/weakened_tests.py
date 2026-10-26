"""Hypothesis T1, step 1: would running the earlier version of a rewritten test have shown a wrong landing?

Reads recorded live runs only; it makes no model call. Definitions, fixed before the counts were looked at:

- A test is a function ``test_*`` in a test file, named by file and qualified name. It counts as edited when its syntax
  tree differs, so layout and comments do not count. Changes to helpers and fixtures around it are counted apart.
- Versions: the base commit, every stored proposal of either side, and the final main branch.
- Group 1, other: a version that one side had landed, and that the side landing second edited or removed.
- Group 2, own: a version that a side had proposed, and that this same side edited or removed before it landed.
- Group 3, existing: a test of the base commit that either side edited or removed.
- Firing: the earlier version, run from its own file on the final tree, does not pass. T1 is groups 1 and 2.
- Unit: one pair whose two changes both landed. It is wrong if the hidden tests failed on its final main.

    PYTHONPATH=src .venv/bin/python benchmark/studies/weakened_tests.py
"""

from __future__ import annotations

import ast
import json
import sys
import tempfile
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from helix.bench.cases import git, load_cases, materialize
from helix.bench.live import _is_test_file, judge
from helix.bench.runner import commit_box, pytest_in

LIVE = Path(__file__).parents[1] / "live"
OUT = Path(__file__).parents[1] / "results" / "weakened-tests.jsonl"
SUGGESTED_BY = "bots-batched-events"


def rebuild(repo: Path, base: str, patch: str) -> str:
    """The commit that a stored patch describes."""
    git(repo, "reset", "-q", "--hard", base)
    git(repo, "clean", "-qfdx")
    if patch:
        git(repo, "apply", "--index", "--whitespace=nowarn", input=patch.encode(errors="surrogateescape"))
    tree = git(repo, "write-tree").stdout.decode().strip()
    return git(repo, "-c", "user.name=x", "-c", "user.email=x@x", "commit-tree", tree, "-p", base, "-m", "x").stdout.decode().strip()


def tests_of(repo: Path, sha: str) -> tuple[dict[tuple[str, str], str], dict[str, str]]:
    """Every test function of a commit, normalised, and the rest of each test file."""
    tests, rest = {}, {}
    for f in git(repo, "ls-tree", "-r", "--name-only", "-z", sha).stdout.decode().split("\0"):
        if not f or not f.endswith(".py") or not _is_test_file(f):
            continue
        try:
            tree = ast.parse(git(repo, "show", f"{sha}:{f}").stdout)
        except SyntaxError:
            rest[f] = "unreadable"
            continue

        def walk(body: list, prefix: str) -> list:
            left = []
            for n in body:
                if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef) and n.name.startswith("test"):
                    tests[f, prefix + n.name] = ast.unparse(n)
                elif isinstance(n, ast.ClassDef):
                    left += walk(n.body, f"{prefix}{n.name}::")
                else:
                    left.append(ast.unparse(n))
            return left

        rest[f] = "\n".join(walk(tree.body, ""))
    return tests, rest


def run_version(repo: Path, source: str, file: str, names: list[str], on: str) -> dict[str, str]:
    """Outcome of tests of ``file`` as it was in ``source``, on the tree ``on``: passed, failed, skipped or not run."""
    with commit_box(repo, on) as box:
        p = box / "tree" / file
        p.parent.mkdir(parents=True, exist_ok=True)
        p.unlink(missing_ok=True)
        p.write_bytes(git(repo, "show", f"{source}:{file}").stdout)
        r = pytest_in(box, [f"{file}::{n}" for n in names])
    out = {}
    for n in names:
        cls = ".".join([file.removesuffix(".py").replace("/", "."), *n.split("::")[:-1]])
        got = {v for t, v in r.outcomes.items() if t.split("::")[0] == cls and t.split("::")[1].split("[")[0] == n.split("::")[-1]}
        out[n] = "failed" if "failed" in got else "passed" if "passed" in got else "skipped" if got else "not run"
    return out


def study(case, rows: list[dict]) -> list[dict]:
    out = []
    with tempfile.TemporaryDirectory(prefix="t1-") as t:
        repo = Path(t) / "repo"
        base = materialize(case, repo)
        git(repo, "checkout", "-q", "--detach")
        for r in rows:
            kept = json.loads((LIVE / "patches" / r["patches"]).read_text())
            assert kept["base"] == base and kept["seed"] == r["seed"] and kept["condition"] == r["condition"], r["patches"]
            sha = {k: rebuild(repo, base, p) for k, p in kept["patches"].items()}
            first, second = sorted("ab", key=lambda s: r["agents"][s]["seconds"])
            row = {k: r[k] for k in ("case", "label", "split", "condition", "seed", "landed", "complete")} | {"first": first, "second": second, "edits": []}
            graded = judge(case, repo, sha["final"], case.graders, suite=False)
            row["wrong"] = not all(g["ok"] for g in graded.values())
            row["rebuilt_as_recorded"] = all(graded[s]["ok"] == r["graded"][s]["ok"] for s in case.graders)
            row["proposals"] = {s: 1 + r["agents"][s]["rounds"] for s in "ab"}
            # every rejected proposal is stored as 'mine'; the one that landed is part of the final tree
            row["stored"] = {s: 1 + sum(i["side"] == s and i["how"] != "deferred" for i in r["invalidations"]) for s in "ab"}
            versions = {k: tests_of(repo, c) for k, c in ({"base": base} | sha).items()}
            final, final_rest = versions["final"]
            # What the first side landed: the trunk that met the second side, or its proposal if it was never sent back.
            trunk = [k for k in sha if k.startswith(f"{second}_") and k.endswith("_other")]
            landed_first = trunk[-1] if trunk else f"solo_{first}"
            seen = {}
            for side in (first, second):
                own = [k for k in sha if k == f"solo_{side}" or (k.startswith(f"{side}_") and k.endswith("_mine"))]
                for k in own + ([landed_first] if side == first else []):
                    for test, text in versions[k][0].items():
                        if text in (versions["base"][0].get(test), final.get(test)):
                            continue
                        if side == second and any(text == versions[v][0].get(test) for v in (landed_first, f"solo_{first}")):
                            continue  # the other side's version, merged in
                        group = "other" if side == first and versions[landed_first][0].get(test) == text else "own"
                        seen.setdefault((test, text), (group, side, k))
            for test, text in versions["base"][0].items():
                if final.get(test) != text:
                    seen[test, text] = ("existing", None, "base")
            for ((file, name), _), (group, author, k) in seen.items():
                source = base if k == "base" else sha[k]
                res = run_version(repo, source, file, [name], sha["final"])[name]
                e = {"group": group, "author": author, "file": file, "test": name, "version": k, "how": "edited" if (file, name) in final else "removed", "on_final": res}
                if res != "passed":
                    e["at_its_proposal"] = run_version(repo, source, file, [name], source)[name]
                row["edits"].append(e)
            row["surroundings"] = sorted({f for k in versions if k != "final" for f, x in versions[k][1].items() if f in final_rest and final_rest[f] != x})
            out.append(row)
    return out


def main() -> None:
    counts = {}
    for f in sorted(LIVE.glob("*.jsonl")):
        rows = [json.loads(line) for line in f.read_text().splitlines()]
        counts[f.name] = {"runs": len(rows), "with patches": sum(bool(r.get("patches")) for r in rows), "valid with patches": sum(bool(r.get("patches")) and not r["invalid"] for r in rows)}
    print(json.dumps(counts, indent=1))
    by_case = defaultdict(list)
    for f in sorted(LIVE.glob("*.jsonl")):
        for line in f.read_text().splitlines():
            r = json.loads(line)
            if r.get("patches") and not r["invalid"]:
                by_case[r["case"]].append(r)
    cases = [c for split in ("dev", "dev2") for c in load_cases(split) if c.id in by_case]
    assert {c.id for c in cases} == set(by_case)
    with ProcessPoolExecutor(4) as pool:
        rows = [x for part in pool.map(study, cases, [by_case[c.id] for c in cases]) for x in part]
    OUT.write_text("".join(json.dumps(r) + "\n" for r in rows))

    def fires(r: dict, groups: tuple[str, ...]) -> bool:
        return any(e["group"] in groups and e["on_final"] in ("failed", "not run") for e in r["edits"])

    print("rebuilt trees graded as recorded:", sum(r["rebuilt_as_recorded"] for r in rows), "of", len(rows))
    print("proposals", sum(sum(r["proposals"].values()) for r in rows), "stored or landed", sum(sum(r["stored"].values()) for r in rows))
    for title, part in (("without " + SUGGESTED_BY, [r for r in rows if r["case"] != SUGGESTED_BY]), (SUGGESTED_BY, [r for r in rows if r["case"] == SUGGESTED_BY])):
        both = [r for r in part if r["landed"]]
        print(f"\n{title}: {len(part)} pairs, {len(both)} with both landed")
        for wrong in (True, False):
            some = [r for r in both if r["wrong"] == wrong]
            print(f"  {'wrong' if wrong else 'right'}: {len(some)}", dict(Counter(r["case"] for r in some)) if wrong else "")
            for g in (("other",), ("own",), ("other", "own"), ("existing",)):
                touched = [r for r in some if any(e["group"] in g for e in r["edits"])]
                fired = [r for r in some if fires(r, g)]
                print(f"    {'+'.join(g):10} edited in {len(touched)}, fires in {len(fired)}", dict(Counter(f"{r['case']}/{r['condition']}" for r in fired)))


if __name__ == "__main__":
    sys.exit(main())
