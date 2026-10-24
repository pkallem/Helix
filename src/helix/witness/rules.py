"""Running a generated test, and what its outcomes mean.

A test function counts as a witness for the pair (A, B) if

1. it fails on the two changes together,
2. it does not fail on either change alone, and passes on at least one of them, and
3. all of this is the same in two runs.

**A side on which it cannot run.** A test about something that only B adds cannot run on A alone. That is accepted, and
the witness is marked ``one_sided``. "Cannot run" is read narrowly: a name, attribute, module or parameter is missing, and
the line that needed it is in the test itself; or a file is missing that the combination has and this side has not, which
is read from the Git trees. Any other failure on a side, and above all a failed assertion, means that
the test ran there and failed; it then says nothing about the combination. A missing name inside the program is a failure
of the program. If the test can run on neither side, nothing shows that it could ever pass, so it does not count.

**A combination on which the test itself breaks.** If the two together fail with an error raised by a line of the test
that is not an assertion, for example because a function it calls is gone, that counts only if it passes on *both* sides.
With one side alone it would only say that the other change removed or altered something, perhaps on purpose.

A run that gives no result (killed, out of time) counts neither for nor against.

What this cannot do: a one-sided witness can still blame a change for what its task asked for, and a wrong expectation
that holds on both sides and breaks for another reason is not noticed. Repository code runs in the same process as the
test and could forge a result; the sandbox protects the machine and not the verdict. So a witness is a reason to look.
"""

from __future__ import annotations

import ast
import builtins
import json
from pathlib import Path

from ..verify.runner import Runner, Settings
from ..verify.sandbox import Sandbox, read_untrusted, tool_grants
from ..verify.trees import Trees
from .privacy import one_line
from .report import Outcome

# Inside the sandbox. ``own``: the innermost frame of the failure is in the test. Only the standard library is used.
_RUN = r"""
import json, os, re, sys, traceback
tmp = os.environ["TMPDIR"]
root = os.path.realpath(os.getcwd())
sys.path[:0] = [root, *(os.path.join(root, p) for p in json.loads(sys.argv[1]))]
SIGNATURE = re.compile(r"unexpected keyword argument|positional argument|required keyword-only argument|takes no (keyword )?arguments")
def failure(e):
    frames = traceback.extract_tb(e.__traceback__)
    mine = [f.lineno for f in frames if f.filename == "<witness>"]
    if isinstance(e, SyntaxError) and e.filename == "<witness>": mine = [e.lineno or 0]
    own = not frames or frames[-1].filename == "<witness>" or isinstance(e, SyntaxError) and e.filename == "<witness>"
    missing = isinstance(e, (ImportError, NameError, AttributeError)) or isinstance(e, TypeError) and bool(SIGNATURE.search(str(e)))
    return {"error": type(e).__name__, "message": str(e)[:300], "line": mine[-1] if mine else 0, "own": bool(own),
            "file": os.path.relpath(os.path.realpath(e.filename), root) if isinstance(e, FileNotFoundError) and isinstance(e.filename, str) else "",
            "missing": bool(own and missing), "assertion": bool(own and type(e) is AssertionError)}
out, space = {}, {"__name__": "witness"}
try:
    exec(compile(open(tmp + "/witness.py", encoding="utf-8").read(), "<witness>", "exec"), space)
except BaseException as e:
    out["(import)"] = failure(e)
else:
    for name in json.loads(sys.argv[2]):
        try:
            space[name]()
            out[name] = {}
        except BaseException as e:
            out[name] = failure(e)
with open(tmp + "/result.json", "w") as f:
    json.dump(out, f)
"""


def functions(code: str) -> list[str]:
    try:
        return [n.name for n in ast.parse(code).body if isinstance(n, ast.FunctionDef) and n.name.startswith("test_")][:3]
    except (SyntaxError, ValueError, RecursionError):
        return []


class Bench:
    """Runs tests on commits of a private repository. There is no way around the isolation: without it nothing runs."""

    def __init__(self, trees: Trees, sandbox: Sandbox, root: Path, python: str | None = None):
        if not sandbox.isolated:
            raise ValueError("generated code needs a sandbox that isolates")
        self.trees, self.sandbox, self.root, self.python = trees, sandbox, root, python

    def _once(self, commit: str, code: str, names: list[str]) -> dict[str, dict]:
        files = self.trees.files(commit)
        try:
            settings = Settings.parse(self.trees.blobs([files[".helix.yml"]])[files[".helix.yml"]])
        except (KeyError, ValueError):
            settings = Settings()
        python = Runner(self.root, self.sandbox, settings, self.python).python
        paths = [*settings.python_path, *(["src"] if any(f.startswith("src/") for f in files) else [])]
        with self.trees.box(commit) as box:
            (box / "tmp" / "witness.py").write_text(code, encoding="utf-8", errors="replace")
            self.sandbox.run([python, "-c", _RUN, json.dumps(paths), json.dumps(names)], box, reads=tool_grants(python))
            try:
                got = json.loads(read_untrusted(box / "tmp" / "result.json", 1 << 20) or b"null")
            except (ValueError, RecursionError):
                got = None
        if not isinstance(got, dict) or not all(isinstance(v, dict) for v in got.values()):
            return {}
        return dict.fromkeys(names, got["(import)"]) if "(import)" in got else {n: got[n] for n in names if n in got}

    def run(self, commit: str, code: str, names: list[str], combination: str | None = None) -> dict[str, tuple[Outcome, dict]]:
        """The outcome of each function in two runs, each in a clean checkout. For a side, ``combination`` is the commit
        with both changes; it shows whether a file that was not found comes with the other change."""
        one, two = self._once(commit, code, names), self._once(commit, code, names)
        if combination:
            here, there = self.trees.files(commit), self.trees.files(combination)
            for raw in (*one.values(), *two.values()):
                path = raw.get("file")
                if isinstance(path, str) and path in there and path not in here:
                    raw["missing"] = True
        return {n: judge(one.get(n), two.get(n)) for n in names}


def _state(raw: dict | None) -> str:
    if raw is None:
        return "no_result"
    return "passes" if not raw.get("error") else "cannot_run" if raw.get("missing") else "fails"


def judge(one: dict | None, two: dict | None) -> tuple[Outcome, dict]:
    states = _state(one), _state(two)
    raw = one or {}
    try:
        line = int(raw.get("line") or 0)
    except (TypeError, ValueError):
        line = 0
    error = one_line(f"{raw['error']}: {raw.get('message', '')}".rstrip(": "), 300) if raw.get("error") else ""
    same = states[0] == states[1] and raw.get("error") == (two or {}).get("error") and raw.get("line") == (two or {}).get("line")
    return Outcome(state=states[0] if same else "unstable", error=error, line=line), raw


def verdict(both: tuple[Outcome, dict], sides: list[tuple[Outcome, dict]]) -> str:
    """Why this function is no witness, in words that may be shown to the model, or nothing if it is one."""
    state, raw = both[0].state, both[1]
    if state == "passes":
        return "it passes on the combination"
    if state == "unstable":
        return "two runs on the combination gave different results"
    if state == "no_result":
        return "it gave no result on the combination within the limits"
    for which, (o, x) in zip(("first", "second"), sides, strict=True):
        if o.state in ("fails", "unstable", "no_result"):
            what = {"fails": f"it fails with the {which} change alone, line {o.line}: {_kind(x)}", "unstable": f"two runs with the {which} change alone differed",
                    "no_result": f"it gave no result with the {which} change alone"}  # fmt: skip
            return what[o.state]
    passed = sum(o.state == "passes" for o, _ in sides)
    if not passed:
        return f"it can run with neither change alone, line {both[0].line}: {_kind(raw)}"
    if raw.get("own") and not raw.get("assertion") and passed < 2:
        return f"on the combination the test itself breaks, line {both[0].line}: {_kind(raw)}"
    return ""


def _kind(raw: dict) -> str:
    """The type of an error if it is a built-in one. Any other name was chosen by the code that ran, and stays here."""
    name = str(raw.get("error"))
    known = getattr(builtins, name, None)
    return name if isinstance(known, type) and issubclass(known, BaseException) else "another error"
