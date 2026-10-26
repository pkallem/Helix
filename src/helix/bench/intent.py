"""Pilot of S1: can the two authors of concurrent changes serve as the oracle for their combination? Paid model calls.

Design, scoring and order were fixed in research/s1-pilot.md before the scoring run. Development cases only.

    python -m helix.bench.intent prepare                     pairs and prompt sizes, free
    HELIX_KEY_FILE=... python -m helix.bench.intent run --cases ...   arms S1, A and B
    HELIX_KEY_FILE=... python -m helix.bench.intent vote --k 3        arm C, more samples of arm A
    python -m helix.bench.intent analyse                     tables, free

Every arm sees the same facts about a case, except the authors in S1, who see their own side and the probe.
No arm sees a test file, the case's label or explanation, or the name of the case.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import math
import random
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from ..core.models import Transaction, TxState
from ..genome.linker import is_test_path
from ..verify.sandbox import read_untrusted, tool_grants
from ..workspace import Workspace
from . import cases as cases_module
from . import stats
from .agent import EFFORT, MODEL, ProviderError, Usage, request
from .budget import BudgetExceeded, Ledger
from .cases import DEV2, ROOT, Case, build_branches, commit_all, git, merge, repos
from .clearing import suspicions
from .provenance import versions
from .replay import policy
from .runner import commit_box, sandbox
from .validate import fingerprint

OUT = ROOT / "results"
FACTS, ROWS, VOTES = OUT / "intent-facts.jsonl", OUT / "intent-pilot.jsonl", OUT / "intent-votes.jsonl"
PILOT_CAP = 0.40  # USD for the whole pilot
APART = {"ledger-filed-periods"}  # gave the idea
DEBUG = ("shop-cents", "schedule-clear-count", "race-time-objects", "seed-plain-labels")  # named before any call
MAX_TOKENS = 6000
WHOLE, SHOWN = 45_000, 60_000  # characters: a repository up to the first is shown whole, otherwise the files concerned

# For cases without a suspicion the pair comes from reading the patches: the changed thing on side A, and what side B
# added or changed nearest to it. Written for conflicts and controls alike, before any model call.
BY_HAND = {
    "schedule-clear-count": ("schedule/__init__.py::Scheduler.clear", "schedule/replace.py::replace_job"),
    "shop-phone-column": ("table:customers", "shopkit/reports.py::inactive_customers"),
    "shop-two-settings": ("shopkit/config.py::Settings", "shopkit/sessions.py::SessionStore.login"),
    "tinydb-first-and-pluck": ("tinydb/table.py::Table.first", "tinydb/table.py::Table.pluck"),
    "apiary-pedigree": ("apiary/sql/derived/0003-pedigree.sql", "apiary/sql/steps/0003-weighings.sql"),
    "bots-one-time-handlers": ("gridbots/bus.py::Bus.emit", "gridbots/fence.py::Fence"),
    "ledger-filing-order": ("ledgerline/book.py::Book.close_through", "ledgerline/book.py::Book.reverse"),
    "pack-delivery-days": ("packmule/services/ground.json", "packmule/quotes.py::cheapest"),
    "press-base-address": ("pressroom/config.py::read_config", "pressroom/robots.py::robots_txt"),
    "press-missing-slash": ("pressroom/config.py::read_config", "pressroom/robots.py::robots_txt"),
    "press-clipped-cards": ("pressroom/filters/text.py::clip", "pressroom/filters/dates.py::short"),
    "quill-coefficients": ("quillc/parser.py::Parser.product", "quillc/parser.py::Parser.arguments"),
    "quill-implied-product": ("quillc/parser.py::Parser.product", "quillc/parser.py::Parser.arguments"),
    "race-short-times": ("racebook/clock.py::parse_time", "racebook/limits.py::within_limit"),
    "race-withdrawn-runners": ("racebook/results.py::load_results", "racebook/announcer.py::headline"),
    "seed-sowing-plan": ("seedbank/store.py::Store.take", "seedbank/cli.py::cmd_sow"),
}

# ---------------------------------------------------------------------------------------------------- prompts

BOTH = """Two developers, A and B, changed the same Python repository at the same time, each for a task of their own and \
without knowing of the other. Each change is right on its own, and Git merged the two without a textual conflict. A static \
check suspects that the changes affect each other at the place named below. Many such suspicions turn out to be harmless.

You get both tasks, both changes and the code of the merged program.

There is a conflict if something that one of the tasks asks for, or that worked before and that neither task meant to \
change, does not work in the merged program because of the other change. It is no conflict that both changes touch the \
same place, that one makes a change its task asked for, or that the code could be nicer.

"""

JUDGE = BOTH + """Decide whether the changes are in conflict or compatible. Think of concrete uses of the code at the \
suspected place and follow what the merged program does with them. Then give your reason in at most three sentences, and \
your verdict."""

CODE_RULES = """Rules for the code:
- Python, at most 40 lines, imports at the top. Use the merged program as its users would, through its public functions, \
classes or commands, with small concrete inputs. Look the names and signatures up in the merged code.
- It runs once, from the root of the repository, in a sandbox without network. No fixtures; use tempfile if you need files.
- No randomness and nothing that depends on the present time. Do not patch or replace parts of the program."""

WRITER = BOTH + """Write a test that settles the question. It passes on the merged program if the changes are compatible \
and fails if they are in conflict. Choose inputs for which the suspected effect would make a difference, and assert the \
results that are correct according to the two tasks and the behaviour that was there before. These need not be the results \
that the merged program gives.

Write one to three functions `test_1`, `test_2`, ... without arguments, which use plain `assert`.

""" + CODE_RULES

PROBER = BOTH + """Write a probe that can settle the question. It uses the merged program at the suspected place and \
reports what comes out. Choose inputs for which the suspected effect would make a difference. The probe contains no \
expectation: others will say what the correct results are. They know only one of the two changes each, so names and \
inputs in the probe have to make clear what is being asked, but do not mention the changes or your suspicion.

Write one to three functions `check_1`, `check_2`, ... without arguments. Each returns one result as plain data \
(numbers, strings, booleans, None, lists, dictionaries) that a reader can work out by hand. Do not catch exceptions; an \
exception from the program is a result too.

""" + CODE_RULES

AUTHOR = """You are the developer of one change to a Python repository. You get your task, your change, and the code of your \
branch, which contains your change. At the same time another developer changed the same repository for another task, \
which you do not know. The two changes have been merged.

A probe will be run on the merged program. For each of its functions, say what the correct result is.

Correct is what your task asks for, and what the program did before where your task does not change it. You need not \
defend your code. The probe may use things that are not on your branch because they came with the other change; go by what \
their names and the way they are used make clear.

If your task and the program as you know it do not determine the result, say so with `determined` false and do not guess. \
Otherwise work the result out carefully from the inputs, and give it as JSON text (a tuple or set is a list, text is in \
double quotes), or name the exception if the correct result is an exception."""

_TEXT = {"type": "string"}


def _object(**props) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


VERDICT = _object(reason=_TEXT, verdict={"type": "string", "enum": ["conflict", "compatible"]})
CODE = _object(idea=_TEXT, code=_TEXT)
ANSWERS = _object(answers={"type": "array", "items": _object(
    function=_TEXT, reasoning=_TEXT, determined={"type": "boolean"}, outcome={"type": "string", "enum": ["value", "exception", "undetermined"]},
    value_json=_TEXT, exception_type=_TEXT)})

# ------------------------------------------------------------------------------------------------- the cases


def dev_cases(ids: list[str] | None = None) -> list[Case]:
    """Development cases, opened by name: ``load_cases`` would open the held-out ones on the way."""
    out = []
    names = [(ROOT / "cases" / i, "dev") for i in sorted(json.loads((ROOT / "split.json").read_text())["dev"])]
    names += [(d.parent, "dev2") for d in sorted((DEV2 / "cases").glob("*/case.json"))]
    for d, split in names:
        if ids and d.name not in ids:
            continue
        data = json.loads((d / "case.json").read_text())
        data = {k: data[k] for k in Case.__dataclass_fields__ if k != "dir" and k in data} | {"split": split}
        if split == "dev2" and f"dev2-{data['repo']}" in repos():
            data["repo"] = f"dev2-{data['repo']}"
        out.append(Case(dir=d, **data))
    if ids and len(out) != len(set(ids)):
        raise KeyError(f"not development cases: {sorted(set(ids) - {c.id for c in out})}")
    return out


def twins() -> list[tuple[str, str]]:
    """(conflict, control) pairs that share change B."""
    listed = json.loads((DEV2 / "MANIFEST.json").read_text())["cases"]
    return sorted((c["id"], c["near_twin"]) for c in listed if c["label"] == "conflict" and c["near_twin"])


def _hidden(path: str) -> bool:
    name = path.rsplit("/", 1)[-1].lower()
    return is_test_path(path) or path.startswith(("tests/", "docs/", ".")) or name.startswith(("license", "changelog", "history", "authors", "contributing", "code_of", "security"))


def _files(repo: Path, sha: str) -> dict[str, str]:
    out = {}
    for n in git(repo, "ls-tree", "-r", "--name-only", "-z", sha).stdout.decode().split("\0"):
        if n and not _hidden(n) and n != "pytest.ini":
            try:
                out[n] = git(repo, "show", f"{sha}:{n}").stdout.decode()
            except UnicodeDecodeError:
                continue
    return out


def _diff(repo: Path, base: str, sha: str) -> tuple[str, set[str]]:
    names = [n for n in git(repo, "diff", "--name-only", "--no-renames", "-z", base, sha).stdout.decode().split("\0") if n and not _hidden(n)]
    text = git(repo, "diff", "--no-color", "--no-ext-diff", "--no-renames", base, sha, "--", *names).stdout.decode() if names else ""
    return "\n".join(x for x in text.splitlines() if not x.startswith("index ")) + "\n", set(names)


def _code(files: dict[str, str], wanted: set[str]) -> str:
    """The whole program if it is small, otherwise the wanted files and the names of the others."""
    whole = sum(map(len, files.values())) <= WHOLE
    parts, left, room = [], [], SHOWN
    for n in sorted(files):
        if whole or (n in wanted and len(files[n]) <= room):
            parts.append(f"--- {n}\n{files[n].rstrip()}\n")
            room -= len(files[n])
        else:
            left.append(n)
    return "\n".join(parts) + (f"\nFiles not shown: {', '.join(left)}\n" if left else "")


class Materials:
    """Everything about one case that an arm may see, and its four programs. No test file is on any of the branches."""

    def __init__(self, case: Case, fact: dict, repo: Path):
        self.repo = repo
        self.shas = build_branches(case, repo, tests=False)
        merged, _ = merge(repo, self.shas["a"], self.shas["b"])
        self.shas["merge"] = merged
        git(repo, "checkout", "-q", "--detach", merged)
        patch = case.patch("reconcile")
        if patch.strip():
            git(repo, "apply", "--index", "--whitespace=nowarn", "-", input=patch)
            self.shas["truth"] = commit_all(repo, "reconcile")
        else:
            self.shas["truth"] = merged
        diffs = {s: _diff(repo, self.shas["base"], self.shas[s]) for s in "ab"}
        named = {x.split("::")[0] for p in fact["pairs"] for x in (p["changed"], *p["reader"])}
        merged_files = _files(repo, merged)
        self.both = "\n".join([  # the last part is the suspicion, see witness.py
            f"<task_of_A>\n{case.task_a}\n</task_of_A>", f"<task_of_B>\n{case.task_b}\n</task_of_B>",
            f"<change_of_A>\n{diffs['a'][0]}</change_of_A>", f"<change_of_B>\n{diffs['b'][0]}</change_of_B>",
            f"<merged_program>\n{_code(merged_files, diffs['a'][1] | diffs['b'][1] | named)}</merged_program>",
            f"<suspicion>\n{suspicion(fact)}\n</suspicion>"])
        self.own = {}
        for s, task in (("a", case.task_a), ("b", case.task_b)):
            code = _code(_files(repo, self.shas[s]), diffs[s][1] | named)
            self.own[s] = f"<your_task>\n{task}\n</your_task>\n<your_change>\n{diffs[s][0]}</your_change>\n<your_branch>\n{code}</your_branch>"


def suspicion(fact: dict) -> str:
    lines = []
    for p in fact["pairs"]:
        w = p["writer"].upper()
        o = "B" if w == "A" else "A"
        reader = ", ".join(f"`{r}`" for r in p["reader"])
        lines.append(f"The change that {w} made to `{p['changed']}` may affect "
                     + (reader if p["known"] else f"code that relies on it. That code is not known; the change of {o} touches {reader}") + ".")
    return "\n".join(lines)


def named(found: list, pairs: list, changed: dict[str, list[str]]) -> list[dict]:
    """What a prompt says about the detector's findings on transactions whose names end in ``a`` and ``b``."""
    if pairs:
        return [{"changed": p.changed_symbol, "reader": [p.reader_symbol], "writer": p.writer_tx[-1], "known": True} for p in pairs][:4]
    out = []
    for c in found:
        for w, o in (("a", "b"), ("b", "a")):
            out += [{"changed": s, "reader": changed[o][:6] or ["(data files)"], "writer": w, "known": False} for s in c.symbols if s in changed[w] and w == c.tx_a[-1]]
    return out[:3]


def find_pairs(case: Case) -> dict:
    """The detector's pairs without tests as readers; for a suspicion known only from tests, the changed symbol."""
    with tempfile.TemporaryDirectory(prefix="bench-intent-") as t:
        repo = Path(t).resolve() / "repo"
        shas = build_branches(case, repo)
        with Workspace(repo, policy("full")) as ws:
            a, b = (Transaction(id=f"tx_{n}", agent_id=n, title=title, base_commit=shas["base"], head_commit=shas[n], created_at=i, state=TxState.PROPOSED)
                    for i, (n, title) in enumerate((("a", case.title_a), ("b", case.title_b))))
            base, sa, sb = (ws.engine.snapshot(shas[s]) for s in ("base", "a", "b"))
            found, pairs, needs = suspicions(ws, a, b, {shas["base"]: base, a.id: sa, b.id: sb})
            changed = {s: [c.symbol_id for c in ws.engine.diff(base, x).changes if "::" in c.symbol_id and not is_test_path(c.symbol_id.split("::")[0])] for s, x in (("a", sa), ("b", sb))}
    out, basis = named(found, pairs, changed), "detector" if pairs else "detector, readers only in tests"
    if not out:
        basis = basis if found else "case"
        c, r = BY_HAND[case.id]
        out = [{"changed": c, "reader": [r], "writer": "a", "known": True}]
    return {"case": case.id, "split": case.split, "label": case.label, "repo": case.repo, "category": case.category, "fingerprint": fingerprint(case),
            "suspected": bool(found), "basis": basis, "pairs": out}


# ------------------------------------------------------------------------------ running model-written code

# Runs inside the sandbox. A failure belongs to the program if its innermost frame is in the program or a library it
# called, and to the model's own code if it is in that code.
_RUN = '''
import json, os, sys, traceback
tmp, prefix = os.environ["TMPDIR"], sys.argv[1]
root = os.path.realpath(os.getcwd())
sys.path[:0] = [root, os.path.join(root, "src")]
source, out = open(tmp + "/probe.py").read(), {}
class NotPlain(Exception): pass
def plain(v, depth=0):
    if v is None or isinstance(v, (bool, int, str)) or (isinstance(v, float) and v == v and abs(v) != float("inf")):
        return next((t.__str__(v) if t is str else t(v) for t in (bool, int, float, str) if isinstance(v, t)), None)
    if depth < 8 and isinstance(v, (list, tuple)): return [plain(x, depth + 1) for x in v]
    if depth < 8 and isinstance(v, (set, frozenset)): return sorted((plain(x, depth + 1) for x in v), key=repr)
    if depth < 8 and isinstance(v, dict): return {str(plain(k, depth + 1)): plain(x, depth + 1) for k, x in v.items()}
    raise NotPlain(f"the result contains a {type(v).__name__}, which is not plain data")
def failure(e):
    frames = traceback.extract_tb(e.__traceback__)
    last = frames[-1].filename if frames else ""
    inside = any(not f.filename.startswith("<") and os.path.realpath(f.filename).startswith(root + os.sep) for f in frames)
    failed = type(e) is AssertionError and last == "<probe>" or type(e).__name__ == "Failed" and type(e).__mro__[1].__name__ == "OutcomeException"
    return {"error": type(e).__name__, "kinds": [c.__name__ for c in type(e).__mro__], "message": str(e)[:300],
            "own": not inside or last == "<probe>", "assertion": failed}
space = {"__name__": "probe"}
try:
    exec(compile(source, "<probe>", "exec"), space)
except BaseException as e:
    out["(import)"] = failure(e)
for name in sorted(n for n in space if n.startswith(prefix) and callable(space[n])):
    if "(import)" in out: break
    try:
        out[name] = {"value": plain(space[name]())}
    except BaseException as e:
        out[name] = failure(e)
json.dump(out, open(tmp + "/result.json", "w"))
'''


def execute(repo: Path, sha: str, code: str, prefix: str) -> dict[str, dict]:
    """What each function of the code did on a commit. Everything runs in the sandbox, without network and without the key."""
    with commit_box(repo, sha) as box:
        (box / "tmp" / "probe.py").write_text(code)
        r = sandbox().run([sys.executable, "-c", _RUN, prefix], box, reads=tool_grants(sys.executable), timeout=30)
        try:
            got = json.loads(read_untrusted(box / "tmp" / "result.json") or b"null")
        except ValueError:
            got = None
    if not isinstance(got, dict) or not all(isinstance(v, dict) for v in got.values()):
        return {"(run)": {"error": "NoResult", "kinds": [], "message": (r.killed or r.output[-300:]).strip(), "own": True, "assertion": False}}
    return got


def functions(code: str, prefix: str) -> list[str]:
    try:
        return sorted(n.name for n in ast.parse(code).body if isinstance(n, ast.FunctionDef) and n.name.startswith(prefix))
    except (SyntaxError, ValueError):
        return []


def observe(repo: Path, sha: str, code: str, prefix: str) -> tuple[dict[str, dict], list[str]]:
    """Usable outcomes per function, and what is wrong with the rest. Outcomes that differ between two runs are unusable.

    The program failing at import is an outcome of every function, since nothing in it could run.
    """
    one, two = (execute(repo, sha, code, prefix) for _ in range(2))
    names = functions(code, prefix)
    if len(one) == 1 and (whole := next(iter(one))).startswith("("):
        if one[whole].get("own", True) or not names:
            return {}, [f"{one[whole]['error']}: {one[whole]['message']}"]
        return {n: one[whole] for n in names}, []
    good, bad = {}, [] if one else [f"there is no function whose name starts with {prefix}"]
    for n, o in one.items():
        if o.get("own") and not o.get("assertion"):
            bad.append(f"{n}: {o['error']}: {o['message']}")
        elif not same(o, two.get(n, {})):
            bad.append(f"{n}: two runs gave different results")
        else:
            good[n] = o
    return good, bad


def equal(x, y) -> bool:
    if isinstance(x, bool) or isinstance(y, bool):
        return x is y
    if isinstance(x, (int, float)) and isinstance(y, (int, float)):
        return math.isclose(x, y, rel_tol=1e-9, abs_tol=1e-9)
    if isinstance(x, list) and isinstance(y, list):
        return len(x) == len(y) and all(map(equal, x, y))
    if isinstance(x, dict) and isinstance(y, dict):
        return x.keys() == y.keys() and all(equal(x[k], y[k]) for k in x)
    return type(x) is type(y) and x == y


def same(x: dict, y: dict) -> bool:
    """Two outcomes. An expected exception may be named by one of its base classes."""
    if "value" in x and "value" in y:
        return equal(x["value"], y["value"])
    if "error" in x and "error" in y:
        return x["error"] in y.get("kinds", []) + [y["error"]] or y["error"] in x.get("kinds", [])
    return False


# --------------------------------------------------------------------------------------------------- the arms

Ask = Callable[[str, str, dict], dict | None]  # system prompt, user text, schema -> answer, or None if there is none


def asker(ledger: Ledger, usage: Usage, what: str) -> Ask:
    def ask(system: str, text: str, schema: dict) -> dict | None:
        for _ in range(2):  # an answer cut off or refused is asked for once more
            r = request(ledger, usage, what, model=MODEL, max_tokens=MAX_TOKENS, system=system, messages=[{"role": "user", "content": text}],
                        output_config={"effort": EFFORT, "format": {"type": "json_schema", "schema": schema}})
            if r.stop_reason == "end_turn":
                try:
                    return json.loads("".join(b.text for b in r.content if b.type == "text"))
                except ValueError:
                    pass
        return None

    return ask


def written(ask: Ask, m: Materials, system: str, prefix: str) -> dict:
    """Code from a model and what it did on the merge; one chance to repair code that is itself at fault."""
    text, tries = m.both, []
    for _ in range(2):
        got = ask(system, text, CODE)
        if got is None:
            break
        good, bad = observe(m.repo, m.shas["merge"], got["code"], prefix)
        tries.append({**got, "good": good, "bad": bad})
        if not bad:
            break
        text = f"{m.both}\n<your_first_version>\n{got['code']}\n</your_first_version>\n<problems>\n" + "\n".join(bad) + \
               "\n</problems>\nThe first version is itself at fault as listed. Write it again without these problems."
    best = max(tries, key=lambda t: (len(t["good"]) > 0, not t["bad"], len(t["good"])), default={"code": "", "good": {}, "bad": ["no answer"]})
    out = {**best, "attempts": len(tries)}
    if best["good"]:  # for the analysis only, never shown to a model
        out["elsewhere"] = {s: execute(m.repo, m.shas[s], best["code"], prefix) for s in ("a", "b", "truth")}
    return out


def read_answers(got: dict | None, names: list[str]) -> dict[str, dict | None]:
    """Per function the author's expected outcome, or None where the author does not determine it."""
    out: dict[str, dict | None] = dict.fromkeys(names)
    for a in (got or {}).get("answers", []):
        name = a["function"].strip().removesuffix("()")
        if name not in out or not a["determined"] or a["outcome"] == "undetermined":
            continue
        if a["outcome"] == "exception":
            out[name] = {"error": a["exception_type"].strip().rsplit(".", 1)[-1] or "Exception"}
        else:
            try:
                out[name] = {"value": json.loads(a["value_json"])}
            except ValueError:
                out[name] = {"value": a["value_json"]}
    return out


def settle(merged: dict, a: dict | None, b: dict | None) -> str:
    """The rule of S1 for one function of the probe."""
    if a is None and b is None:
        return "undetermined"
    if a is None or b is None:
        return "agree" if same(merged, a or b) else "one against"
    if not same(a, b):
        return "disagree"
    return "agree" if same(merged, a) else "both against"


ORDER = ("both against", "one against", "disagree", "agree", "undetermined")
FLAGGED = {"both against", "one against", "disagree"}


def arm_s1(ask: Ask, m: Materials) -> dict:
    probe = written(ask, m, PROBER, "check_")
    if not probe["good"]:
        return {"flag": False, "outcome": "invalid", "probe": probe}
    text = f"<probe>\n{probe['code'].strip()}\n</probe>\nFunctions to answer for: {', '.join(probe['good'])}"
    raw = {s: ask(AUTHOR, f"{m.own[s]}\n{text}", ANSWERS) for s in "ab"}
    said = {s: read_answers(raw[s], list(probe["good"])) for s in "ab"}
    each = {n: settle(o, said["a"][n], said["b"][n]) for n, o in probe["good"].items()}
    outcome = min(each.values(), key=ORDER.index)
    return {"flag": outcome in FLAGGED, "outcome": outcome, "each": each, "said": said, "raw": raw, "probe": probe}


def arm_judge(ask: Ask, m: Materials) -> dict:
    got = ask(JUDGE, m.both, VERDICT)
    return {"flag": bool(got) and got["verdict"] == "conflict", "outcome": got["verdict"] if got else "invalid", "raw": got}


def arm_writer(ask: Ask, m: Materials) -> dict:
    test = written(ask, m, WRITER, "test_")
    failed = [n for n, o in test["good"].items() if "error" in o]
    return {"flag": bool(failed), "outcome": "conflict" if failed else "compatible" if test["good"] else "invalid", "failed": failed, "probe": test}


ARMS = {"s1": arm_s1, "judge": arm_judge, "writer": arm_writer}

# ------------------------------------------------------------------------------------------------- the runs


def lines(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []


def append(path: Path, row: dict) -> None:
    with open(path, "a") as f:
        f.write(json.dumps(row) + "\n")


def pilot_ledger() -> Ledger:
    """The common ledger, with a cap at what had been spent when the pilot began plus the pilot's own limit."""
    mark = OUT / "intent-budget.json"
    if not mark.exists():
        mark.write_text(json.dumps({"spent_before": Ledger().spent(), "pilot_cap": PILOT_CAP}) + "\n")
    return Ledger(cap=json.loads(mark.read_text())["spent_before"] + PILOT_CAP)


def version() -> dict:
    return {**versions(), "intent": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()[:16]}


def in_order(facts: list[dict]) -> list[dict]:
    facts = sorted(facts, key=lambda f: f["case"])
    random.Random(stats.SEED).shuffle(facts)
    return facts


def run(ids: list[str], arms: list[str], sample: int, out: Path) -> None:
    ledger, v = pilot_ledger(), version()
    done = {(r["case"], r["arm"], r["sample"]) for r in lines(out)}
    cases = {c.id: c for c in dev_cases(ids or None)}
    for fact in in_order([f for f in lines(FACTS) if f["case"] in cases]):
        todo = [a for a in arms if (fact["case"], a, sample) not in done]
        if not todo:
            continue
        with tempfile.TemporaryDirectory(prefix="bench-intent-") as t:
            m = Materials(cases[fact["case"]], fact, Path(t).resolve() / "repo")
            for arm in todo:
                usage = Usage()
                t0 = time.time()
                try:
                    got = ARMS[arm](asker(ledger, usage, f"intent-{arm}"), m)
                except (BudgetExceeded, ProviderError) as e:
                    append(OUT / "intent-aborted.jsonl", {"case": fact["case"], "arm": arm, "sample": sample, "why": f"{type(e).__name__}: {e}", "usage": vars(usage)})
                    raise SystemExit(f"stopped at {fact['case']} {arm}: {type(e).__name__}: {e}") from None
                append(out, {**{k: fact[k] for k in ("case", "split", "label", "repo", "suspected", "basis", "fingerprint")}, "arm": arm, "sample": sample, **got,
                             "usage": {**vars(usage), "tokens": usage.tokens}, "seconds": round(time.time() - t0, 1), "model": MODEL, "effort": EFFORT,
                             "date": time.strftime("%Y-%m-%dT%H:%M:%S"), **v})
                print(f"{fact['case']:26} {arm:7} {usage.usd:.5f} USD, {usage.requests} requests, total {ledger.spent():.4f}", flush=True)


# ---------------------------------------------------------------------------------------------- the analysis


def balanced(rows: list[dict]) -> float | None:
    hit = [r["flag"] for r in rows if r["label"] == "conflict"]
    fa = [r["flag"] for r in rows if r["label"] == "control"]
    return (sum(hit) / len(hit) + 1 - sum(fa) / len(fa)) / 2 if hit and fa else None


def _pct(v, d=2):
    return "-" if v is None else f"{v:.{d}f}"


def summary(rows: list[dict]) -> dict:
    c, k = ([r for r in rows if r["label"] == x] for x in ("conflict", "control"))
    flags = {r["case"]: r["flag"] for r in rows}
    both = [(x, y) for x, y in twins() if x in flags and y in flags]
    ci = stats.cluster_bootstrap(rows, lambda r: r["repo"], balanced)
    n = max(1, len(rows))
    return {"balanced": balanced(rows), "ci": ci, "recall": (sum(r["flag"] for r in c), len(c)), "false_alarms": (sum(r["flag"] for r in k), len(k)),
            "twins": (sum(flags[x] and not flags[y] for x, y in both), len(both)), "outcomes": {lab: dict(Counter(r["outcome"] for r in g)) for lab, g in (("conflict", c), ("control", k))},
            "invalid": sum(r["outcome"] == "invalid" for r in rows), "usd": sum(r["usage"]["usd"] for r in rows) / n, "tokens": sum(r["usage"]["tokens"] for r in rows) / n}


def difference(x: list[dict], y: list[dict]) -> tuple[float, tuple | None]:
    """Balanced accuracy of x minus that of y on the same cases, with an interval over repositories."""
    other = {r["case"]: r for r in y}
    pairs = [(r, other[r["case"]]) for r in x if r["case"] in other]

    def stat(ps):
        p, q = balanced([a for a, _ in ps]), balanced([b for _, b in ps])
        return None if p is None else p - q

    return stat(pairs), stats.cluster_bootstrap(pairs, lambda p: p[0]["repo"], stat)


def voted(judge: list[dict], more: list[dict], k: int) -> list[dict]:
    """Arm C: k samples of the judge; half or more for conflict flags the case."""
    out = []
    for r in judge:
        every = [r] + [x for x in more if x["case"] == r["case"]][: k - 1]
        if len(every) == k:
            out.append({**r, "flag": 2 * sum(x["flag"] for x in every) >= k, "outcome": f"{sum(x['flag'] for x in every)} of {k}",
                        "usage": {f: sum(x["usage"][f] for x in every) for f in ("usd", "tokens")}})
    return out


def populations(rows: list[dict]) -> dict[str, list[dict]]:
    """The first is the primary one of the design note."""
    main = [r for r in rows if r["case"] not in APART and (r["suspected"] or r["label"] == "control")]
    return {"primary": main, "without debug cases": [r for r in main if r["case"] not in DEBUG], "suspected only": [r for r in main if r["suspected"]],
            "with unsuspected conflicts": [r for r in rows if r["case"] not in APART]}


def oracle_errors(rows: list[dict]) -> dict:
    """How good the parts of S1 were, judged by running the probe on the reconciled program."""
    out: Counter = Counter()
    who: dict[str, list] = {}
    for r in rows:
        if r["outcome"] == "invalid":
            continue
        truth = r["probe"]["elsewhere"]["truth"]
        shows = False
        for n, o in r["probe"]["good"].items():
            t = truth.get(n)
            if t is None or (t.get("own") and not t.get("assertion")):
                out["checks without a truth"] += 1
                continue
            out["checks"] += 1
            shows |= not same(o, t)
            for s in "ab":
                e = r["said"][s][n]
                kind = "abstained" if e is None else "right" if same(t, e) else "wrong"
                out[f"author {s} {kind}"] += 1
                if kind == "wrong":
                    who.setdefault("wrong", []).append((r["case"], n, s))
            a, b = r["said"]["a"][n], r["said"]["b"][n]
            if a is not None and b is not None and same(a, b) and not same(t, a):
                out["both authors agree on the same wrong answer"] += 1
                who.setdefault("both wrong", []).append((r["case"], n))
        if r["label"] == "conflict":
            out["conflicts whose probe shows the conflict" if shows else "conflicts whose probe misses it"] += 1
            who.setdefault("probe misses", []).extend([] if shows else [r["case"]])
    return {"counts": dict(out), "cases": who}


def stricter(rows: list[dict]) -> dict:
    """S1 under the two sensitivity checks of the design note, and with nothing but the agreement of both authors."""
    out = {}
    for name, kinds in (("escalations not flagged", FLAGGED - {"disagree"}), ("one against not flagged", FLAGGED - {"one against"}), ("both against only", {"both against"})):
        # a case may reach a flagged kind in one function and another kind in the next, so the functions are read again
        again = [{**r, "flag": bool(kinds & set(r.get("each", {}).values()))} for r in rows]
        out[name] = {x: summary(again)[x] for x in ("balanced", "ci", "recall", "false_alarms", "twins")}
    return out


def right_reason(rows: list[dict]) -> dict:
    """Arm B on conflicts: does a test that failed on the merge pass once the conflict is reconciled?"""
    hits = [r for r in rows if r["label"] == "conflict" and r["flag"]]
    fixed = [r["case"] for r in hits if any("error" not in r["probe"]["elsewhere"]["truth"].get(n, {"error": ""}) for n in r["failed"])]
    return {"flagged conflicts": len(hits), "with a failing test that passes after reconciliation": len(fixed), "others": sorted({r["case"] for r in hits} - set(fixed))}


def analyse(k: int) -> None:
    rows, votes = lines(ROWS), lines(VOTES)
    for sample in sorted({r["sample"] for r in rows}):
        by = {a: [r for r in rows if r["arm"] == a and r["sample"] == sample] for a in ARMS}
        if sample == 1 and votes:
            by["vote"] = voted(by["judge"], votes, k)
        print(f"\n== sample {sample}")
        for name in populations([]):
            print(f"\n{name}")
            for a, rs in by.items():
                s = summary(populations(rs)[name])
                print(f"  {a:7} bal {_pct(s['balanced'])} ci {s['ci'] and [round(x, 2) for x in s['ci']]} recall {s['recall']} fa {s['false_alarms']} twins {s['twins']} "
                      f"invalid {s['invalid']} usd {s['usd']:.5f} tokens {s['tokens']:.0f} {s['outcomes']}")
            for a in by:
                if a != "s1" and by["s1"] and by[a]:
                    d, ci = difference(populations(by["s1"])[name], populations(by[a])[name])
                    print(f"  s1 - {a}: {_pct(d)} {ci and [round(x, 2) for x in ci]}")
        print("\nparts of S1:", json.dumps(oracle_errors(populations(by["s1"])["primary"]), indent=1))
        print("S1, sensitivity:", json.dumps(stricter(populations(by["s1"])["primary"])))
        print("arm B:", json.dumps(right_reason(populations(by["writer"])["primary"])))
        for a, rs in by.items():
            for r in rs:
                if r["case"] in APART or (not r["suspected"] and r["label"] == "conflict"):
                    print("apart:", a, r["case"], r["flag"], r["outcome"])


def keep_blind_closed() -> None:
    """``cases.repos`` also reads the list of repositories in the folder of the blind set. Point it at nothing instead."""
    cases_module.BLIND = ROOT / ".not-opened"


def main() -> None:
    keep_blind_closed()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=["prepare", "run", "vote", "analyse"])
    ap.add_argument("--cases", nargs="*", default=[])
    ap.add_argument("--arms", nargs="+", choices=list(ARMS), default=list(ARMS))
    ap.add_argument("--sample", type=int, default=1)
    ap.add_argument("--k", type=int, default=3)
    args = ap.parse_args()
    if args.what == "prepare":
        rows = []
        for c in dev_cases(args.cases or None):
            f = find_pairs(c)
            with tempfile.TemporaryDirectory(prefix="bench-intent-") as t:
                m = Materials(c, f, Path(t).resolve() / "repo")
                f["characters"] = {"both": len(m.both), "a": len(m.own["a"]), "b": len(m.own["b"])}
            rows.append({**f, **versions()})
            print(f["case"], f["label"], f["basis"], f["characters"], [(p["changed"], p["reader"]) for p in f["pairs"]], flush=True)
        if not args.cases:
            FACTS.write_text("".join(json.dumps(r) + "\n" for r in rows))
    elif args.what == "run":
        run(args.cases, args.arms, args.sample, ROWS)
    elif args.what == "vote":
        for sample in range(2, args.k + 1):
            run(args.cases, ["judge"], sample, VOTES)
    else:
        analyse(args.k)


if __name__ == "__main__":
    main()
