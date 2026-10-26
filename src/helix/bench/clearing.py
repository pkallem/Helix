"""How often does a green merge run clear a TRUE suspicion, and which rule for clearing does better? No model calls.

An artificial construction, on purpose: the tests that reveal a conflict are removed from the merged reference
patches, so the run is green although the conflict is real. This measures the clearing rules. It does not say
how often teams have such gaps in their tests.

Every case is run once with traces: which passing test executed which changed line, and which ran a reader into a
changed symbol. A weakened suite is a subset of the tests, so its verdicts follow from these traces without
another run. That assumes that tests do not influence each other.

Rules, for a green suite and a suspected pair (fixed in benchmark/README.md before the full numbers were seen):
  always              a green run clears it
  changed_lines       every changed line that can be executed, on both sides, ran in some test (patch coverage)
  pair                a passing test ran the reader into the changed symbol (R6)
  lines_under_reader  the changed lines of the changed symbol ran while the reader was on the call stack
  exposure            in some test that passes on the reader's branch and on the merge, the changed symbol, called below the
                      reader, had a different outcome: value returned or yielded, exception, or change to its arguments. If
                      it was called on one of the two versions only, or could not be compared, the pair stays open
  never               nothing is cleared
``lines_under_reader`` and ``exposure`` were designed after seeing development cases. Names and convention are those of
``conflict.coverage.clears``: pairs in test files are left out; a suspicion is cleared only if a pair remains and the rule
holds for every remaining pair; so one whose readers are all tests stays open under every rule but ``always``.
A case counts as cleared when none of its suspicions stays open.

Run: python -m helix.bench.clearing --split dev   (writes results/clearing-<split>.jsonl)
     python -m helix.bench.clearing --analyse dev dev2
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import random
import re
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

from ..conflict.coverage import RULES, clears, interactions
from ..conflict.detector import ConflictDetector
from ..core.models import ConflictStatus, InteractionCoverage, Transaction, TxState
from ..genome.linker import is_test_path
from ..verify.sandbox import read_untrusted, tool_grants
from ..workspace import Workspace
from . import stats
from .cases import ROOT, SPLITS, Case, build_branches, check_seal, git, load_cases, merge
from .provenance import one_version, versions
from .replay import policy
from .runner import commit_box, sandbox
from .validate import fingerprint

OUT = ROOT / "results"
KEEP, DRAWS = (1.0, 0.75, 0.5, 0.25), 20
APART = {"ledger-filed-periods"}  # gave the idea, so it is no evidence for it

# Runs inside the sandbox. Each changed line is seen once per test and then switched off until the next test starts.
_PLUGIN = '''
import json, os, sys
plan = json.load(open(os.environ["TMPDIR"] + "/lines.json"))
want = {os.path.realpath(k): set(v) for k, v in plan["lines"].items()}
# pair -> file and name of the reader, and the lines to see below it
pairs = [(os.path.realpath(f), name, os.path.realpath(g), set(ls)) for f, name, g, ls in plan["pairs"]]
under = {}
root = os.path.realpath(os.getcwd()) + os.sep
now, seen, state, files = [""], {}, {}, {}
mon = sys.monitoring
TOOL = 1
mon.use_tool_id(TOOL, "bench-lines")
def on_line(code, line):
    f = files.get(code.co_filename)
    if f is None:
        f = files[code.co_filename] = os.path.realpath(code.co_filename)
    if line in want.get(f, ()):
        seen.setdefault(now[0], set()).add((f[len(root):], line))
    open_ = [i for i, p in enumerate(pairs) if p[2] == f and line in p[3] and (i, line) not in under.setdefault(now[0], set())]
    if open_:
        frame, stack = sys._getframe(1), set()
        while frame is not None:
            stack.add((os.path.realpath(frame.f_code.co_filename), frame.f_code.co_qualname.replace(".<locals>", "")))
            frame = frame.f_back
        for i in open_:
            if any(x == pairs[i][0] and (q == pairs[i][1] or q.startswith(pairs[i][1] + ".")) for x, q in stack):
                under[now[0]].add((i, line))
                open_ = [j for j in open_ if j != i]
    return None if open_ else mon.DISABLE  # keep looking until the line was seen below every reader
mon.register_callback(TOOL, mon.events.LINE, on_line)
mon.set_events(TOOL, mon.events.LINE)
class Plugin:
    def pytest_runtest_logstart(self, nodeid, location):
        now[0] = nodeid
        mon.restart_events()
    def pytest_runtest_logfinish(self, nodeid, location):
        now[0] = ""
    def pytest_runtest_logreport(self, report):
        if report.when == "call" or report.outcome != "passed":
            if state.get(report.nodeid) != "failed":
                state[report.nodeid] = report.outcome
import pytest
code = pytest.main(["-q", "-p", "no:cacheprovider", "--tb=no", "--basetemp=" + os.environ["TMPDIR"] + "/pytest"], plugins=[Plugin()])
mon.set_events(TOOL, 0)
json.dump({"state": state, "seen": {k: sorted(v) for k, v in seen.items()}, "under": {k: sorted(v) for k, v in under.items()}}, open(os.environ["TMPDIR"] + "/seen.json", "w"))
sys.exit(int(code))
'''


# Records what the changed function did each time it ran below the reader. Only plain data is described, by type and
# content up to a limit. Anything else is "not comparable", and no code of the repository is called to look at it.
_OUTCOMES = '''
import hashlib, json, os, sys
plan = [(os.path.realpath(cf), cn, os.path.realpath(rf), rn) for cf, cn, rf, rn in json.load(open(os.environ["TMPDIR"] + "/pairs.json"))]
ATOMS = (int, float, complex, bool, str, bytes, type(None))
def digest(value):
    """(description, whether some part of it could not be compared)"""
    left, blind = [400], [False]
    def walk(v, depth):
        left[0] -= 1
        t = type(v)
        if left[0] < 0 or depth > 6 or t not in ATOMS + (list, tuple, dict):
            blind[0] = True
            return "?"
        if t in ATOMS:
            r = repr(v)
            return [t.__name__, r if len(r) < 300 else hashlib.sha256(r.encode("utf-8", "replace")).hexdigest()]
        if t is dict:
            return ["dict", len(v), [[walk(k, depth + 1), walk(x, depth + 1)] for k, x in v.items()] if len(v) <= 200 else walk(object, 9)]
        return [t.__name__, len(v), [walk(x, depth + 1) for x in v] if len(v) <= 200 else walk(object, 9)]
    return walk(value, 0), blind[0]
now, state, out, live, known = [""], {}, {}, {}, {}
mon = sys.monitoring
TOOL, E = 1, mon.events
mon.use_tool_id(TOOL, "bench-outcomes")
def where(code):
    if code not in known:
        known[code] = (os.path.realpath(code.co_filename), code.co_qualname.replace(".<locals>", ""))
    return known[code]
def readers(frame, mine):
    found = set()
    while frame is not None:
        f, q = where(frame.f_code)
        found |= {i for i in mine if plan[i][2] == f and (q == plan[i][3] or q.startswith(plan[i][3] + "."))}
        frame = frame.f_back
    return found
def arguments(frame):
    c = frame.f_code
    n = c.co_argcount + c.co_kwonlyargcount + bool(c.co_flags & 4) + bool(c.co_flags & 8)
    return {k: frame.f_locals[k] for k in c.co_varnames[:n] if k in frame.f_locals}
def on_start(code, offset):
    f, q = where(code)
    mine = [i for i, p in enumerate(plan) if p[0] == f and p[1] == q]
    if not mine:
        return mon.DISABLE
    frame = sys._getframe(1)
    below = readers(frame.f_back, mine)
    if below:
        args = arguments(frame)
        live[id(frame)] = [frame, below, args, {k: digest(v) for k, v in args.items()}, [bool(code.co_flags & 0x20), bool(code.co_flags & 0x280)], []]
def finish(frame, how, value):
    entry = live.pop(id(frame), None)
    if entry and entry[0] is frame:
        after = {k: digest(v) for k, v in entry[2].items()}
        moved = sorted([k, after[k][0]] for k in after if after[k][0] != entry[3][k][0])
        blind = value[1] or any(x[1] for x in entry[5]) or any(x[1] for d in (entry[3], after) for x in d.values())
        note(entry[1], [entry[4], [x[0] for x in entry[5]], how, value[0], moved], blind)
def note(pairs, what, blind):
    for i in pairs:
        calls = out.setdefault(now[0], {}).setdefault(str(i), [])
        if len(calls) < 5000:
            calls.append([hashlib.sha256(json.dumps(what).encode("utf-8", "replace")).hexdigest()[:16], blind])
        elif len(calls) == 5000:
            calls.append(["more", True])
def on_return(code, offset, value):
    if where(code)[1] not in {p[1] for p in plan}:
        return mon.DISABLE
    finish(sys._getframe(1), "return", digest(value))
def on_yield(code, offset, value):
    if where(code)[1] not in {p[1] for p in plan}:
        return mon.DISABLE
    entry = live.get(id(sys._getframe(1)))
    if entry and len(entry[5]) < 200:
        entry[5].append(digest(value))
    elif entry and len(entry[5]) == 200:
        entry[5].append(("?", True))
def on_unwind(code, offset, error):
    if live:
        args = digest(BaseException.args.__get__(error))
        finish(sys._getframe(1), "raise", ([type(error).__qualname__, args[0]], args[1]))
mon.register_callback(TOOL, E.PY_START, on_start)
mon.register_callback(TOOL, E.PY_RETURN, on_return)
mon.register_callback(TOOL, E.PY_YIELD, on_yield)
mon.register_callback(TOOL, E.PY_UNWIND, on_unwind)
mon.set_events(TOOL, E.PY_START | E.PY_RETURN | E.PY_YIELD | E.PY_UNWIND)
class Plugin:
    def pytest_runtest_logstart(self, nodeid, location):
        now[0] = nodeid
    def pytest_runtest_logfinish(self, nodeid, location):
        now[0] = ""
        for frame, below, args, before, kind, items in list(live.values()):  # generators that were not used up
            note(below, [kind, [x[0] for x in items], "suspended", "", ""], True)
        live.clear()
    def pytest_runtest_logreport(self, report):
        if report.when == "call" or report.outcome != "passed":
            if state.get(report.nodeid) != "failed":
                state[report.nodeid] = report.outcome
import pytest
code = pytest.main(["-q", "-p", "no:cacheprovider", "--tb=no", "--basetemp=" + os.environ["TMPDIR"] + "/pytest"], plugins=[Plugin()])
mon.set_events(TOOL, 0)
json.dump({"state": state, "out": out}, open(os.environ["TMPDIR"] + "/out.json", "w"))
sys.exit(int(code))
'''


def outcomes(repo: Path, commit: str, pairs: list[InteractionCoverage]) -> dict:
    """What the changed symbols did below their readers, per test and pair, call by call."""
    with commit_box(repo, commit) as box:
        tree = box / "tree"
        (box / "tmp" / "pairs.json").write_text(json.dumps([
            [str(tree / w.changed_symbol.partition("::")[0]), w.changed_symbol.partition("::")[2],
             str(tree / w.reader_symbol.partition("::")[0]), w.reader_symbol.partition("::")[2]] for w in pairs]))
        r = sandbox().run([sys.executable, "-c", _OUTCOMES], box, reads=tool_grants(sys.executable), timeout=180)
        got = json.loads(read_untrusted(box / "tmp" / "out.json") or b"null")
    if not isinstance(got, dict):
        raise RuntimeError(f"no outcomes: {r.output[-500:]}")
    return got


def compare(one: list, again: list, merged: list) -> str:
    """Two runs of the reader's branch and one of the merge. A call is [digest, whether part of it cannot be compared]."""
    if not one and not again and not merged:
        return "not called"
    if len(one) != len(again):
        return "unstable"
    if not one or not merged:
        return "called on one side only"
    if len(one) != len(merged):
        return "exposed"
    steady = [x[0] == y[0] for x, y in zip(one, again, strict=True)]
    if any(ok and x[0] != y[0] for ok, x, y in zip(steady, one, merged, strict=True)):
        return "exposed"
    if not all(steady):
        return "unstable"
    return "not comparable" if any(x[1] or y[1] for x, y in zip(one, merged, strict=True)) else "same"


def test_functions(repo: Path, commit: str, path: str) -> dict[str, str]:
    """Source of every test function in a file, by name, to tell whether a test is the same on two commits."""
    p = git(repo, "show", f"{commit}:{path}", check=False)
    if p.returncode:
        return {}
    out: dict[str, str] = {}

    def visit(node, prefix):
        for c in ast.iter_child_nodes(node):
            if isinstance(c, ast.ClassDef):
                visit(c, f"{prefix}{c.name}::")
            elif isinstance(c, (ast.FunctionDef, ast.AsyncFunctionDef)):
                out[prefix + c.name] = ast.dump(c)

    visit(ast.parse(p.stdout), "")
    return out


def exposure(repo: Path, branches: dict[str, str], merged: str, pairs: list[InteractionCoverage]) -> dict[str, dict[int, set[str]]]:
    """Test function -> pair -> what comparing its runs on the reader's branch and on the merge said."""
    result: dict[str, dict[int, set[str]]] = defaultdict(lambda: defaultdict(set))
    if not pairs:
        return result
    on_merge = outcomes(repo, merged, pairs)
    for reader in {w.reader_tx for w in pairs}:
        one, two = (outcomes(repo, branches[reader], pairs) for _ in range(2))
        same: dict[str, bool] = {}
        for t in on_merge["state"]:
            if any(run["state"].get(t) != "passed" for run in (on_merge, one, two)):
                continue
            function = t.split("[")[0]
            if function not in same:
                path, _, name = function.partition("::")
                a, b = (test_functions(repo, c, path).get(name) for c in (branches[reader], merged))
                same[function] = a is not None and a == b
            for i, w in enumerate(pairs):
                if same[function] and w.reader_tx == reader:
                    result[function][i].add(compare(*(run["out"].get(t, {}).get(str(i), []) for run in (one, two, on_merge))))
    return result


def changed_lines(repo: Path, other: str, merged: str) -> dict[str, set[int]]:
    """Lines of the merged tree that come from one side: what the merge adds to the other side. Tests are left out."""
    out: dict[str, set[int]] = defaultdict(set)
    path = None
    for line in git(repo, "diff", "-U0", "--no-color", "--no-ext-diff", "--no-renames", other, merged).stdout.decode(errors="replace").splitlines():
        if line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else None
        elif path and path.endswith(".py") and not is_test_path(path) and (m := re.match(r"@@ -\S+ \+(\d+)(?:,(\d+))? @@", line)):
            out[path] |= set(range(int(m[1]), int(m[1]) + int(m[2] or 1)))
    return out


def executable(source: str, name: str) -> set[int]:
    """Lines that carry instructions, in the module and in everything defined in it."""
    todo, lines = [compile(source, name, "exec", dont_inherit=True)], set()
    while todo:
        code = todo.pop()
        lines |= {n for _, _, n in code.co_lines() if n}
        todo += [c for c in code.co_consts if hasattr(c, "co_lines")]
    return lines


def body(source: str, qualname: str) -> set[int]:
    """Lines that run when a function is called; empty for a class, or if the name is not there exactly once.

    The signature is left out. It runs when the module is imported, so it can never run below a reader.
    """
    nodes = [ast.parse(source)]
    for part in qualname.split("."):
        nodes = [c for n in nodes for c in ast.walk(n) if isinstance(c, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and c.name == part and c is not n]
    if len(nodes) != 1 or isinstance(nodes[0], ast.ClassDef):
        return set()
    return set(range(nodes[0].body[0].lineno, nodes[0].end_lineno + 1))


def trace_lines(repo: Path, merged: str, sides: dict[str, dict[str, set[int]]], pairs: list[InteractionCoverage]) -> dict:
    with commit_box(repo, merged) as box:
        tree = box / "tree"
        want: dict[str, dict[str, set[int]]] = {}
        for side, files in sides.items():
            want[side] = {f: both for f, ls in files.items() if (both := ls & executable((tree / f).read_text(), f))}
        every = {str(tree / f): sorted(set().union(*(w.get(f, set()) for w in want.values()))) for w in want.values() for f in w}
        inner, watch = [], []
        for w in pairs:
            (cf, _, cn), (rf, _, rn) = w.changed_symbol.partition("::"), w.reader_symbol.partition("::")
            mine = set().union(*(x.get(cf, set()) for x in want.values()))
            inner.append(sorted(mine & body((tree / cf).read_text(), cn)) if cn and rn and cf.endswith(".py") and (tree / cf).is_file() else [])
            watch.append([str(tree / rf), rn, str(tree / cf), inner[-1]])
        (box / "tmp" / "lines.json").write_text(json.dumps({"lines": every, "pairs": watch}))
        r = sandbox().run([sys.executable, "-c", _PLUGIN], box, reads=tool_grants(sys.executable), timeout=180)
        got = json.loads(read_untrusted(box / "tmp" / "seen.json") or b"null")
    if not isinstance(got, dict):
        raise RuntimeError(f"no line trace: {r.output[-500:]}")
    return {"state": got["state"], "seen": {t: {(f, n) for f, n in ls} for t, ls in got["seen"].items()}, "want": want,
            "under": {t: {(i, n) for i, n in ls} for t, ls in got["under"].items()}, "inner": inner}


def suspicions(ws: Workspace, a: Transaction, b: Transaction, snaps: dict) -> tuple[list, list[InteractionCoverage], list[dict]]:
    """The detector's findings, the pairs to trace, and per suspicion which of those pairs it needs."""
    found, pairs, needs = ConflictDetector(ws.engine, ws.store, None).detect(a, b, snaps), {}, []
    for c in found:
        if c.status not in (ConflictStatus.SUSPECTED, ConflictStatus.UNVERIFIED):
            continue
        every = interactions(c)
        code = [p for p in every if not is_test_path(p.reader_symbol.split("::")[0]) and not is_test_path(p.changed_symbol.split("::")[0])]
        keys = [(p.writer_tx, p.reader_tx, p.changed_symbol, p.reader_symbol) for p in code]
        for k, p in zip(keys, code, strict=True):
            pairs.setdefault(k, p)
        needs.append({"risk": c.risk, "kind": c.kind.value, "pairs": sorted({list(pairs).index(k) for k in keys}), "only_tests": bool(every) and not code})
    return found, list(pairs.values()), needs


def record(case: Case) -> dict:
    with tempfile.TemporaryDirectory(prefix="bench-clear-") as t:
        repo = Path(t).resolve() / "repo"
        shas = build_branches(case, repo)
        merged, _ = merge(repo, shas["a"], shas["b"])
        with Workspace(repo, policy("full")) as ws:
            a, b = (Transaction(id=f"tx_{n}", agent_id=n, title=t, base_commit=shas["base"], head_commit=shas[n], created_at=i, state=TxState.PROPOSED)
                    for i, (n, t) in enumerate((("a", case.title_a), ("b", case.title_b))))
            found, pairs, needs = suspicions(ws, a, b, {shas["base"]: ws.engine.snapshot(shas["base"]), a.id: ws.engine.snapshot(shas["a"]), b.id: ws.engine.snapshot(shas["b"])})
            report = ws.verifier.verify_pair(a, b, interactions=pairs) if pairs else ws.verifier.verify_pair(a, b)
        lines = trace_lines(repo, merged, {"a": changed_lines(repo, shas["b"], merged), "b": changed_lines(repo, shas["a"], merged)}, pairs)
        green = report.model_copy(update={"verdict": "verified_compatible"})
        shown = exposure(repo, {a.id: shas["a"], b.id: shas["b"]}, merged, pairs)
        tests: dict[str, dict] = {}
        for node, outcome in lines["state"].items():
            entry = tests.setdefault(node.split("[")[0], {"ok": True, "lines": set(), "pairs": set(), "under": set()})
            entry["ok"] &= outcome != "failed"
            entry["lines"] |= lines["seen"].get(node, set())
            entry["under"] |= lines["under"].get(node, set())
        for i, w in enumerate(report.interactions):
            for t_ in w.tests:
                if t_.split("[")[0] in tests:
                    tests[t_.split("[")[0]]["pairs"].add(i)
        for t_, entry in tests.items():
            entry["outcomes"] = {str(i): sorted(x) for i, x in shown.get(t_, {}).items() if x != {"not called"}}
        return {"case": case.id, "split": case.split, "label": case.label, "category": case.category, "repo": case.repo, "task_key": case.task_key, "fingerprint": fingerprint(case),
                "risk": max((c.risk for c in found), default=0.0), "verdict": report.verdict, "suspicions": needs, "certain": len(found) - len(needs),
                # the product's own decision for the suite without its failing tests, which would be a compatible run
                "product": {rule: all(clears(rule, c, green) for c in found) for rule in RULES},
                "pairs": [{"changed": w.changed_symbol, "reader": w.reader_symbol, "covered": w.covered, "lines": lines["inner"][i],
                           "verifier": {"changed_lines": w.changed_lines, "lines_run": w.lines_run}} for i, w in enumerate(report.interactions)],
                "notes": [n for n in report.notes if "interaction" in n],
                "changed_lines": {s: sorted([f, n] for f, ls in w.items() for n in ls) for s, w in lines["want"].items()},
                "at_import": sorted(list(x) for x in lines["seen"].get("", set())),
                "tests": {k: {"ok": v["ok"], "lines": sorted(list(x) for x in v["lines"]), "pairs": sorted(v["pairs"]), "outcomes": v["outcomes"], "under": sorted(list(x) for x in v["under"])} for k, v in tests.items()}}


# ---------------------------------------------------------------------- the weakened suites


def said(row: dict, pair: int, suite: list[str]) -> str:
    """What the tests of a suite together say about one pair under rule ``exposed``."""
    every = {x for t in suite for x in row["tests"][t]["outcomes"].get(str(pair), [])}
    return next((x for x in ("exposed", "called on one side only", "unstable", "not comparable", "same") if x in every), "not called")


def variants(row: dict) -> list[dict]:
    """Green suites of a case and what each rule does with it."""
    good = sorted(t for t, v in row["tests"].items() if v["ok"])
    sides = {s: {tuple(x) for x in ls} for s, ls in row["changed_lines"].items()}
    out = []
    for keep in KEEP:
        for draw in range(1 if keep == 1 else DRAWS):
            rng = random.Random(hashlib.sha256(f"{stats.SEED}:{row['case']}:{keep}:{draw}".encode()).digest())
            suite = [t for t in good if keep == 1 or rng.random() < keep]
            ran = {tuple(x) for t in suite for x in row["tests"][t]["lines"]} | ({tuple(x) for x in row["at_import"]} if suite else set())
            under = {tuple(x) for t in suite for x in row["tests"][t]["under"]}
            hit = {p for t in suite for p in row["tests"][t]["pairs"]}
            holds = {"changed_lines": lambda i: all(ls <= ran for ls in sides.values()), "pair": lambda i: i in hit,
                     # without a changed line in the symbol there is nothing to see, so the suspicion stays open
                     "lines_under_reader": lambda i: row["pairs"][i]["lines"] and all((i, n) in under for n in row["pairs"][i]["lines"]),
                     "exposure": lambda i: said(row, i, suite) == "exposed"}
            out.append({"keep": keep, "tests": len(suite), "cleared": {"always": True, "never": False, **{
                rule: all(c["pairs"] and all(ok(i) for i in c["pairs"]) for c in row["suspicions"]) for rule, ok in holds.items()}}})
    return out


def refactoring(r: dict) -> bool:
    """A control that its author filed as a refactoring: behaviour stays the same, so rule ``exposed`` can never clear it."""
    return r["label"] == "control" and r["category"] == "refactor_feature"


def analyse(rows: list[dict]) -> dict:
    """Shares over cases; the variants of a case are averaged first, and related cases are resampled together.

    Empty suites are counted and left out: the system calls them untested, not green.
    """
    out: dict = {}
    for split in dict.fromkeys(r["split"] for r in rows):
        mine = [r for r in rows if r["split"] == split and r["case"] not in APART and r["label"] != "joint"]
        for label in ("conflict", "control"):
            group = [r for r in mine if r["label"] == label]
            suspected = [r for r in group if r["suspicions"]]
            block: dict = {"cases": len(group), "no_suspicion": sum(r["risk"] == 0 for r in group), "readers_only_in_tests": sum(only_tests(r) for r in group),
                           "suspected": len(suspected), "left": {x: sum(what_is_left(r) == x for r in suspected) for x in LEFT},
                           "undecided_pairs": sum(p["covered"] is None for r in suspected for p in r["pairs"]), "pairs": sum(len(r["pairs"]) for r in suspected)}
            for keep in KEEP:
                every = {r["case"]: [v for v in variants(r) if v["keep"] == keep] for r in suspected}
                got = {c: full for c, vs in every.items() if (full := [v for v in vs if v["tests"]])}

                def cleared(rs, rule, got=got):
                    each = [sum(v["cleared"][rule] for v in got[r["case"]]) / len(got[r["case"]]) for r in rs if r["case"] in got]
                    return sum(each) / len(each) if each else None

                block[f"keep_{keep}"] = {"suites": sum(map(len, every.values())), "empty_suites": sum(not v["tests"] for vs in every.values() for v in vs), "mean_tests": sum(v["tests"] for vs in got.values() for v in vs) / max(1, sum(map(len, got.values()))), **{
                    rule: {"cleared": cleared(suspected, rule), "ci_repo": stats.cluster_bootstrap(suspected, lambda r: r["repo"], lambda rs, rule=rule: cleared(rs, rule))}
                    for rule in RULES}, "pair_minus_changed_lines_ci_repo": stats.cluster_bootstrap(
                        suspected, lambda r: r["repo"], lambda rs: None if cleared(rs, "pair") is None else cleared(rs, "pair") - cleared(rs, "changed_lines"))}
            block["exposure_of_pairs"] = dict(Counter(said(r, i, [t for t, v in r["tests"].items() if v["ok"]]) for r in suspected for i in range(len(r["pairs"]))))
            block["refactorings"] = {r["case"]: {k: v for k, v in variants(r)[0]["cleared"].items()} for r in suspected if refactoring(r)}
            out[f"{split}_{label}"] = block
    out["apart"] = {r["case"]: {"pairs": r["pairs"], "all_tests": variants(r)[0]} for r in rows if r["case"] in APART}
    return out


def choose(rows: list[dict], limit: float = 0.30) -> dict:
    """The rule for C7 by the criterion in benchmark/README.md, on development cases only."""
    if any(not r["split"].startswith("dev") for r in rows):
        raise ValueError("the rule is chosen on development cases")
    mine = [r for r in rows if r["case"] not in APART and r["suspicions"]]
    first = {r["case"]: variants(r)[0]["cleared"] for r in mine}
    names = {y: [r["case"] for r in mine if r["label"] == y] for y in ("conflict", "control")}
    table = {}
    for rule in RULES:
        wrong = [c for c in names["conflict"] if first[c][rule]]
        needless = [c for c in names["control"] if not first[c][rule]]
        table[rule] = {"conflicts_cleared": f"{len(wrong)}/{len(names['conflict'])}", "controls_left_open": f"{len(needless)}/{len(names['control'])}",
                       "false_clearing": len(wrong) / len(names["conflict"]), "needless_open": len(needless) / len(names["control"]),
                       "cleared_conflicts": wrong, "open_controls": needless}
    allowed = [r for r in RULES if table[r]["needless_open"] <= limit]
    best = min(allowed, key=lambda r: (table[r]["false_clearing"], table[r]["needless_open"], RULES.index(r)))
    return {"rules": table, "allowed": allowed, "chosen": best, "refactorings": [r["case"] for r in mine if refactoring(r)]}


def undecidable(pair: dict) -> str:
    """Why no run says anything about a pair; empty if one does."""
    if pair["covered"] is not None:
        return ""
    if not pair["changed"].partition("::")[0].endswith(".py"):
        return "changed symbol outside Python"
    return "function: thread, process, generator or trace incomplete" if pair["lines"] or pair["verifier"]["changed_lines"] else "field, value, class or no executable changed line"


def crosscheck(rows: list[dict]) -> dict:
    """Our own line tracer against what the verifier recorded, per pair for which one of them knows changed lines."""
    out: dict = {"pairs": 0, "changed_lines_differ": [], "lines_run_differ": [], "rule_within_differs": []}
    for r in rows:
        for i, p in enumerate(r["pairs"]):
            v = p["verifier"]
            if not p["lines"] and not v["changed_lines"]:
                continue
            out["pairs"] += 1
            ran = {n for t in r["tests"].values() if t["ok"] for j, n in t["under"] if j == i}
            where = [r["case"], p["changed"], p["reader"]]
            if set(p["lines"]) != set(v["changed_lines"]):
                out["changed_lines_differ"].append([*where, sorted(p["lines"]), v["changed_lines"]])
            if ran != set(v["lines_run"]):
                out["lines_run_differ"].append([*where, sorted(ran), v["lines_run"]])
            if (bool(p["lines"]) and ran >= set(p["lines"])) != (bool(v["changed_lines"]) and set(v["lines_run"]) >= set(v["changed_lines"])):
                out["rule_within_differs"].append(where)
    return out


def only_tests(r: dict) -> bool:
    """Every suspicion of the case has only tests as readers, so no rule but ``always`` can clear it."""
    return bool(r["suspicions"]) and all(c["only_tests"] for c in r["suspicions"])


LEFT = ("a remaining test ran the pair", "traced, no remaining test ran it", "could not be traced", "only tests known as readers")


def what_is_left(r: dict) -> str:
    """What the suite without its failing tests can say about a suspected case. Not traced is not the same as not run."""
    if only_tests(r):
        return LEFT[3]
    if any(t["ok"] and t["pairs"] for t in r["tests"].values()):
        return LEFT[0]
    return LEFT[2] if any(p["covered"] is None for p in r["pairs"]) or not r["pairs"] else LEFT[1]


def product_differs(rows: list[dict]) -> list:
    """Cases where the product's ``clears`` and this study decide differently, for the rules the product can judge."""
    return [[r["case"], rule, {"study": mine, "product": r["product"][rule]}] for r in rows if r["suspicions"] and not r["certain"]
            for rule in ("always", "pair", "lines_under_reader", "never") if (mine := bool(variants(r)[0]["cleared"][rule])) != r["product"][rule]]


def ceiling(rows: list[dict]) -> dict:
    """True conflicts that no rule for clearing can help."""
    mine = [r for r in rows if r["label"] == "conflict" and r["case"] not in APART]
    return {"conflicts": len(mine), "no_suspicion": [r["case"] for r in mine if r["risk"] == 0],
            "readers_only_in_tests": [r["case"] for r in mine if only_tests(r)],
            "suspicion_not_traceable": [r["case"] for r in mine if r["pairs"] and all(p["covered"] is None for p in r["pairs"])],
            "pairs": sum(len(r["pairs"]) for r in mine), "undecidable_pairs": dict(Counter(w for r in mine for p in r["pairs"] if (w := undecidable(p)))),
            "exposed_but_tests_cannot_tell": [r["case"] for r in mine if r["pairs"] and variants(r)[0]["cleared"]["exposure"]]}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--split", choices=SPLITS)
    ap.add_argument("--analyse", nargs="+", choices=SPLITS)
    ap.add_argument("ids", nargs="*")
    args = ap.parse_args()
    if args.analyse:
        rows = [json.loads(x) for s in args.analyse for x in (OUT / f"clearing-{s}.jsonl").read_text().splitlines()]
        one_version(rows, "clearing study")
        result = {"by_split": analyse(rows), "ceiling": {s: ceiling([r for r in rows if r["split"] == s]) for s in args.analyse}, "crosscheck": crosscheck(rows), "product_differs": product_differs(rows)}
        if all(s.startswith("dev") for s in args.analyse):
            result["choice"] = choose(rows)
            result["choice_without_suspicions_from_tests"] = choose([r for r in rows if not only_tests(r)])
        print(json.dumps(result, indent=1))
        return
    out = OUT / f"clearing-{args.split}.jsonl"
    version = versions()
    if not args.split.startswith("dev"):
        if out.exists():
            raise SystemExit(f"{out} exists: this split is scored once")
        if args.split == "blind":
            check_seal()
        frozen = json.loads((ROOT / "split.json").read_text())
        if any(frozen.get(args.split, {}).get(c.id) != fingerprint(c) for c in load_cases(args.split)):
            raise SystemExit("the cases differ from the frozen split")
        if version != frozen.get("scoring_code"):
            raise SystemExit("the code is not the version frozen for scoring")
    rows = []
    for case in load_cases(args.split, args.ids):
        rows.append({**record(case), **version})
        r = rows[-1]
        print(f"{r['case']:28} {r['label']:8} risk {r['risk']:.2f} pairs {[p['covered'] for p in r['pairs']]} tests {len(r['tests'])} "
              f"failing {sum(not v['ok'] for v in r['tests'].values())} all-but-failing: {[k for k, v in variants(r)[0]['cleared'].items() if v]}", flush=True)
    if not args.ids:
        if versions() != version:
            raise SystemExit("the code changed during the run; nothing was written")
        out.write_text("".join(json.dumps(r) + "\n" for r in rows))


if __name__ == "__main__":
    main()
