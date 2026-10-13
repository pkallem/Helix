"""Which tests can a change affect? Answered from what each test executed when it last ran.

For every test function we keep the repository functions it executed and the content of every file it
depends on: those it executed code in, plus everything its test file imports, directly or not. A test is
left out only if it passed when it was recorded and, comparing that content with the tree at hand,

* no function it executed has a different body,
* nothing outside function bodies differs in any file it depends on (imports, constants, class bodies,
  decorators, signatures, the set of functions defined), and
* its test file does not import any repository file that was not there before.

Because the comparison is by content and not by age or commit, an old record can only select too much.
Always selected: tests without a record, tests that did not pass when recorded, and tests that started
another process or whose own function was not seen to run (skipped, doctest).

What this cannot see: a value cached in memory by one test and used by another, dependence on data files
(the verifier runs everything when such a file changes), dynamic imports of code that is never executed,
and non-deterministic tests. Python 3.12 or later is needed in the interpreter that runs the tests.
"""

from __future__ import annotations

import ast
import hashlib
import json
import sys
import time
import warnings
import zlib
from collections.abc import Iterable
from dataclasses import dataclass, field

from .static import module_names
from .trees import Trees

_FP = f"verify-fp:1:{sys.version_info[0]}.{sys.version_info[1]}"  # ast.dump differs between versions
_Func = (ast.FunctionDef, ast.AsyncFunctionDef)
SESSION = ""  # what runs on import or in session fixtures counts for every test


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()[:16]


def fingerprint(data: bytes) -> dict:
    """{residue, funcs: qualname -> body hash, imports: [level, module, names]} of one Python file.

    Built on ast.dump, so formatting and comments do not count and everything else does. A function inside
    a function belongs to the outer one."""
    funcs: dict[str, str] = {}
    imports: list = []
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(data)
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                imports += [[0, a.name, []] for a in n.names]
            elif isinstance(n, ast.ImportFrom):
                imports.append([n.level, n.module or "", [a.name for a in n.names]])

        def strip(node: ast.AST, prefix: str) -> None:
            for child in ast.iter_child_nodes(node):
                if isinstance(child, _Func):
                    name = prefix + child.name
                    body = "\n".join(map(ast.dump, child.body))
                    funcs[name] = _hash(funcs.get(name, "") + body)  # a getter and its setter share a name
                    child.body = []
                else:
                    strip(child, prefix + child.name + "." if isinstance(child, ast.ClassDef) else prefix)

        strip(tree, "")
        return {"residue": _hash(ast.dump(tree)), "funcs": funcs, "imports": imports}
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return {"residue": hashlib.sha256(data).hexdigest(), "funcs": {}, "imports": []}


@dataclass
class Recorded:
    """What one run saw. Keys of ``shared`` are test files, or SESSION."""

    tests: dict[str, set[str]] = field(default_factory=dict)  # test function -> symbol ids
    opaque: set[str] = field(default_factory=set)
    shared: dict[str, set[str]] = field(default_factory=dict)

    @classmethod
    def read(cls, records: Iterable[dict]) -> Recorded:
        r = cls()
        for rec in records:
            symbols = {str(s) for s in rec.get("symbols") or []}
            if isinstance(rec.get("cover"), str):
                test = rec["cover"].split("[")[0]
                r.tests.setdefault(test, set()).update(symbols)
                if rec.get("opaque"):
                    r.opaque.add(test)
            elif isinstance(rec.get("shared"), str):
                r.shared.setdefault(rec["shared"], set()).update(symbols)
                if rec.get("opaque"):
                    r.opaque.add(rec["shared"])
        return r


class CoverageMap:
    def __init__(self, trees: Trees, store, roots: list[str], interpreter: str):
        self.trees, self.store, self.roots = trees, store, roots
        self.ns = f"verify-cov:1:{_hash(interpreter + chr(0).join(roots))}"
        self._memory: dict[tuple[str, str], bytes] = {}

    # ------------------------------------------------------------------------- storage

    def _get(self, ns: str, key: str):
        raw = self._memory.get((ns, key))
        if raw is None and self.store is not None:
            raw = self.store.cache_get(ns, key)
        return json.loads(zlib.decompress(raw)) if raw else None

    def _put(self, ns: str, key: str, value) -> None:
        raw = zlib.compress(json.dumps(value, separators=(",", ":")).encode())
        if self.store is not None:
            self.store.cache_put(ns, key, raw)
        else:
            self._memory[ns, key] = raw

    def suite_seconds(self) -> float | None:
        """The fastest of the last few full runs, since other load only ever slows a run down."""
        times = self._get(self.ns, "#suite")
        return min(times) if times else None

    def note_suite(self, seconds: float) -> None:
        self._put(self.ns, "#suite", [*(self._get(self.ns, "#suite") or []), round(seconds, 2)][-5:])
        self._put(self.ns, "#over", None)

    def too_slow(self) -> float | None:
        """A time the full suite was seen to exceed, unless that was over a day ago."""
        seen = self._get(self.ns, "#over")
        return seen[0] if seen and time.time() - seen[1] < 86400 else None

    def note_too_slow(self, seconds: float) -> None:
        self._put(self.ns, "#over", [seconds, time.time()])

    # -------------------------------------------------------------------- files and imports

    def fingerprints(self, shas: Iterable[str]) -> dict[str, dict]:
        out, todo = {}, []
        for sha in dict.fromkeys(shas):
            hit = self._get(_FP, sha)
            if hit:
                out[sha] = hit
            else:
                todo.append(sha)
        for sha, data in self.trees.blobs(todo).items():
            out[sha] = fingerprint(data)
            self._put(_FP, sha, out[sha])
        return out

    def closures(self, commit: str, tests: Iterable[str]) -> dict[str, frozenset[str]]:
        """Test file -> every repository file it imports, directly or not, itself and conftest files included."""
        files = {p: s for p, s in self.trees.files(commit).items() if p.endswith(".py")}
        prints = self.fingerprints(files.values())
        names = {p: module_names(p, self.roots) for p in files}
        index: dict[str, str] = {}
        for p in sorted(files):
            for n in names[p]:
                index.setdefault(n, p)

        def packages(path: str) -> set[str]:
            parts = path.split("/")[:-1]
            return {i for n in range(1, len(parts) + 1) if (i := "/".join([*parts[:n], "__init__.py"])) in files}

        def direct(path: str) -> set[str]:
            out = packages(path)
            for level, module, members in prints[files[path]]["imports"]:
                bases = [module]
                if level:
                    cut = level - path.endswith("/__init__.py")
                    bases = [".".join([*n.split(".")[: len(n.split(".")) - cut], *([module] if module else [])]) for n in names[path]]
                for base in bases:
                    wanted = [base, *(f"{base}.{m}" for m in members)]
                    wanted += [base.rsplit(".", k)[0] for k in range(1, base.count(".") + 1)]
                    out |= {index[w] for w in wanted if w in index}
            return out

        edges: dict[str, set[str]] = {}
        result = {}
        for test in dict.fromkeys(tests):
            if test not in files:
                continue
            parts = test.split("/")[:-1]
            confs = {c for n in range(len(parts) + 1) if (c := "/".join([*parts[:n], "conftest.py"])) in files}
            seen, todo = set(), [test, *confs]
            while todo:
                p = todo.pop()
                if p not in seen:
                    seen.add(p)
                    if p not in edges:
                        edges[p] = direct(p)
                    todo += edges[p] - seen
            result[test] = frozenset(seen)
        return result

    # ------------------------------------------------------------------- record and select

    def record(self, commit: str, run: Recorded, status: dict[str, str]) -> int:
        """Keep what ``run`` saw in ``commit``. ``status`` has the outcome by test id; a function whose cases did
        not all pass will always be selected. Returns the number of test functions stored."""
        passed = {t.split("[")[0] for t, s in status.items() if s == "passed"}
        passed -= {t.split("[")[0] for t, s in status.items() if s != "passed"}
        files = self.trees.files(commit)
        closures = self.closures(commit, {t.split("::")[0] for t in run.tests})
        manifests: dict[str, str] = {}
        everywhere = run.shared.get(SESSION, set())
        for test, own in run.tests.items():
            path = test.split("::")[0]
            if path not in closures:
                continue
            symbols = {s for s in own | run.shared.get(path, set()) | everywhere if s.split("::")[0] in files}
            if path not in manifests:
                manifest = {p: files[p] for p in sorted(closures[path])}
                manifests[path] = _hash(json.dumps(manifest))
                self._put("verify-files", manifests[path], manifest)
            name = test.rsplit("::", 1)[-1]
            seen = any(s.rsplit("::", 1)[-1].rsplit(".", 1)[-1] == name for s in own)
            by_file: dict[str, list[str]] = {}
            for s in sorted(symbols):
                p, _, qual = s.partition("::")
                by_file.setdefault(p, []).append(qual)
            self._put(self.ns, test, {
                "manifest": manifests[path], "symbols": by_file,
                "extra": {p: files[p] for p in by_file if p not in closures[path]},
                "opaque": not seen or test not in passed or bool({test, path, SESSION} & run.opaque),
            })  # fmt: skip
        return len(run.tests)

    def executing(self, tests: Iterable[str], symbols: Iterable[str]) -> list[str]:
        """Those of ``tests`` whose record has every one of ``symbols`` or something defined inside it."""
        out = []
        for t in tests:
            ran = (self._get(self.ns, t) or {}).get("symbols", {})
            if all(any(q == name or q.startswith(name + ".") for q in ran.get(path, []))
                   for path, _, name in (s.partition("::") for s in symbols)):  # fmt: skip
                out.append(t)
        return out

    def select(self, commit: str, tests: Iterable[str]) -> tuple[list[str], list[str]]:
        """(tests a difference in content can affect, tests without a record) out of ``tests``."""
        files = self.trees.files(commit)
        tests = list(dict.fromkeys(tests))
        closures = self.closures(commit, {t.split("::")[0] for t in tests})
        manifests: dict[str, dict[str, str] | None] = {}
        diffs: dict[tuple[str, str], set[str] | None] = {}

        def changed(path: str, old: str) -> set[str] | None:
            """Functions with another body; None when the file differs in any other way."""
            key = (path, old)
            if key not in diffs:
                before, now = self._get(_FP, old), files.get(path)
                after = self.fingerprints([now])[now] if now else None
                if not before or not after or before["residue"] != after["residue"]:
                    diffs[key] = None
                else:
                    diffs[key] = {q for q, h in before["funcs"].items() if after["funcs"].get(q) != h}
            return diffs[key]

        def affected(test: str, entry: dict) -> bool:
            key = entry["manifest"]
            if key not in manifests:
                manifests[key] = self._get("verify-files", key)
            manifest = manifests[key]
            if entry["opaque"] or manifest is None:
                return True
            if not closures.get(test.split("::")[0], frozenset()) <= manifest.keys():
                return True
            for path, old in {**manifest, **entry["extra"]}.items():
                if files.get(path) == old:
                    continue
                diff = changed(path, old)
                if diff is None:
                    return True
                # An executed inner function belongs to the outer one, whose body contains it.
                ran = entry["symbols"].get(path, [])
                if any(q == d or q.startswith(d + ".") for d in diff for q in ran):
                    return True
            return False

        chosen, unknown = [], []
        for t in tests:
            entry = self._get(self.ns, t)
            if entry is None:
                unknown.append(t)
            elif affected(t, entry):
                chosen.append(t)
        return chosen, unknown
