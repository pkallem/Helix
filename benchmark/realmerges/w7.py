"""Study W7, collection: conflicts between merged changes, found by tests that the authors wrote later with the repair.

    python -m realmerges.w7 collect PROJECT ...     resumable; free; everything runs in the sandbox
    python -m realmerges.w7 summary

The protocol is in research/realmerges.md, 5.1. Nothing here looks at sizes, messages or prompts.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import re
import tempfile
import time
from collections import Counter
from pathlib import Path

from helix.core.gitio import Git
from helix.verify.sandbox import Limits, Sandbox, read_untrusted, tool_grants
from helix.verify.trees import Trees

from . import projects
from .common import CACHE, DATA, kept_options, load
from .study import Suite

OUT, STORE = DATA / "w7", CACHE / "w7"
SINCE, OLDEST = "2022-01-01", "2020-01-01"
MOST_TESTS, DESCENTS, RUNS = 8, 3, 3
LIMITS = Limits(timeout=240, cpu_seconds=240, memory_mb=2048, processes=64)
CONFLICT, SIDE, PLAIN = "candidate", "came in with the second parent", "one commit"

# A pytest plugin, run inside the sandbox. It keeps the wanted tests and writes what happened to each.
PROBE = r'''
import builtins, json, os, re
TMP, ROOT = os.environ["TMPDIR"], os.path.realpath(os.getcwd())
WANTED = json.load(open(os.path.join(TMP, "wanted.json")))
MORE = json.load(open(os.path.join(TMP, "more.json")))
OUT = {}

def keep(name):
    """At once, so that a crash of the interpreter loses one test and not the whole run."""
    with open(os.path.join(TMP, "probe.jsonl"), "a") as f:
        f.write(json.dumps([name, OUT[name]]) + "\n")

SIGNATURE = re.compile(r"unexpected keyword argument|takes no keyword arguments")

def test_file(p):
    parts = p.split(os.sep)
    return bool({"test", "tests"} & set(parts[:-1]) or parts[0] == "testing" and len(parts) > 1
                or parts[-1].startswith("test_") or parts[-1].endswith("_test.py") or parts[-1] == "conftest.py" or p in MORE)

def absent(e):
    """A name that does not exist. An attribute of None or of a plain value is a wrong result, not a missing name."""
    if isinstance(e, (ImportError, NameError)):
        return True
    if isinstance(e, AttributeError):
        obj = getattr(e, "obj", None)
        return obj is not None and (isinstance(obj, (type, type(os))) or type(obj).__module__ != "builtins")
    return isinstance(e, TypeError) and bool(SIGNATURE.search(str(e)))

def only_absent(e):
    """For the imports of a test file, see lenient(): the name or module itself is missing. An error inside the module is none of that."""
    tb = e.__traceback__.tb_next
    while tb:
        if "importlib" not in tb.tb_frame.f_code.co_filename:
            return False
        tb = tb.tb_next
    return True

builtins._rg_only_absent = only_absent

def failure(e):
    if type(e).__name__ == "CollectError" and e.__cause__ is not None:
        e = e.__cause__
    frames, tb = [], e.__traceback__
    while tb:
        f = os.path.realpath(tb.tb_frame.f_code.co_filename)
        frames.append((os.path.relpath(f, ROOT) if f.startswith(ROOT + os.sep) else "", tb.tb_lineno))
        tb = tb.tb_next
    tests = [f for f in frames if f[0] and test_file(f[0])]
    inner = frames[-1] if frames else ("", 0)
    if isinstance(e, ImportError):  # the machinery of imports adds frames of its own
        inner = next((f for f in reversed(frames) if f[0]), inner)
    here = bool(inner[0]) and test_file(inner[0])
    return {"state": "inapplicable" if here and absent(e) else "fails", "type": type(e).__name__, "message": str(e)[:300], "line": tests[-1][1] if tests else 0,
            "file": tests[-1][0] if tests else "", "where": inner[0] or "outside",
            **({"no file": os.path.relpath(os.path.realpath(e.filename), ROOT)} if isinstance(e, FileNotFoundError) and isinstance(e.filename, str) else {})}

def pytest_collection_modifyitems(config, items):
    if WANTED == "suffixes":
        OUT["(suffixes)"] = {"state": "unclear", "list": sorted({os.path.splitext(str(i.nodeid).split("::")[0])[1] for i in items} - {".py"})}
        keep("(suffixes)")
    elif WANTED is not None:
        items[:] = [i for i in items if i.nodeid in set(WANTED)]

def pytest_exception_interact(node, call, report):
    if report.when == "collect":
        OUT["collect " + str(node.nodeid)] = failure(call.excinfo.value)
        keep("collect " + str(node.nodeid))

def pytest_runtest_makereport(item, call):
    if call.excinfo is not None:
        import pytest
        if isinstance(call.excinfo.value, pytest.skip.Exception) or item.get_closest_marker("xfail") or type(call.excinfo.value).__name__ == "XFailed":
            OUT.setdefault(item.nodeid, {"state": "unclear", "type": "skipped or expected to fail"})
        elif OUT.get(item.nodeid, {}).get("state") in (None, "passes"):
            OUT[item.nodeid] = failure(call.excinfo.value)
    elif call.when == "call" and item.nodeid not in OUT:
        OUT[item.nodeid] = {"state": "passes"}
    if call.when == "teardown" and item.nodeid in OUT:
        keep(item.nodeid)

def pytest_sessionfinish(session):
    with open(os.path.join(TMP, "probe.jsonl"), "a") as f:
        f.write('["(finished)", {}]\n')
'''


def is_test(path: str) -> bool:
    *dirs, name = path.split("/")
    return bool({"test", "tests"} & set(dirs) or dirs[:1] == ["testing"] or name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py")


def lenient(source: bytes) -> bytes:
    """Each name that a test file imports at its top gets a statement of its own, and may be missing. A test that uses it then gets a
    NameError and is inapplicable; the other tests of the file can run on programs that are older than the name."""
    try:
        text = source.decode()
        body = ast.parse(text).body
    except (UnicodeDecodeError, SyntaxError, ValueError):
        return source
    lines = text.split("\n")
    for n in reversed(body):
        if not isinstance(n, (ast.Import, ast.ImportFrom)) or isinstance(n, ast.ImportFrom) and (n.module == "__future__" or n.names[0].name == "*"):
            continue
        old = lines[n.lineno - 1 : n.end_lineno]
        if n.col_offset or ";" in "".join(old) or len(old[-1].encode()) != n.end_col_offset and not old[-1].encode()[n.end_col_offset :].strip().startswith(b"#"):
            continue
        new = []
        for a in n.names:
            one = ast.unparse(ast.Import([a]) if isinstance(n, ast.Import) else ast.ImportFrom(n.module, [a], n.level))
            new += ["try:", f"    {one}", "except ImportError as _rg:", "    if not _rg_only_absent(_rg): raise"]
        lines[n.lineno - 1 : n.end_lineno] = new
    return "\n".join(lines).encode()


def kind(o: dict) -> tuple:
    return o.get("type"), o.get("file"), o.get("line")


class Lab:
    """Runs tests of one commit on the program of another one."""

    extra: frozenset[str] = frozenset()  # W8: more paths that count as test files

    def __init__(self, name: str):
        row = next((p for p in reversed([*load("projects"), *load("w7/projects")]) if p["project"] == name and "head" in p))
        self.name, self.row = name, row
        self.repo = projects.clone(name, row["url"], row["head"])
        self.git, self.env = Git(self.repo), projects.build_env(name, row["version"], Git(self.repo))
        self.trees = Trees(self.repo)
        self.suite = Suite(name, self.trees, self.env)  # for its handling of generated files
        self.sandbox, self.clear = Sandbox.select(LIMITS, require_isolation=True), row.get("filterwarnings_cleared", False)
        STORE.mkdir(parents=True, exist_ok=True)
        self.path = STORE / f"runs-{name}.jsonl"
        self.seen = {}
        for line in self.path.read_text().splitlines() if self.path.exists() else ():
            try:
                old = json.loads(line)
            except ValueError:  # two processes, or a stop in the middle of a write
                continue
            if old["out"].get("(run)", {}).get("type") != "no report" or len(old["out"]) > 1:
                self.seen[old["key"]] = old["out"]
        self.executed, self.seconds, self._mixed = 0, 0.0, {}
        self._last: tuple[str, dict] = ("", {})
        self._rewritten: dict[str, str] = {}
        self.suffixes = self._collectable()

    def close(self) -> None:
        self.trees.close()

    def mixed(self, c: str, f: str) -> str:
        """The tree of ``c`` with the test files of ``f`` in place of its own."""
        if (c, f) not in self._mixed:
            with tempfile.TemporaryDirectory(dir=self.trees.top) as d:
                index = Path(d) / "index"
                self.trees.git("read-tree", c, index=index)
                gone = [p for p in self._all(c) if is_test(p) or p in self.extra]
                self.trees.git("update-index", "--force-remove", "-z", "--stdin", index=index, input=b"".join(os.fsencode(p) + b"\0" for p in gone))
                new = b"".join(f"{mode} {sha}\t".encode() + os.fsencode(p) + b"\0" for p, (mode, sha) in self._tests(f).items())
                self.trees.git("update-index", "-z", "--index-info", index=index, input=new)
                self._mixed[c, f] = self.trees.git("write-tree", index=index).decode().strip()
        return self._mixed[c, f]

    def _tests(self, f: str) -> dict[str, tuple[str, str]]:
        """The test files of ``f`` with lenient imports."""
        if self._last[0] != f:
            found = {p: x for p, x in self._all(f).items() if is_test(p) or p in self.extra}
            code = [p for p, (mode, _) in found.items() if p.endswith(".py") and mode != "120000"]
            blobs = self.trees.blobs([found[p][1] for p in code])
            for p in code:
                old = blobs[found[p][1]]
                sha = hashlib.sha256(old).hexdigest()
                if sha not in self._rewritten:
                    new = lenient(old)
                    self._rewritten[sha] = found[p][1] if new == old else self.trees.git("hash-object", "-w", "--stdin", input=new).decode().strip()
                found[p] = found[p][0], self._rewritten[sha]
            self._last = f, found
        return self._last[1]

    def _all(self, c: str) -> dict[str, tuple[str, str]]:
        """Also links and executables, unlike Trees.files."""
        out = {}
        for rec in self.trees.git("ls-tree", "-r", "-z", c).split(b"\0"):
            if rec:
                meta, path = rec.split(b"\t", 1)
                mode, what, sha = meta.decode().split()
                if what == "blob":
                    out[os.fsdecode(path)] = mode, sha
        return out

    def run(self, tree: str, files: list[str], wanted: list[str] | str | None = None, attempt: int = 0, more: tuple[str, ...] = ()) -> dict[str, dict]:
        key = hashlib.sha256(json.dumps([tree, files, wanted, attempt, more]).encode()).hexdigest()[:24]
        if key in self.seen:
            return self.seen[key]
        start = time.monotonic()
        with self.trees.box(tree) as box:
            work, tmp = box / "tree", box / "tmp"
            (tmp / "plugin").mkdir()
            (tmp / "plugin" / "rg_probe.py").write_text(PROBE)
            (tmp / "wanted.json").write_text(json.dumps(wanted))
            (tmp / "more.json").write_text(json.dumps(sorted(self.extra)))
            blobs = self.trees.files(tree)
            configs = {f: s for f, s in blobs.items() if "/" not in f and f.endswith((".toml", ".ini", ".cfg"))}
            texts = self.trees.blobs(list(configs.values()))
            options = kept_options({f: texts[s].decode(errors="replace") for f, s in configs.items()})
            self.suite._generated(work)
            roots = [str(work / d) for d in ("src", "lib") if (work / d).is_dir()] + [str(work), str(tmp / "plugin")]
            python = self.env["python"]
            argv = [python, "-m", "pytest", "-p", "rg_probe", "-p", "no:cacheprovider", "-p", "no:randomly", "-p", "no:xdist", f"--rootdir={work}", "-o", "addopts=",
                    *(["-o", "filterwarnings="] if self.clear else []), "--tb=no", "-q", "--continue-on-collection-errors", *options, *more, *files]  # fmt: skip
            r = self.sandbox.run(argv, box, reads=tool_grants(python), env={"PYTHONPATH": os.pathsep.join(roots), "CI": "1"})
            out = {}
            for line in (read_untrusted(tmp / "probe.jsonl", 1 << 26) or b"").splitlines():
                try:
                    name, what = json.loads(line)
                    out[name] = what
                except (ValueError, TypeError, RecursionError):
                    continue
        if out.pop("(finished)", None) is None:  # what ran before the end is kept; the rest is unclear
            out["(run)"] = {"state": "unclear", "type": "timeout" if r.timed_out else "no report", "message": r.output[-300:]}
        self.executed, self.seconds = self.executed + 1, self.seconds + time.monotonic() - start
        self.seen[key] = out
        with self.path.open("a") as f:
            f.write(json.dumps({"key": key, "out": out}) + "\n")
        return out

    def _collectable(self) -> set[str]:
        """Suffixes of files other than .py from which the head's suite collects tests."""
        out = self.run(self.trees.tree(self.row["head"]), [], "suffixes", 0, ("--collect-only",))
        return set(out.get("(suffixes)", {}).get("list", []))

    def state(self, c: str, f: str, files: list[str], test: str, tests: list[str], attempt: int = 0) -> dict:
        """What ``test`` of commit f does on commit c. ``tests`` are run together, which saves time."""
        out = self.run(self.mixed(c, f), files, tests, attempt)
        if test in out:
            return out[test]
        broken = out.get("collect " + test.split("::")[0])
        return broken or out.get("(run)") or {"state": "unclear", "type": "not collected"}


def function(test: str) -> str:
    return test.split("[")[0]


def follow(lab: Lab, f: str, files: list[str], test: str, tests: list[str], start: str) -> dict:
    """From ``start``, where the test fails, back to a commit that fails while its first parent does not."""
    chain = lab.git.run("rev-list", "--first-parent", f"--since={OLDEST}", start).split()
    fails = lambda k: lab.state(chain[k], f, files, test, tests)["state"] == "fails"  # noqa: E731
    lo, step = 0, 1  # chain[lo] fails
    while True:
        hi = min(lo + step, len(chain) - 1)
        if hi == lo:
            return {"end": "fails as far back as we look"}
        if not fails(hi):
            break
        lo, step = hi, step * 2
    while hi - lo > 1:
        mid = (lo + hi) // 2
        lo, hi = (mid, hi) if fails(mid) else (lo, mid)
    x, parents = chain[lo], lab.git.run("rev-list", "--parents", "-n1", chain[lo]).split()[1:]
    before = lab.state(chain[hi], f, files, test, tests)["state"]
    row = {"x": x, "first parent": before, "distance": lo}
    if len(parents) != 2:
        return {**row, "end": PLAIN if len(parents) == 1 else "more than two parents"}
    other = lab.state(parents[1], f, files, test, tests)["state"]
    return {**row, "second parent": other, "b": parents[1], "a": parents[0], "end": SIDE if other == "fails" else CONFLICT}


def confirm(lab: Lab, f: str, files: list[str], test: str, row: dict) -> dict:
    """All conditions of the protocol, with three runs of the test alone for each state."""
    a, b, m = row["a"], row["b"], row["x"]
    bases = lab.git.run("merge-base", "--all", a, b).split()
    merged, clash = lab.trees.merge(a, b)
    states = {"F": f, "F^": f + "^", "M": m, "A": a, "B": b}
    if len(bases) == 1:
        states["base"] = bases[0]
    if not clash:
        states["automatic"] = lab.trees.commit(merged, a, b)
    got = {}
    for name, c in states.items():
        runs = [lab.state(lab.trees.resolve(c) if name != "automatic" else c, f, files, test, [test], k + 1) for k in range(RUNS)]
        same = len({(r["state"], kind(r)) for r in runs}) == 1
        got[name] = {**runs[0], "state": runs[0]["state"] if same else "differs"}
    s = {k: v["state"] for k, v in got.items()}
    problems = []
    if len(bases) != 1:
        problems.append("no single merge base")
    if clash:
        problems.append("textual conflict: " + ", ".join(clash[:3]))
    if s["F"] != "passes" or s["F^"] != "fails" or s["M"] != "fails":
        problems.append("not reproduced")
    if s.get("automatic", "fails") != "fails":
        problems.append("the automatic merge does not fail")
    if len({kind(got[k]) for k in ("F^", "M", "automatic") if k in got}) != 1:
        problems.append("another kind of failure")
    if "passes" not in (s["A"], s["B"]):
        problems.append("passes on neither parent")
    if not {s["A"], s["B"]} <= {"passes", "inapplicable"}:
        problems.append("a parent fails or is unclear")
    if s.get("base") == "fails":
        problems.append("fails on the base: one side had repaired it")
    return {"confirmed": not problems, "problems": problems, "states": got, "bases": bases}


def repairs(lab: Lab) -> list[tuple[str, list[str]]]:
    """(F, changed test files that pytest collects), oldest first."""
    out = []
    log = lab.git.run("log", "--no-merges", "--reverse", f"--since={SINCE}", "--no-renames", "--diff-filter=ACMRTD", "--name-status", "--format=%x01%H %P", lab.row["head"])
    for rec in log.split("\x01")[1:]:
        head, *rows = rec.strip().splitlines()
        if len(head.split()) != 2:
            continue
        changed = [r.split("\t") for r in rows if "\t" in r]
        tests = [p for s, p in changed if s != "D" and is_test(p) and (p.endswith(".py") or Path(p).suffix in lab.suffixes) and not p.endswith("conftest.py") and "/__init__" not in p]
        tests = [p for p in tests if not p.endswith(".py") or re.match(r"test_.*|.*_test\.py|tests?\.py", p.split("/")[-1])]
        if tests and any(not is_test(p) for _, p in changed):
            out.append((head.split()[0], sorted(tests)))
    return out


def examine(lab: Lab, f: str, files: list[str]) -> dict:
    parent = lab.trees.resolve(f + "^")
    at_f = lab.run(lab.mixed(f, f), files)
    good = [t for t, o in at_f.items() if o["state"] == "passes"]
    row: dict = {"f": f, "files": len(files), "pass at F": len(good)}
    if not good:
        return {**row, "why": at_f.get("(run)", {}).get("type", "no test passes at F")}
    before = lab.run(lab.mixed(parent, f), files)
    states = {t: before.get(t) or before.get("collect " + t.split("::")[0]) or before.get("(run)") or {"state": "unclear"} for t in good}
    row["at F^"] = dict(Counter(o["state"] for o in states.values()))
    first: dict[str, str] = {}
    for t in good:
        if states[t]["state"] == "fails":
            first.setdefault(function(t), t)
    tests, row["found"] = list(first.values())[:MOST_TESTS], []
    row["functions that fail"] = len(first)
    for t in tests:
        start, way = parent, []
        for _ in range(1 + DESCENTS):
            got = follow(lab, f, files, t, tests, start)
            way.append(got)
            if got["end"] != SIDE:
                break
            start = got["b"]
        entry = {"test": t, "failure": states[t], "way": way, "descents": len(way) - 1, "end": way[-1]["end"]}
        if way[-1]["end"] == CONFLICT:
            entry |= confirm(lab, f, files, t, way[-1])
        row["found"].append(entry)
    return row


def collect(name: str, minutes: float) -> None:
    lab, start = Lab(name), time.time()
    try:
        done = {r["f"] for r in load(f"w7/{name}")}
        todo = repairs(lab)
        print(f"{name}: {len(todo)} commits, {len(done)} done, other suffixes {sorted(lab.suffixes)}", flush=True)
        for f, files in todo:
            if f in done:
                continue
            if time.time() - start > 60 * minutes:
                print(f"{name}: out of time", flush=True)
                break
            before, t0 = lab.executed, time.monotonic()
            try:
                row = examine(lab, f, files)
            except Exception as e:  # recorded and counted; one strange commit must not end the study
                row = {"f": f, "why": f"error: {type(e).__name__}: {str(e)[:200]}"}
            (OUT / f"{name}.jsonl").open("a").write(json.dumps({**row, "runs": lab.executed - before, "seconds": round(time.monotonic() - t0, 1)}) + "\n")
            for x in row.get("found", []):
                if x["end"] == CONFLICT:
                    print(f"{name} {f[:10]} {x['test'][:80]} M {x['way'][-1]['x'][:10]} descents {x['descents']} {'CONFIRMED' if x['confirmed'] else x['problems']}", flush=True)
        print(f"{name}: finished, {lab.executed} runs, {time.time() - start:.0f} s", flush=True)
    finally:
        lab.close()


# ------------------------------------------------------------------------ the same cases, looked for from the merge


def grid(lab: Lab) -> list[tuple[str, str]]:
    """(date, commit): the state of the trunk at each half-year, and the head. Tests of these states are tried on merges."""
    out = []
    for year in range(2022, 2027):
        for day in (f"{year}-01-01", f"{year}-07-01"):
            c = lab.git.run("rev-list", "-n1", "--first-parent", f"--before={day}T00:00:00Z", lab.row["head"]).strip()
            if c:
                out.append((day, c))
    return [*out, ("head", lab.row["head"])]


def later_states(lab: Lab, m: dict) -> list[str]:
    """The first half-year state that is at least 60 days after the merge and contains it, and the head."""
    from datetime import date, timedelta

    least = (date.fromisoformat(m["date"]) + timedelta(days=60)).isoformat()
    inside = [c for day, c in grid(lab)[:-1] if day >= least and lab.git.run("merge-base", m["sha"], c, check=False).strip() == m["sha"]]
    return list(dict.fromkeys([*inside[:1], lab.row["head"]]))


def repair(lab: Lab, m: str, late: str, test: str) -> dict:
    """The first-parent commit between the merge and the later state at which the test starts to pass."""
    chain = [m, *lab.git.run("rev-list", "--first-parent", "--reverse", f"{m}..{late}").split()]
    lo, hi = 0, len(chain) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if lab.state(chain[mid], late, [test.split("::")[0]], test, [test])["state"] == "passes":
            hi = mid
        else:
            lo = mid
    f = chain[hi]
    date, subject = lab.git.run("log", "-1", "--format=%cs%x00%s", f).strip().split("\0")
    tests = [x for x in lab.git.run("diff-tree", "-r", "--name-only", "--no-commit-id", "--no-ext-diff", f + "^", f).splitlines() if is_test(x)]
    return {"f": f, "date": date, "subject": subject, "before": lab.state(chain[lo], late, [test.split("::")[0]], test, [test])["state"], "changes the test file": test.split("::")[0] in tests}


def scan_merge(lab: Lab, m: dict) -> dict:
    row: dict = {"m": m["sha"], "date": m["date"], "late": [], "found": []}
    both = lab.trees.commit(m["merged_tree"], m["a"], m["b"])
    for late in later_states(lab, m):
        at_late = lab.run(lab.mixed(late, late), [])
        good = {t for t, o in at_late.items() if o["state"] == "passes"}
        at_m = lab.run(lab.mixed(both, late), [])
        bad = sorted(t for t in good if at_m.get(t, {}).get("state") == "fails")
        info = {"late": late, "pass there": len(good), "fail on the merge": len(bad), "no result": at_m.get("(run)", {}).get("type", "")}
        row["late"].append(info)
        if not bad:
            continue
        files = sorted({t.split("::")[0] for t in bad})
        sides = [{t: lab.state(m[s], late, files, t, bad)["state"] for t in bad} for s in "ab"]
        hits = [t for t in bad if "passes" in (sides[0][t], sides[1][t]) and {sides[0][t], sides[1][t]} <= {"passes", "inapplicable"}]
        info["conflicting tests"] = len(hits)
        there, have = lab.trees.files(both), [lab.trees.files(m[s]) for s in "ab"]

        def lacks(t: str, k: int) -> bool:
            path = lab.state(m["ab"[k]], late, files, t, bad).get("no file")
            return bool(path) and path in there and path not in have[k]

        # By the strict rule such a side fails. These are only listed.
        info["apart, one side lacks a file"] = [t for t in bad if any(sides[k][t] == "passes" and lacks(t, 1 - k) for k in (0, 1))][:20]
        first: dict[str, str] = {}
        for t in hits:
            first.setdefault(function(t), t)
        for t in list(first.values())[:MOST_TESTS]:
            if any(x["test"] == t and x["confirmed"] for x in row["found"]):
                continue
            fix = repair(lab, m["sha"], late, t)
            entry = {"test": t, "late": late, "repair": fix, **confirm_late(lab, m, both, late, fix["f"], t)}
            row["found"].append(entry)
    return row


def confirm_late(lab: Lab, m: dict, both: str, late: str, f: str, test: str) -> dict:
    """The conditions of ``confirm``, with the test in the version of the later state."""
    states = {"F": f, "F^": lab.trees.resolve(f + "^"), "M": m["sha"], "automatic": both, "A": m["a"], "B": m["b"], "base": m["base"]}
    got = {}
    for name, c in states.items():
        runs = [lab.state(c, late, [test.split("::")[0]], test, [test], k + 1) for k in range(RUNS)]
        same = len({(r["state"], kind(r)) for r in runs}) == 1
        got[name] = {**runs[0], "state": runs[0]["state"] if same else "differs"}
    s, problems = {k: v["state"] for k, v in got.items()}, []
    if s["F"] != "passes" or s["F^"] != "fails" or s["M"] != "fails" or s["automatic"] != "fails":
        problems.append("not reproduced")
    if len({kind(got[k]) for k in ("F^", "M", "automatic")}) != 1:
        problems.append("another kind of failure")
    if "passes" not in (s["A"], s["B"]) or not {s["A"], s["B"]} <= {"passes", "inapplicable"}:
        problems.append("a parent fails or is unclear, alone")
    if s["base"] == "fails":
        problems.append("fails on the base: one side had repaired it")
    return {"confirmed": not problems, "problems": problems, "states": got}


def scan(name: str, minutes: float, merges: list[dict]) -> None:
    lab, start = Lab(name), time.time()
    try:
        done = {r["m"] for r in load(f"w7/merges/{name}")}
        (OUT / "merges").mkdir(exist_ok=True)
        for m in merges:
            if m["sha"] in done:
                continue
            if time.time() - start > 60 * minutes:
                break
            before, t0 = lab.executed, time.monotonic()
            try:
                row = scan_merge(lab, m)
            except Exception as e:  # recorded and counted
                row = {"m": m["sha"], "why": f"error: {type(e).__name__}: {str(e)[:200]}"}
            with (OUT / "merges" / f"{name}.jsonl").open("a") as f:
                f.write(json.dumps({**row, "runs": lab.executed - before, "seconds": round(time.monotonic() - t0, 1)}) + "\n")
            for x in row.get("found", []):
                print(f"{name} M {m['sha'][:10]} {x['test'][:90]} F {x['repair']['f'][:10]} {'CONFIRMED' if x['confirmed'] else x['problems']}", flush=True)
        print(f"{name}: scan finished, {lab.executed} runs, {time.time() - start:.0f} s", flush=True)
    finally:
        lab.close()


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("what", choices=["collect", "scan", "summary"])
    p.add_argument("names", nargs="*")
    p.add_argument("--minutes", type=float, default=600)
    args = p.parse_args()
    if args.what == "collect":
        for name in args.names:
            collect(name, args.minutes)
        return
    if args.what == "scan":  # the merges replayed in R4: both sides changed Python source, and Git merges them cleanly
        for name in args.names:
            scan(name, args.minutes, next(p for p in load("projects") if p["project"] == name and "selected" in p)["selected"])
        return
    total: Counter = Counter()
    for path in sorted(OUT.glob("*.jsonl")):
        if path.stem == "projects":
            continue
        rows, c = load(f"w7/{path.stem}"), Counter()
        for r in rows:
            c["commits"] += 1
            c["seconds"] += r["seconds"]
            c["runs"] += r["runs"]
            c["commits without a passing test"] += "why" in r
            c["tests at F"] += r.get("pass at F", 0)
            c["commits with a failing test at F^"] += bool(r.get("found"))
            for x in r.get("found", []):
                c["tests followed"] += 1
                c["end: " + x["end"] + (" (apart: after a descent)" if x["descents"] else "")] += 1
                if x["end"] == CONFLICT:
                    c[("confirmed" if x["confirmed"] else "refused") + (" (apart: after a descent)" if x["descents"] else "")] += 1
        print(path.stem, dict(c))
        total += c
    print("ALL", json.dumps(total, indent=1))


if __name__ == "__main__":
    main()
