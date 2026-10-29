"""How often is the genome engine right? Measured against what Python and tsc say, not against itself.

    .venv/bin/python research/scripts/engine_accuracy.py            # all samples, writes the JSON
    .venv/bin/python research/scripts/engine_accuracy.py referencing --no-write
    .venv/bin/python research/scripts/engine_accuracy.py networkx   # package never used for corrections, own JSON
    .venv/bin/python research/scripts/engine_accuracy.py --split jsonschema pint   # links from recorded runs, own JSON

Each Python sample is an installed pure-Python package copied into a temporary one-commit Git
repository, with (a subset of) the tests it ships. Oracles, all independent of the engine:

calls      The tests run under sys.setprofile (caller frame -> callee frame) and sys.monitoring CALL
           events (the object actually called at each call expression, mapped to an ast.Call by position).
precision  A call edge labelled RESOLVER is judged only where its call expression was executed. It is
           right if the object called there was the edge's target (looking through functools.wraps and
           bound methods), wrong if only other objects were. Edges never executed, and sites that cannot
           be matched to one call expression, are counted and not judged.
missing    Of the distinct (function, function) pairs seen by the profiler with both ends in the
           repository, the share for which the graph has no CALLS edge at all.
tests_for  For each package function executed by at least one test: the share of the tests that executed
           it (setup and teardown included) that tests_for returns. A returned file counts for all tests in it.
signature  Node.signature against inspect.signature of the imported object; raises against the ast.
diff       One ast mutation per function. A mutant whose ast.dump differs but for which engine.diff
           reports no change in that file is a silent miss. Unmutated reformatting (ast.unparse) must give none.
split      Links from recorded runs. The test files are halved at random (seed 0). The verifier's own probe records
           the calls of half A, the profiler above traces half B, and calls and tests_for are measured on B only,
           with the static graph, with the calls from A added, and with the calls and the types seen in A. A file or a test in both halves
           stops the measurement: links always do well on the tests that supplied them.
typescript A small project (below). Oracle: getResolvedSignature of the TypeScript compiler in ui/node_modules.

This file is also the pytest plugin that records the trace (active when EA_OUT is set).
"""

from __future__ import annotations

import ast
import collections
import concurrent.futures
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve()
ROOT = HERE.parents[2]
SAMPLES = {
    "referencing": {"style": "small, typed, attrs classes, pytest functions", "tests": ["test_core.py", "test_exceptions.py", "test_jsonschema.py", "test_retrieval.py"],
                    "dir": "tests", "left_out": "test_referencing_suite.py (its data files are not shipped)"},
    "jsonschema": {"style": "untyped, dispatch through dictionaries of functions, unittest classes", "tests": ["test_cli.py", "test_deprecations.py", "test_format.py", "test_types.py", "test_utils.py", "test_validators.py"],
                   "dir": "tests", "left_out": "test_exceptions.py (needs jsonpath_ng, not installed), test_jsonschema_test_suite.py (data not shipped)"},
    "joblib": {"style": "older procedural and class code, decorators, inheritance, pytest functions", "tests": ["test_func_inspect.py", "test_hashing.py", "test_logger.py", "test_disk.py", "test_memory.py", "test_numpy_pickle_utils.py", "test_store_backends.py", "test_utils.py", "test_config.py"],
               "dir": "test", "left_out": "parallel, dask, memmapping and pickle tests (worker processes are not traced, or slow)"},
}  # fmt: skip
# Added after the engine was corrected, and never used to correct it. Test files were chosen before any result was seen.
UNSEEN = {
    "networkx": {"style": "large, untyped, argument-dispatching decorators, class hierarchy, nested packages; not used for corrections (only timed)",
                 "tests": ["classes/tests/test_graph.py", "classes/tests/test_digraph.py", "classes/tests/test_multigraph.py", "classes/tests/test_multidigraph.py", "classes/tests/test_function.py", "classes/tests/test_reportviews.py", "classes/tests/test_coreviews.py", "classes/tests/test_filters.py",
                           "utils/tests/test_decorators.py", "utils/tests/test_heaps.py", "utils/tests/test_mapped_queue.py", "utils/tests/test_misc.py", "utils/tests/test_unionfind.py",
                           "readwrite/tests/test_adjlist.py", "readwrite/tests/test_edgelist.py", "readwrite/tests/test_gml.py", "readwrite/tests/test_graph6.py", "tests/test_convert.py", "tests/test_relabel.py"],
                 "dir": ".", "left_out": "algorithms, generators, linalg, drawing and the remaining tests (run time)"},
}  # fmt: skip
# Second unseen set, chosen after networkx had guided further corrections (engine f22fb4cb) and before any result was seen.
# Not project dependencies: pip install --only-binary :all: --target DIR mpmath pint; run with PYTHONPATH=DIR.
# Each test file runs in its own process: mpmath's failing tests leave its global precision changed, and later files crawl.
# Rule: all files first chosen; one that needs over FILE_LIMIT seconds traced is dropped and listed under "timed_out".
# engine_accuracy_pint_7files.json is an earlier run with only the files that took under 50 s.
FILE_LIMIT = int(os.environ.get("EA_FILE_LIMIT", "540"))  # wall-clock, so a busy machine needs more
UNSEEN2 = {
    "mpmath": {"style": "numeric, operator overloading, methods attached to a context class at run time", "dir": "tests", "isolate": True,
               "tests": [f"test_{x}.py" for x in ("basic_ops", "bitwise", "convert", "division", "format", "functions", "identify", "interval", "linalg", "matrices", "pickle", "power", "special", "str", "summation", "trig")],
               "left_out": "other slow numeric tests, command line, plotting and demos"},
    "pint": {"style": "typed, mixins, registry classes built at run time, delegates, dataclasses", "dir": "testsuite", "isolate": True,
             "tests": [f"test_{x}.py" for x in ("contexts", "converters", "definitions", "errors", "formatter", "formatting", "infer_base_unit", "log_units", "measurement", "non_int", "pint_eval", "pitheorem", "quantity", "systems", "unit", "util")],
             "left_out": "numpy, dask, babel, matplotlib, cache, issues and typing tests"},
}  # fmt: skip
# Third unseen set, for the links from recorded runs. sympy_sample.json holds the files: all test files shuffled with
# seed 0, and of these the first 16 that finished within 540 s traced. The sample was fixed before anything was scored.
UNSEEN3 = {"sympy": {"style": "very large, symbolic algebra, operator overloading, assumptions computed by metaclasses, multiple dispatch", "dir": ".", "isolate": True,
                     "tests": json.loads(_sample.read_text())["files"] if (_sample := HERE.parent / "sympy_sample.json").exists() else [],
                     "left_out": "every file that was not drawn, and those that took over 540 s"}}  # fmt: skip
SAMPLES_ALL = {**SAMPLES, **UNSEEN, **UNSEEN2, **UNSEEN3}

# ------------------------------------------------------------------ pytest plugin: the trace

if os.environ.get("EA_OUT"):
    import builtins
    import functools
    import inspect
    import threading

    _root = os.path.realpath(os.environ["EA_REPO"]) + os.sep
    _ids: dict = {}
    _pairs: collections.Counter = collections.Counter()  # (caller, callee, how) from the profiler
    _sites: dict = {}  # (path, end line, end col) -> {ids of the called object}
    _ran: dict = collections.defaultdict(set)  # function id -> test ids
    _gen_calls: set = set()  # (caller, generator function) from CALL events
    _test = [None]

    def _sym(code):
        """path::qualname of repository code; lambdas and comprehensions count as the function around them."""
        if code not in _ids:
            # "<frozen os>" and "<attrs generated ...>" are not files; realpath would place them in the cwd
            p = "" if code.co_filename.startswith("<") else os.path.realpath(code.co_filename)
            if not p.startswith(_root):
                _ids[code] = None
            else:
                parts = []
                for x in code.co_qualname.split("."):
                    if x == "<locals>":
                        continue
                    if x.startswith("<"):
                        break
                    parts.append(x)
                rel = p[len(_root):]
                body = not code.co_flags & inspect.CO_NEWLOCALS or code.co_name == "<module>"
                _ids[code] = (rel + "::" + ".".join(parts) if parts else rel, body)
        return _ids[code]

    def _profile(frame, event, arg):
        if event != "call":
            return
        me = _sym(frame.f_code)
        if me is None or me[1] or "::" not in me[0]:
            return
        if _test[0]:
            _ran[me[0]].add(_test[0])
        flags = frame.f_code.co_flags
        if flags & (inspect.CO_GENERATOR | inspect.CO_COROUTINE | inspect.CO_ASYNC_GENERATOR):
            return  # entered when resumed, by whoever resumes it: call pairs come from CALL events
        if frame.f_code.co_name.startswith("<"):
            return  # a lambda is not a node
        up, how = frame.f_back, "direct"
        while up is not None:
            src = _sym(up.f_code)
            if src is not None:
                if src[0] != me[0]:
                    _pairs[src[0] + ("|body" if src[1] else ""), me[0], how] += 1
                return
            if up.f_globals.get("__name__", "").split(".")[0] in ("_pytest", "pluggy", "pytest", "unittest"):
                return
            up, how = up.f_back, "through_library"

    def _targets(obj, depth=0):
        out = set()
        while obj is not None and depth < 12:
            depth += 1
            if isinstance(obj, type):
                f = sys.modules.get(obj.__module__)
                path = os.path.realpath(getattr(f, "__file__", None) or "")
                if path.startswith(_root):
                    names = {obj.__qualname__}
                    # jsonschema renames the classes its factory makes; their methods still know the real name
                    for k, v in list(vars(obj).items()):
                        c = getattr(getattr(v, "__func__", v), "__code__", None)
                        if c is not None and c.co_name == k and os.path.realpath(c.co_filename) == path and "." in c.co_qualname:
                            names.add(c.co_qualname.rpartition(".")[0])
                    out |= {"class " + path[len(_root):] + "::" + q.replace(".<locals>", "").removesuffix(".") for q in names}
                for name in ("__new__", "__init__", "__post_init__"):
                    found = inspect.getattr_static(obj, name, None)
                    code = getattr(getattr(found, "__func__", found), "__code__", None)  # __new__ is a staticmethod
                    if code is not None and _sym(code):
                        out.add(_sym(code)[0])
                return out
            obj = getattr(obj, "__func__", obj)
            code = getattr(obj, "__code__", None)
            if code is not None and _sym(code):
                out.add(_sym(code)[0])
                if code.co_flags & inspect.CO_GENERATOR:
                    out.add("generator " + _sym(code)[0])
            elif code is None and not isinstance(obj, functools.partial):
                call = getattr(getattr(type(obj), "__call__", None), "__code__", None)
                if call is not None and _sym(call):
                    out.add(_sym(call)[0])
            try:
                obj = obj.func if isinstance(obj, functools.partial) else getattr(obj, "__wrapped__", None)
            except Exception:
                return out
        return out

    _pos: dict = {}
    mon = sys.monitoring

    def _on_call(code, offset, callable_, arg0):
        src = _sym(code)
        if src is None:
            return mon.DISABLE
        if callable_ is builtins.__build_class__:
            return  # its position ends where the last statement of the class ends
        if code not in _pos:
            _pos[code] = list(code.co_positions())
        _, end, _, col = _pos[code][offset // 2]
        try:
            got = _targets(callable_)
        except Exception:
            got = {"?"}
        for g in got:
            if g.startswith("generator "):
                _gen_calls.add((src[0] + ("|body" if src[1] else ""), g[10:]))
        path = src[0].split("::")[0]
        _sites.setdefault(f"{path}:{end}:{col}", set()).update(got or {"outside"})

    mon.use_tool_id(4, "engine_accuracy")
    mon.register_callback(4, mon.events.CALL, _on_call)
    mon.set_events(4, mon.events.CALL)
    threading.setprofile(_profile)
    sys.setprofile(_profile)

    def _begin(item):
        # path::Class::name, with the class that pytest reports; parameters are dropped
        _test[0] = item.nodeid.split("[")[0]

    def pytest_runtest_logstart(nodeid, location):
        _test[0] = nodeid.split("[")[0]
        sys.setprofile(_profile)  # some tests install their own

    def pytest_runtest_logfinish(nodeid, location):
        _test[0] = None

    _outcomes = collections.Counter()
    _all: set = set()

    def pytest_runtest_logreport(report):
        if report.when == "call" or report.outcome == "skipped" or report.failed:
            _outcomes[report.outcome] += 1
            _all.add(report.nodeid.split("[")[0])

    def pytest_sessionfinish(session):
        sys.setprofile(None)
        mon.set_events(4, 0)
        with open(os.environ["EA_OUT"], "w") as f:
            json.dump({"pairs": [[*k, n] for k, n in _pairs.items()], "sites": {k: sorted(v) for k, v in _sites.items()},
                       "ran": {k: sorted(v) for k, v in _ran.items()}, "generator_calls": sorted(_gen_calls),
                       "tests": sorted(_all), "outcomes": dict(_outcomes)}, f)  # fmt: skip


# ------------------------------------------------------------------ helpers


def git(root, *args):
    env = {**os.environ, "GIT_AUTHOR_NAME": "a", "GIT_AUTHOR_EMAIL": "a@example.invalid", "GIT_COMMITTER_NAME": "a", "GIT_COMMITTER_EMAIL": "a@example.invalid"}
    return subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *args], cwd=root, env=env, check=True, capture_output=True, text=True).stdout


def commit(root, msg):
    git(root, "add", "-A")
    git(root, "commit", "-qm", msg)


def engine_for(root):
    from helix.core.store import Store
    from helix.genome.engine import GenomeEngine

    return GenomeEngine(root, Store(":memory:"))


def pct(a, b):
    return round(a / b, 4) if b else None


def trailing(fn):
    return fn.attr if isinstance(fn, ast.Attribute) else fn.id if isinstance(fn, ast.Name) else None


# ------------------------------------------------------------------ call edges and tests_for


def measure_calls(repo: Path, snap, trace: dict) -> dict:
    from helix.core.models import EdgeKind, NodeKind

    calls_at = collections.defaultdict(list)  # (path, first line of the called expression) -> [(ends key, name)]
    for p in repo.rglob("*.py"):
        rel = p.relative_to(repo).as_posix()
        for n in ast.walk(ast.parse(p.read_bytes())):
            if isinstance(n, ast.Call):
                calls_at[rel, n.func.lineno].append((f"{rel}:{n.end_lineno}:{n.end_col_offset}", trailing(n.func)))
    pairs = {(a, b) for a, b, _, _ in trace["pairs"]}
    counts, wrong = collections.Counter(), []
    in_repo = [e for e in snap.edges if e.kind == EdgeKind.CALLS and snap.nodes[e.src].language == "python"]
    for label in ("resolver", "heuristic"):
        for e in in_repo:
            if e.provenance.value != label:
                continue
            counts[label, "edges"] += 1
            via = e.attrs.get("via")
            if via in ("fixture", "autouse", "setup", "setup of a subclass"):  # run by pytest: there is no call expression to observe
                counts[label, "fixture_not_judged"] += 1
                continue
            dst = e.dst
            want = {("class " if snap.nodes[dst].kind in (NodeKind.CLASS, NodeKind.TYPE, NodeKind.DB_MODEL) else "") + dst}
            path = (snap.nodes[e.src].path if e.src in snap.nodes else e.src)
            if via == "property" and "calls" not in e.attrs:
                src_ran = (e.src, dst) in pairs
                counts[label, "right" if src_ran else "property_not_judged"] += 1
                continue
            got, other, executed = False, set(), False
            for line in e.attrs["lines"]:
                here = calls_at.get((path, line), [])
                name = snap.nodes[dst].name
                owner = dst.split("::")[-1].split(".")[-2] if name in ("__init__", "__post_init__", "__call__") and "." in dst.split("::")[-1] else None
                named = [k for k, n in here if n in (name, owner)] or ([here[0][0]] if len(here) == 1 else [])
                for k, _ in here:
                    if want & set(trace["sites"].get(k, ())):
                        got = True
                for k in named:
                    seen = trace["sites"].get(k)
                    if seen:
                        executed = True
                        other |= set(seen)
            if got:
                counts[label, "right"] += 1
                if other - want - {x for x in other if x.startswith("generator ")} and any(
                        x.split("::")[-1].split(".")[-1] == snap.nodes[dst].name and x != dst and not x.startswith(("class", "generator")) for x in other):
                    counts[label, "right_but_other_targets_too"] += 1
            elif executed:
                counts[label, "wrong"] += 1
                if label == "resolver":
                    wrong.append({"src": e.src, "graph_target": dst, "called": sorted(other)[:4], "at": f"{path}:{e.attrs['lines'][0]}"})
            else:
                counts[label, "site_not_executed_or_unmatched"] += 1

    graph = collections.defaultdict(str)
    for e in in_repo:
        a = e.src
        graph[a, e.dst] = "resolver" if "resolver" in (graph[a, e.dst], e.provenance.value) else e.provenance.value
    seen = {}
    for a, b, how, _ in trace["pairs"]:
        if "|body" not in a and "::" in a:
            seen[a, b] = "direct" if how == "direct" or seen.get((a, b)) == "direct" else how
    for a, b in trace["generator_calls"]:
        if "|body" not in a and "::" in a and a != b:
            seen[a, b] = "direct"
    rec, missing, causes = collections.Counter(), [], collections.Counter()
    attrs = {k: n.attrs for k, n in snap.nodes.items()}
    for (a, b), how in seen.items():
        part = "from_tests" if re.search(r"/tests?/", a) else "from_package"
        rec[how, "pairs"] += 1
        rec[how, part, "pairs"] += 1
        hit = graph.get((a, b))
        if hit:
            rec[how, hit] += 1
        else:
            rec[how, "missing"] += 1
            rec[how, part, "missing"] += 1
            if how == "direct":
                name = b.rsplit(".", 1)[-1].split("::")[-1]
                why = ("callee is not a node" if b not in snap.nodes else "property" if attrs[b].get("property") else
                       "constructor" if name in ("__init__", "__new__", "__post_init__") else
                       "implicit protocol method" if name.startswith("__") else "nested function or closure" if attrs[b].get("nested") else
                       "method" if snap.nodes[b].kind == NodeKind.METHOD else "function through a value")
                causes[why] += 1
                missing.append([a, b, why])
    r = {k[1]: v for k, v in counts.items() if k[0] == "resolver"}
    h = {k[1]: v for k, v in counts.items() if k[0] == "heuristic"}
    judged = r.get("right", 0) + r.get("wrong", 0)
    judged_h = h.get("right", 0) + h.get("wrong", 0)
    d = lambda *k: rec.get(k, 0)  # noqa: E731
    return {
        "resolver_edges": {**r, "judged": judged, "precision": pct(r.get("right", 0), judged)},
        "heuristic_edges": {**h, "judged": judged_h, "precision": pct(h.get("right", 0), judged_h)},
        "traced_pairs": {
            "direct": d("direct", "pairs"), "direct_missing": d("direct", "missing"), "direct_missing_share": pct(d("direct", "missing"), d("direct", "pairs")),
            "direct_found_as_resolver": d("direct", "resolver"), "direct_found_as_heuristic": d("direct", "heuristic"),
            **({"direct_found_as_runtime": d("direct", "runtime")} if d("direct", "runtime") else {}),
            "package_callers": d("direct", "from_package", "pairs"), "package_callers_missing": d("direct", "from_package", "missing"),
            "package_callers_missing_share": pct(d("direct", "from_package", "missing"), d("direct", "from_package", "pairs")),
            "through_library_frames": d("through_library", "pairs"), "through_library_missing": d("through_library", "missing"),
        },
        "missing_by_cause": dict(causes.most_common()), "resolver_wrong": wrong, "missing_pairs": sorted(missing),
    }  # fmt: skip


def measure_tests_for(engine, snap, trace: dict) -> dict:
    run = set(trace["tests"])
    total = returned = selected = good = none = complete = 0
    macro, empty = [], []
    for fid, by in sorted(trace["ran"].items()):
        by = set(by) & run
        if re.search(r"/tests?/", fid) or not by or fid not in snap.nodes:
            continue
        got = engine.tests_for(snap, [fid])
        files, ids = {x for x in got if "::" not in x}, {x for x in got if "::" in x}
        chosen = {t for t in run if t in ids or t.split("::")[0] in files}
        hit = by & chosen
        total, returned, selected, good = total + len(by), returned + len(hit), selected + len(chosen), good + len(hit)
        macro.append(len(hit) / len(by))
        complete += hit == by
        if not hit:
            none += 1
            empty.append([fid, len(by)])
    return {"functions": len(macro), "function_test_pairs": total, "returned": returned, "share_returned": pct(returned, total),
            "mean_share_per_function": round(sum(macro) / len(macro), 4) if macro else None,
            "functions_with_every_test_returned": complete, "functions_with_none_returned": none,
            "tests_selected_that_execute_the_function": pct(good, selected), "none_returned": empty}  # fmt: skip


# ------------------------------------------------------------------ signatures and raises

SIG_WORKER = r"""
import importlib, inspect, json, sys
out = {}
for path, qual in json.load(sys.stdin):
    mod = path[:-3].replace('/', '.').removesuffix('.__init__')
    try:
        obj = importlib.import_module(mod)
        parts = qual.split('.')
        for i, p in enumerate(parts):
            obj = inspect.getattr_static(obj, p) if i else vars(obj)[p]
        obj = getattr(obj, '__func__', obj)
        if isinstance(obj, property): obj = obj.fget
        obj = inspect.unwrap(obj)
        if not inspect.isfunction(obj) or obj.__qualname__ != qual: continue
        out[path + '::' + qual] = [[p.name, p.kind.name, p.default is not p.empty] for p in inspect.signature(obj).parameters.values()]
    except Exception:
        pass
json.dump(out, sys.stdout)
"""


def measure_signatures(repo: Path, snap, package: str) -> dict:
    from helix.core.models import NodeKind

    funcs = [n for n in snap.nodes.values() if n.kind in (NodeKind.FUNCTION, NodeKind.METHOD) and n.path.endswith(".py")
             and not re.search(r"/tests?/", n.path) and not n.attrs.get("nested")]  # fmt: skip
    p = subprocess.run([sys.executable, "-c", SIG_WORKER], input=json.dumps([[n.path, n.qualname] for n in funcs]), cwd=repo,
                       env={**os.environ, "PYTHONPATH": str(repo)}, capture_output=True, text=True, timeout=60)  # fmt: skip
    real = json.loads(p.stdout)
    kinds = {"positional": "POSITIONAL_OR_KEYWORD", "positional_only": "POSITIONAL_ONLY", "keyword": "KEYWORD_ONLY", "vararg": "VAR_POSITIONAL", "kwarg": "VAR_KEYWORD"}
    wrong = []
    for n in funcs:
        if n.id in real:
            mine = [[x.name, kinds[x.kind], not x.required and x.kind not in ("vararg", "kwarg")] for x in n.signature.params]
            if mine != real[n.id]:
                wrong.append([n.id, mine, real[n.id]])
    raised, bad = 0, []
    for path in {n.path for n in funcs}:
        for qual, fn in functions(ast.parse((repo / path).read_bytes())):
            node = snap.nodes.get(f"{path}::{qual}")
            if node is None or not node.signature or node.attrs.get("definitions"):
                continue
            names, bound = set(), {x.id for x in ast.walk(fn) if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store)} | {a.arg for a in ast.walk(fn) if isinstance(a, ast.arg)} | {
                h.name for h in ast.walk(fn) if isinstance(h, ast.ExceptHandler) and h.name}
            for r in shallow(fn):
                if isinstance(r, ast.Raise) and r.exc is not None:
                    x = r.exc.func if isinstance(r.exc, ast.Call) else r.exc
                    if trailing(x) and not (isinstance(x, ast.Name) and x.id in bound) and not (isinstance(x, ast.Attribute) and not isinstance(r.exc, ast.Call)):
                        names.add(ast.unparse(x))
            if names:
                raised += 1
                if not names <= set(node.signature.raises):
                    bad.append([node.id, sorted(names), node.signature.raises])
    return {"functions_compared": sum(n.id in real for n in funcs), "signature_mismatches": len(wrong), "mismatch_list": wrong[:20],
            "functions_with_static_raises": raised, "raises_incomplete": len(bad), "raises_list": bad[:20]}  # fmt: skip


def functions(tree, prefix=""):
    for n in ast.iter_child_nodes(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield prefix + n.name, n
        elif isinstance(n, ast.ClassDef):
            yield from functions(n, prefix + n.name + ".")


def shallow(fn):
    todo = list(fn.body)
    while todo:
        n = todo.pop()
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        yield n
        todo += ast.iter_child_nodes(n)


# ------------------------------------------------------------------ diff


def m_slice(n):
    if isinstance(n, ast.Slice) and (n.lower is None) != (n.upper is None):
        n.lower, n.upper = n.upper, n.lower
        return True


def m_constant(n):
    if isinstance(n, ast.Constant) and not getattr(n, "docstring", False) and type(n.value) in (int, str, bool, float):
        n.value = (not n.value) if type(n.value) is bool else n.value + 1 if not isinstance(n.value, str) else n.value + "x"
        return True


def m_operator(n):
    if isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Add, ast.Sub)):
        n.op = ast.Sub() if isinstance(n.op, ast.Add) else ast.Add()
        return True


def m_compare(n):
    swap = {ast.Eq: ast.NotEq, ast.NotEq: ast.Eq, ast.Lt: ast.LtE, ast.Is: ast.IsNot, ast.IsNot: ast.Is, ast.In: ast.NotIn, ast.NotIn: ast.In, ast.Gt: ast.GtE}
    if isinstance(n, ast.Compare) and type(n.ops[0]) in swap:
        n.ops[0] = swap[type(n.ops[0])]()
        return True


def m_negate(n):
    if isinstance(n, ast.If):
        n.test = ast.UnaryOp(ast.Not(), n.test)
        return True


def m_swap_args(n):
    if isinstance(n, ast.Call) and len(n.args) > 1 and ast.dump(n.args[0]) != ast.dump(n.args[1]):
        n.args[0], n.args[1] = n.args[1], n.args[0]
        return True


def m_drop_statement(n):
    if isinstance(n, (ast.FunctionDef, ast.If, ast.For)) and len(n.body) > 1 and isinstance(n.body[-1], (ast.Expr, ast.Assign, ast.Return)):
        n.body.pop()
        return True


def m_rename_attribute(n):
    if isinstance(n, ast.Attribute):
        n.attr += "_x"
        return True


def m_local_import(n):
    if isinstance(n, ast.ImportFrom) and n.module:
        n.module += "_x"
        return True


def m_drop_keyword(n):
    if isinstance(n, ast.Call) and n.keywords:
        n.keywords.pop()
        return True


def m_format_spec(n):
    if isinstance(n, ast.FormattedValue):
        n.conversion = 114 if n.conversion != 114 else 115
        return True


def m_default(n):
    if isinstance(n, ast.arguments) and n.defaults:
        n.defaults[-1] = ast.Constant("changed")
        return True


MUTATORS = {f.__name__[2:]: f for f in (m_slice, m_constant, m_operator, m_compare, m_negate, m_swap_args, m_drop_statement, m_rename_attribute, m_local_import, m_drop_keyword, m_format_spec, m_default)}


def measure_diff(source: Path, package: str, seed=7) -> dict:
    rng = random.Random(seed)
    usual = sys.getrecursionlimit()
    sys.setrecursionlimit(10_000)  # for ast.unparse and ast.dump: sympy has an expression nested too deeply for 1000
    with tempfile.TemporaryDirectory(prefix="ea-diff-") as tmp:
        repo = Path(tmp)
        files = {}
        for p in sorted((source / package).rglob("*.py")):
            rel = p.relative_to(source).as_posix()
            if re.search(r"/tests?/|externals/", rel):
                continue
            files[rel] = p.read_text(encoding="utf-8")
        write = lambda d: [((repo / k).parent.mkdir(parents=True, exist_ok=True), (repo / k).write_text(v, encoding="utf-8")) for k, v in d.items()]  # noqa: E731
        write(files)
        git(repo, "init", "-q")
        commit(repo, "original")
        eng = engine_for(repo)

        def snapshot():  # the engine keeps Python's normal limit, so that a failure of its own is not hidden
            sys.setrecursionlimit(usual)
            try:
                return eng.snapshot()
            finally:
                sys.setrecursionlimit(10_000)

        original = snapshot()
        plain = {k: ast.unparse(ast.parse(v)) + "\n" for k, v in files.items()}
        write(plain)
        commit(repo, "reformatted")
        base = snapshot()
        reform = eng.diff(original, base).changes
        by_kind, silent = {}, []
        for name, mutate in MUTATORS.items():
            tried = 0
            text = {}
            for rel, src in plain.items():
                tree = ast.parse(src)
                for x in ast.walk(tree):  # docstrings are not behaviour to the engine, by design
                    if isinstance(x, ast.Expr) and isinstance(x.value, ast.Constant):
                        x.value.docstring = True
                done = []
                for qual, fn in functions(tree):
                    spots = [n for s in [fn.args, *fn.body] for n in ast.walk(s)] + [fn]
                    rng.shuffle(spots)
                    before = ast.dump(fn)
                    if any(mutate(n) and ast.dump(fn) != before for n in spots if n is fn or not isinstance(n, (ast.FunctionDef, ast.ClassDef))):
                        done.append(qual)
                if done:
                    text[rel] = (ast.unparse(tree) + "\n", done)
            if not text:
                continue
            write({k: v for k, (v, _) in text.items()})
            commit(repo, name)
            changed = eng.diff(base, snapshot()).changes
            ids = {c.symbol_id for c in changed} | {c.new_symbol_id for c in changed}
            miss = []
            for rel, (_, done) in text.items():
                for qual in done:
                    tried += 1
                    sid = f"{rel}::{qual}"
                    if not any(i and (i == sid or i.startswith(sid + ".")) for i in ids):
                        miss.append(sid)
            by_kind[name] = {"mutants": tried, "silent": len(miss)}
            silent += [[name, m] for m in miss[:8]]
            write(plain)
            commit(repo, "restore")
        # Separately: a module-level "from m import f" now binds another object to the same local name.
        text = {}
        for rel, src in plain.items():
            tree = ast.parse(src)
            hit = next((x for x in tree.body if isinstance(x, ast.ImportFrom) and x.names[0].name != "*" and x.module != "__future__"), None)
            if hit:
                a = hit.names[0]
                hit.names[0] = ast.alias(a.name + "_x", a.asname or a.name)
                text[rel] = ast.unparse(tree) + "\n"
        write(text)
        commit(repo, "imports")
        paths = {(i or "").split("::")[0] for c in eng.diff(base, snapshot()).changes for i in (c.symbol_id, c.new_symbol_id)}
        imports = {"files": len(text), "silent": sum(k not in paths for k in text)}
        n = sum(v["mutants"] for v in by_kind.values())
        s = sum(v["silent"] for v in by_kind.values())
        return {"mutants": n, "silent": s, "silent_share": pct(s, n), "by_mutation": by_kind, "module_import_repointed": imports, "examples": silent,
                "reformat_only_false_changes": len(reform), "reformat_symbols": len(original.nodes),
                "reformat_examples": [[c.kind.value, c.symbol_id, c.detail] for c in reform[:10]]}  # fmt: skip


# ------------------------------------------------------------------ TypeScript

TS_PROJECT = {
    "tsconfig.json": '{"compilerOptions":{"target":"ES2020","module":"commonjs","strict":true,"baseUrl":".","paths":{"@lib/*":["src/lib/*"]}},"include":["src"]}\n',
    "src/lib/money.ts": "export class Money {\n  constructor(readonly cents: number) {}\n  static of(x: number): Money { return new Money(Math.round(x * 100)); }\n  plus(o: Money): Money { return new Money(this.cents + o.cents); }\n  format(): string { return pad(this.cents); }\n}\nexport function pad(n: number): string { return n.toFixed(2); }\nexport const zero = () => Money.of(0);\n",
    "src/lib/index.ts": "export * from './money';\nexport { log as write } from './log';\n",
    "src/lib/log.ts": "export interface Sink { put(line: string): void }\nexport class ConsoleSink implements Sink { put(line: string) { emit(line); } }\nexport class MemorySink implements Sink { lines: string[] = []; put(line: string) { this.lines.push(line); } }\nfunction emit(s: string) { console.log(s); }\nexport function log(sink: Sink, s: string) { sink.put(s); }\n",
    "src/repo.ts": "import { Money } from '@lib/money';\nexport interface Item { id: string; price: Money }\nexport abstract class Repo<T> {\n  protected rows = new Map<string, T>();\n  abstract key(x: T): string;\n  save(x: T): T { this.rows.set(this.key(x), x); this.after(x); return x; }\n  after(_x: T): void {}\n  all(): T[] { return [...this.rows.values()]; }\n}\nexport class ItemRepo extends Repo<Item> {\n  key(x: Item) { return x.id; }\n  after(x: Item) { audit(x); }\n  cheapest(): Item | undefined { return this.all().sort((a, b) => a.price.cents - b.price.cents)[0]; }\n}\nexport function audit(x: Item) { return x.price.format(); }\n",
    "src/service.ts": "import { ItemRepo, type Item } from './repo';\nimport { Money, zero, write } from './lib';\nimport * as logs from './lib/log';\nimport total from './total';\nexport class Cart {\n  private sink: logs.Sink = new logs.MemorySink();\n  constructor(private repo: ItemRepo) {}\n  add(id: string, price: number): Item {\n    const item = { id, price: Money.of(price) };\n    write(this.sink, id);\n    return this.repo.save(item);\n  }\n  total(): Money { return total(this.repo.all()); }\n  receipt(): string[] { return this.repo.all().map((i) => i.price.format()); }\n  best = () => this.repo.cheapest() ?? this.add('none', 0);\n}\nexport async function open(): Promise<Cart> { return new Cart(new ItemRepo()); }\nexport function empty() { return zero().plus(zero()); }\n",
    "src/total.ts": "import type { Item } from './repo';\nimport { Money } from './lib/money';\nexport default function total(items: Item[]): Money {\n  return items.reduce((sum, i) => sum.plus(i.price), Money.of(0));\n}\n",
    "src/handlers.ts": "import { open } from './service';\nimport { audit as check } from './repo';\nfunction onAdd(id: string) { return open().then((c) => c.add(id, 1)); }\nasync function onTotal() { const cart = await open(); const t = cart.total(); return t.format(); }\nexport const routes: Record<string, (id: string) => Promise<unknown>> = { add: onAdd, total: onTotal };\nexport function run(name: string, id: string) { return routes[name](id); }\nexport function shadow(check: (x: string) => void) { check('a'); }\nexport async function verify() { const { repo } = { repo: (await open()).add('x', 2) }; return check(repo); }\n",
}
TS_ORACLE = r"""
const ts = require(process.argv[2]), path = require('path'), root = process.argv[3];
const cfg = ts.parseJsonConfigFileContent(ts.readConfigFile(root + '/tsconfig.json', ts.sys.readFile).config, ts.sys, root);
const prog = ts.createProgram(cfg.fileNames, cfg.options), ck = prog.getTypeChecker(), out = [];
const errors = ts.getPreEmitDiagnostics(prog).map(d => ts.flattenDiagnosticMessageText(d.messageText, ' '));
function name(n) {
  const parts = [];
  for (let x = n; x && !ts.isSourceFile(x); x = x.parent) {
    if (ts.isConstructorDeclaration(x)) parts.unshift('constructor');
    else if ((ts.isFunctionLike(x) || ts.isClassLike(x) || ts.isInterfaceDeclaration(x)) && x.name) parts.unshift(x.name.getText());
    else if ((ts.isVariableDeclaration(x) || ts.isPropertyDeclaration(x)) && x.initializer && ts.isFunctionLike(x.initializer) && x.initializer.body) parts.unshift(x.name.getText());
  }
  const f = path.relative(root, n.getSourceFile().fileName);
  return parts.length ? f + '::' + parts.join('.') : f;
}
for (const sf of prog.getSourceFiles()) {
  if (sf.isDeclarationFile) continue;
  (function walk(n) {
    if (ts.isCallExpression(n) || ts.isNewExpression(n)) {
      const d = ck.getResolvedSignature(n)?.declaration;
      let sym = ck.getSymbolAtLocation(ts.isPropertyAccessExpression(n.expression) ? n.expression.name : n.expression);
      if (sym && sym.flags & ts.SymbolFlags.Alias) sym = ck.getAliasedSymbol(sym);
      const inside = d && !d.getSourceFile().isDeclarationFile;
      const cls = ts.isNewExpression(n) && sym?.valueDeclaration && !sym.valueDeclaration.getSourceFile().isDeclarationFile ? name(sym.valueDeclaration) : null;
      const real = inside && !ts.isFunctionTypeNode(d);
      if (real || cls) out.push({src: name(n.parent), dst: real ? name(d) : null, cls, iface: !!(real && ts.isMethodSignature(d)),
        abstract: !!(real && ts.getCombinedModifierFlags(d) & ts.ModifierFlags.Abstract), line: sf.getLineAndCharacterOfPosition(n.expression.getStart()).line + 1, text: n.getText().slice(0, 60)});
    }
    ts.forEachChild(n, walk);
  })(sf);
}
console.log(JSON.stringify({calls: out, errors}));
"""


def measure_typescript() -> dict:
    lib = next((p for p in (ROOT / "ui/node_modules/typescript", ROOT / "sdk-ts/node_modules/typescript") if p.exists()), None)
    if lib is None or shutil.which("node") is None:
        return {"available": False, "why": "node or the typescript package is missing"}
    with tempfile.TemporaryDirectory(prefix="ea-ts-") as tmp:
        root = Path(tmp).resolve() / "repo"
        for k, v in TS_PROJECT.items():
            (root / k).parent.mkdir(parents=True, exist_ok=True)
            (root / k).write_text(v)
        git(root, "init", "-q")
        commit(root, "c")
        script = Path(tmp) / "oracle.cjs"
        script.write_text(TS_ORACLE)
        p = subprocess.run(["node", str(script), str(lib), str(root)], capture_output=True, text=True, timeout=60, check=True)
        oracle = json.loads(p.stdout)
        snap = engine_for(root).snapshot()
    want = {}
    for c in oracle["calls"]:
        for d in (c["dst"], c["cls"]):
            if d:
                want[c["src"], d] = c
    calls = {(e.src, e.dst): e for e in snap.edges if e.kind.value == "calls"}
    res = [k for k, e in calls.items() if e.provenance.value == "resolver"]
    wrong = [list(k) for k in res if k not in want]
    missing = [[*k, c["text"], "interface member" if c["iface"] else ""] for k, c in want.items() if k not in calls]
    return {"available": True, "files": len(TS_PROJECT) - 1, "compiler_errors": oracle["errors"], "oracle_pairs": len(want), "resolver_edges": len(res),
            "resolver_precision": pct(len(res) - len(wrong), len(res)), "resolver_not_in_oracle": wrong,
            "oracle_pairs_missing": len(missing), "missing_share": pct(len(missing), len(want)), "missing": missing}  # fmt: skip


# ------------------------------------------------------------------ main


def merge(traces: list[dict]) -> dict:
    """Union of traces from separate processes; call counts and outcomes add up."""
    pairs, outcomes = collections.Counter(), collections.Counter()
    sites, ran = collections.defaultdict(set), collections.defaultdict(set)
    for t in traces:
        for *k, n in t["pairs"]:
            pairs[tuple(k)] += n
        outcomes.update(t["outcomes"])
        for into, part in ((sites, t["sites"]), (ran, t["ran"])):
            for k, v in part.items():
                into[k].update(v)
    return {"pairs": [[*k, n] for k, n in pairs.items()], "sites": {k: sorted(v) for k, v in sites.items()},
            "ran": {k: sorted(v) for k, v in ran.items()}, "generator_calls": sorted({tuple(x) for t in traces for x in t["generator_calls"]}),
            "tests": sorted({x for t in traces for x in t["tests"]}), "outcomes": dict(outcomes)}  # fmt: skip


def checkout(name: str, base: Path) -> Path:
    import importlib.util

    origin, repo = Path(importlib.util.find_spec(name).origin).parent, base / "repo"
    shutil.copytree(origin, repo / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "externals") if name != "joblib" else shutil.ignore_patterns("__pycache__", "*.pyc"))
    git(repo, "init", "-q")
    commit(repo, "import")
    return repo


def trace_files(repo: Path, base: Path, files: list[str], isolate: bool) -> tuple[dict, list[str]]:
    """(what the profiler saw while the tests in ``files`` ran, files left out because they took too long)."""
    env = {**os.environ, "EA_REPO": str(repo), "PYTHONPATH": ":".join(filter(None, [str(repo), str(HERE.parent), os.environ.get("PYTHONPATH")])), "PYTHONDONTWRITEBYTECODE": "1", "JOBLIB_MULTIPROCESSING": "0"}
    cmd = [sys.executable, "-m", "pytest", "-q", "--assert=plain", "-p", "engine_accuracy", "-p", "no:cacheprovider", "--rootdir", str(repo)]
    timed_out: list[str] = []

    def run(k: int, some: list[str], limit: int) -> dict | None:
        to = base / f"trace{k}.json"
        try:
            p = subprocess.run([*cmd, *some], cwd=repo, env={**env, "EA_OUT": str(to)}, capture_output=True, text=True, timeout=limit)
        except subprocess.TimeoutExpired:
            if not isolate:
                raise
            timed_out.extend(some)
            return None
        if not to.exists():
            raise RuntimeError(p.stdout[-3000:] + p.stderr[-3000:])
        return json.loads(to.read_text())

    if isolate:
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            trace = merge([x for x in pool.map(lambda kf: run(kf[0], [kf[1]], FILE_LIMIT), enumerate(files)) if x])
    else:
        trace = run(0, files, 1500)
    if not trace["tests"]:
        raise RuntimeError("no test ran")
    return trace, sorted(timed_out)


def measure_package(name: str) -> dict:
    spec = SAMPLES_ALL[name]
    import importlib.metadata

    with tempfile.TemporaryDirectory(prefix=f"ea-{name}-") as tmp:
        base = Path(tmp).resolve()
        repo = checkout(name, base)
        eng = engine_for(repo)
        t = time.perf_counter()
        snap = eng.snapshot()
        build = time.perf_counter() - t
        t = time.perf_counter()
        trace, timed_out = trace_files(repo, base, [f"{name}/{spec['dir']}/{x}" for x in spec["tests"]], bool(spec.get("isolate")))
        loc = sum(len(x.read_bytes().splitlines()) for x in (repo / name).rglob("*.py"))
        r = {"version": importlib.metadata.version(name), "style": spec["style"], "test_files": spec["tests"], "left_out": spec["left_out"], "timed_out": timed_out,
             "python_files": len(list((repo / name).rglob("*.py"))), "lines": loc, "tests_run": len(trace["tests"]), "outcomes": trace["outcomes"],
             "trace_seconds": round(time.perf_counter() - t, 1), "snapshot_seconds": round(build, 2)}  # fmt: skip
        r["calls"] = measure_calls(repo, snap, trace)
        r["tests_for"] = measure_tests_for(eng, snap, trace)
        r["signatures"] = measure_signatures(repo, snap, name)
        print(json.dumps({"before_diff": {name: r}}), flush=True)  # kept in the log if the last part fails
        r["diff"] = measure_diff(repo, name)
        return r


# ------------------------------------------------------------------ split: links from half A, measured on half B


def halves(files: list[str]) -> tuple[list[str], list[str]]:
    mixed = sorted(files)
    random.Random(0).shuffle(mixed)
    cut = (len(mixed) + 1) // 2
    return sorted(mixed[:cut]), sorted(mixed[cut:])


def disjoint(links_from: set[str], measured_on: set[str]) -> None:
    """Both are test ids or test files. There is deliberately no way to switch this off."""
    both = {x.split("::")[0] for x in links_from} & {x.split("::")[0] for x in measured_on}
    if both or not links_from or not measured_on:
        raise SystemExit(f"refused: links may not be scored on the tests that supplied them ({sorted(both)[:3] or 'one half is empty'})")


def record_with_probe(repo: Path, files: list[str], into: Path, limit: int, record: bool = True) -> tuple[dict | None, float]:
    """The verifier's coverage run without its sandbox, which would not let the tests read an uninstalled package's
    dependencies: the same plugin, the same options, the same reader. Returns (record without a commit, seconds)."""
    import helix.verify.runner as runner
    from helix.verify.calls import Calls

    into.mkdir()
    calls = into / "calls"
    (into / "plan").write_text(json.dumps({"root": str(repo), "extra": [], "progress": str(into / "progress"), "trace": "", "cover": True,
                                           "calls": str(calls) if record else "", "watch": [], "select": None}))  # fmt: skip
    env = {k: os.environ[k] for k in ("PATH", "HOME", "TMPDIR", "LANG") if k in os.environ}  # no keys for code that others wrote
    env |= {"PYTHONPATH": ":".join(filter(None, [str(runner.INJECT), str(repo), os.environ.get("PYTHONPATH")])),
           "HELIX_PLAN": str(into / "plan"), "PYTHONDONTWRITEBYTECODE": "1", "JOBLIB_MULTIPROCESSING": "0"}  # fmt: skip
    cmd = [sys.executable, "-m", "pytest", "-p", "helix_probe", "-p", "no:cacheprovider", f"--rootdir={repo}", "--maxfail=0", "--tb=short", "-q", *files]
    t = time.perf_counter()
    try:
        subprocess.run(cmd, cwd=repo, env=env, capture_output=True, timeout=limit)
    except subprocess.TimeoutExpired:
        pass  # what was seen until then was written
    seconds = time.perf_counter() - t
    tree = {p.relative_to(repo).as_posix() for p in repo.rglob("*.py")}
    return Calls.read(calls.read_bytes(), tree).record("") if calls.exists() else None, seconds


def seen_again(snap, trace: dict) -> dict:
    """What half B says about the links that only half A knows. A link is judged if its caller ran in B."""
    pairs = {(a.split("|")[0], b) for a, b, _, _ in trace["pairs"]} | {(a.split("|")[0], b) for a, b in trace["generator_calls"]}
    callers = {a for a, _ in pairs}
    only = [e for e in snap.edges if e.provenance.value == "runtime"]
    judged = [e for e in only if e.src in callers]
    again = sum((e.src, e.dst) in pairs for e in judged)
    return {"links": len(only), "caller_ran_in_b": len(judged), "seen_in_b": again, "share": pct(again, len(judged))}


def compare_halves(repo: Path, records: list[dict], trace: dict) -> dict:
    """``records`` come from half A, ``trace`` from half B."""
    from helix.core.store import Store
    from helix.genome.engine import GenomeEngine

    a = {t for r in records for t in r["tests"]}
    disjoint(a, set(trace["tests"]) | {t for by in trace["ran"].values() for t in by})
    static = engine_for(repo)
    linked, calls_only = (GenomeEngine(repo, Store(":memory:"), runtime_links=True) for _ in range(2))
    head = linked.git.resolve("HEAD")
    kept = [linked.record_calls({**r, "commit": head}) for r in records]
    for r in records:
        calls_only.record_calls({**r, "commit": head, "types": []})
    out: dict = {"tests_in_a": len(a), "tests_in_b": len(trace["tests"]), "calls_recorded": sum(k["calls"] for k in kept), "without_a_symbol": sum(k["unknown"] for k in kept)}
    for label, eng in (("static", static), ("calls_without_types", calls_only), ("with_links", linked)):
        snap = eng.snapshot()
        calls = measure_calls(repo, snap, trace)
        calls.pop("missing_pairs")
        out[label] = {"calls": calls, "tests_for": {k: v for k, v in measure_tests_for(eng, snap, trace).items() if k != "none_returned"}}
        if label == "with_links":
            out["links_only_from_a"] = seen_again(snap, trace)
            out["snapshot"] = {k: v for k, v in snap.stats.items() if k.startswith("runtime")}
    share = {k: out[k]["calls"]["traced_pairs"]["direct_missing_share"] for k in ("static", "calls_without_types", "with_links")}
    out["direct_missing_share"] = {**share, "fall": pct(share["static"] - share["with_links"], share["static"])}
    return out


def measure_split(name: str) -> dict:
    spec = SAMPLES_ALL[name]
    with tempfile.TemporaryDirectory(prefix=f"ea-{name}-") as tmp:
        base = Path(tmp).resolve()
        repo = checkout(name, base)
        a, b = halves([f"{name}/{spec['dir']}/{x}" for x in spec["tests"]])
        disjoint(set(a), set(b))
        groups = [[f] for f in a] if spec.get("isolate") else [a]
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            got = list(pool.map(lambda kf: record_with_probe(repo, kf[1], base / f"a{kf[0]}", FILE_LIMIT if spec.get("isolate") else 1500), enumerate(groups)))
        trace, timed_out = trace_files(repo, base, b, bool(spec.get("isolate")))
        limit = FILE_LIMIT if spec.get("isolate") else 1500
        lost = sorted(f for g, (r, s) in zip(groups, got, strict=True) if r is None or s >= limit for f in g)
        if (lost or timed_out) and "--allow-lost" not in sys.argv:
            raise SystemExit(f"no result: files hit the limit of {limit} s (half A {lost}, half B {timed_out}). Raise EA_FILE_LIMIT or use a quieter machine")
        return {"half_a": a, "half_b": b, "timed_out_in_a": lost, "timed_out_in_b": timed_out, "record_seconds": round(sum(s for _, s in got), 1),
                **compare_halves(repo, [r for r, _ in got if r], trace)}  # fmt: skip


def totals(packages: dict) -> dict:
    """Pooled over the Python samples, so larger packages weigh more."""
    add = lambda *path: sum(_dig(p, path) for p in packages.values())  # noqa: E731
    right, judged = add("calls", "resolver_edges", "right"), add("calls", "resolver_edges", "judged")
    return {"resolver_precision": pct(right, judged), "resolver_judged": judged,
            "traced_direct_pairs": add("calls", "traced_pairs", "direct"),
            "traced_direct_missing_share": pct(add("calls", "traced_pairs", "direct_missing"), add("calls", "traced_pairs", "direct")),
            "tests_for_pairs": add("tests_for", "function_test_pairs"),
            "tests_for_share_returned": pct(add("tests_for", "returned"), add("tests_for", "function_test_pairs")),
            "diff_mutants": add("diff", "mutants"), "diff_silent_share": pct(add("diff", "silent"), add("diff", "mutants"))}  # fmt: skip


def _dig(d, path):
    for k in path:
        d = d.get(k, 0) if isinstance(d, dict) else 0
    return d or 0


def main() -> None:
    split = "--split" in sys.argv
    names = [a for a in sys.argv[1:] if not a.startswith("--")] or [*SAMPLES, *([] if split else ["typescript"])]
    if split and "typescript" in names:
        raise SystemExit("--split needs a package with Python tests")
    result = {"python": sys.version.split()[0], "engine_source_sha256": _source_hash(), "packages": {}}
    for n in names:
        t = time.perf_counter()
        if split:
            shown = result["packages"][n] = measure_split(n)
        elif n == "typescript":
            result["typescript"] = measure_typescript()
            shown = {k: v for k, v in result["typescript"].items() if k != "missing"}
        else:
            r = result["packages"][n] = measure_package(n)
            shown = {"tests": r["tests_run"], "outcomes": r["outcomes"], "resolver": r["calls"]["resolver_edges"], "heuristic": r["calls"]["heuristic_edges"], "traced": r["calls"]["traced_pairs"],
                     "causes": r["calls"]["missing_by_cause"], "tests_for": {k: v for k, v in r["tests_for"].items() if k != "none_returned"},
                     "signatures": {k: v for k, v in r["signatures"].items() if not k.endswith("list")}, "diff": {k: v for k, v in r["diff"].items() if k != "examples"}}  # fmt: skip
        print(f"== {n} ({time.perf_counter() - t:.0f}s)\n{json.dumps(shown, indent=1)}", flush=True)
    if result["packages"] and not split:
        result["pooled"] = totals(result["packages"])
        print(json.dumps(result["pooled"], indent=1))
    if "--no-write" not in sys.argv:
        out = ROOT / "research/results" / (f"engine_accuracy_split_{'_'.join(names)}.json" if split else "engine_accuracy_unseen.json" if set(names) <= set(UNSEEN) else f"engine_accuracy_{'_'.join(names)}.json" if set(names) <= {*UNSEEN2, *UNSEEN3} else "engine_accuracy.json")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, indent=1, sort_keys=False) + "\n")
        print("wrote", out)


def _source_hash() -> str:
    import hashlib

    files = sorted((ROOT / "src/helix/genome").rglob("*.py"))
    return hashlib.sha256(b"".join(f.read_bytes() for f in files)).hexdigest()[:16]


if __name__ == "__main__":
    main()
