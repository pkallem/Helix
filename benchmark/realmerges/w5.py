"""Study W5: the product's witness check on 100 real merges whose own tests show no interference. See docs/RESEARCH_AGENDA.md.

Arm 1 is the product. Arm 2 (second amendment) asks the same model, on the same material, for conflicts with a concrete use; nothing
runs. Both arms are asked about one merge before the next merge begins.

    python -m realmerges.w5 freeze                      fix the copy of src that everything below runs from; free
    python -m realmerges.w5 dry [--first 3]             a scripted provider: prompts, environments, rule and repair; free
    HELIX_KEY_FILE=... python -m realmerges.w5 run --paid     the study, resumable; PAID
    python -m realmerges.w5 sheets                      what the readers get, and the key they do not get; free

The sample is ``data/w5/sample.json``. It is worked through in the order drawn, so that a stop by the cap leaves out a random rest.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import random
import re
import shutil
import sys
import time
from pathlib import Path

import helix
from helix.bench.budget import Ledger, worst_case
from helix.bench.guards import unguard
from helix.bench.witness_unseen import Recorder, Scripted as Fixed, arm_asked, source as shasum_of_src
from helix.core.gitio import Git
from helix.core.store import Store
from helix.verify.sandbox import Sandbox
from helix.verify.trees import Trees
from helix.witness import AnthropicProvider, Change, Reply, Usage, WitnessChecker, WitnessConfig, rules

from . import projects
from .common import CACHE, DATA, HERE, is_source, load

MODEL, EFFORT, CAP, STOP = "claude-haiku-5-5", "low", 0.95, 3.60  # USD: this study, both arms; all live work together
OUT = DATA / "w5"
LEDGER = HERE.parent / "live" / "ledger.json"  # named here: a copy of src would look for a benchmark folder beside itself
RESULTS, VERSION, MARK = OUT / "results.jsonl", OUT / "version.json", OUT / "budget.json"

# ------------------------------------------------------------------------------------------ the fixed copy


def source_hash(top: Path) -> str:
    h = hashlib.sha256()
    for f in sorted(top.rglob("*.py")):
        h.update(f.relative_to(top).as_posix().encode() + b"\0" + f.read_bytes())
    return h.hexdigest()


def freeze() -> None:
    if RESULTS.exists():
        raise SystemExit("there are paid results; the version stays")
    top = Path(helix.__file__).parent
    digest = source_hash(top)
    dest = CACHE / "w5-src" / digest[:16]
    if not dest.exists():
        shutil.copytree(top, dest / "helix", ignore=shutil.ignore_patterns("__pycache__"))
    VERSION.write_text(json.dumps({"source": digest, "shasum_of_src": shasum_of_src(), "frozen": time.strftime("%Y-%m-%dT%H:%M:%S")}) + "\n")
    print(dest)


def from_copy(module: str = "w5") -> str:
    """Restart with the fixed copy in front, unless this process already uses it. Returns its hash."""
    digest = json.loads(VERSION.read_text())["source"]
    copy = CACHE / "w5-src" / digest[:16]
    if not Path(helix.__file__).is_relative_to(copy):
        os.environ["PYTHONPATH"] = f"{copy}{os.pathsep}{HERE.parent}"
        os.execv(sys.executable, [sys.executable, "-m", f"realmerges.{module}", *sys.argv[1:]])
    if source_hash(copy / "helix") != digest:
        raise SystemExit("the fixed copy was changed")
    return digest


# ----------------------------------------------------------------------------------- one merge as two changes


def subjects(git: Git, base: str, head: str) -> list[tuple[str, bool]]:
    """(title, is a merge) along the first parents, newest first. A pull request that GitHub merged is named by its title."""
    out = []
    for rec in git.run("log", "--first-parent", "--format=%s%x00%b%x00%P%x01", f"{base}..{head}").split("\x01"):
        if rec.strip():
            title, body, parents = rec.strip("\n").split("\0")
            first = next((x.strip() for x in body.splitlines() if x.strip()), "")
            pull = re.match(r"Merge pull request (#\d+)", title)
            out.append((f"{first} ({pull[1]})" if pull and first else title, " " in parents.strip()))
    return out


def change(git: Git, m: dict, side: str) -> Change:
    """One parent. The merge commit's own message is not used: it is written after the fact."""
    if "words" in m:  # W6 adds a commit to each side, see w6_run.py
        return Change(side, commit=m[side], **m["words"][side])
    rows = subjects(git, m["base"], m[side])
    newest = next((t for t, merge in rows if not (merge and t.startswith("Merge"))), rows[0][0])
    title = newest if len(rows) == 1 else f"{len(rows)} commits, the newest: {newest}"
    return Change(side, commit=m[side], title=title, task="\n".join(f"- {t}" for t, _ in reversed(rows)))


def place(m: dict) -> tuple[Path, str]:
    """The clone and the interpreter of the environment built for the project in the replay."""
    row = next(p for p in load("projects") if p["project"] == m["project"] and "selected" in p)
    repo = projects.clone(m["project"], row["url"], row["head"])
    assert repo is not None
    return repo, projects.build_env(m["project"], row["version"], Git(repo))["python"]


def examine(m: dict, provider, budget: float | None = None):
    repo, python = place(m)
    git = Git(repo)
    checker = WitnessChecker(repo, Store(), WitnessConfig(enabled=True, model=MODEL, effort=EFFORT, python=python), provider)
    return checker.check(m["base"], [change(git, m, "a"), change(git, m, "b")], budget)


def material(prompt) -> str:
    """Names everything a prompt holds except the instruction and the form of the answer, in which the arms differ."""
    return hashlib.sha256(json.dumps([prompt.stable, prompt.text, prompt.max_tokens]).encode()).hexdigest()[:16]


def first_prompt(m: dict):
    """The product's first request, put together again without a model."""
    look = Fixed()
    examine(m, look)
    return look.prompts[0] if look.prompts else None


def claims(text: str) -> list[dict]:
    """What arm 2 named. There is one pair per merge; anything that names another one is no claim."""
    try:
        return [c for c in json.loads(text)["conflicts"] if sorted((c["first"], c["second"])) == [1, 2]]
    except (ValueError, KeyError, TypeError):
        return []


# ------------------------------------------------------------------------------------------ free dry run


def packages(repo: Path, tree: str) -> list[str]:
    names = {p for f in Git(repo).ls_tree(tree) if is_source(f)
             for p in [re.sub(r"^(src|lib)/", "", f).split("/")] if len(p) == 2 and p[1] == "__init__.py" for p in [p[0]]}  # fmt: skip
    single = {f[:-3] for f in Git(repo).ls_tree(tree) if is_source(f) and "/" not in f}
    return sorted(names or single)


class Scripted:
    """Answers with three tests: one that can only pass, one that must be refused, and one that must be accepted because
    it fails exactly on the merged state. The second request gets an empty answer."""

    def __init__(self, repo: Path, m: dict):
        self.prompts, git = [], Git(repo)
        both, base = git.ls_tree(m["merged_tree"]), git.ls_tree(m["base"])
        changed = [f for f in both if both[f] != base.get(f)]
        head = "import hashlib, os\n"
        same = f"WANT = {({f: both[f] for f in changed})!r}\n"
        blob = "def blob(p):\n    d = open(p, 'rb').read() if os.path.isfile(p) else b''\n    return hashlib.sha1(b'blob %d\\0' % len(d) + d).hexdigest()\n"
        found, own = packages(repo, m["merged_tree"]), re.sub(r"\W", "", m["project"]).lower()
        found = [p for p in found if p.replace("_", "").lower() == own] or found
        imports = "".join(f"import {p}\n" for p in found)
        self.tests = [(imports + "def test_1():\n    pass\n", "imports the package"), ("def test_1():\n    assert False\n", "always fails"),
                      (head + same + blob + "def test_1():\n    assert any(blob(p) != s for p, s in WANT.items())\n", "knows the merged state")]

    def complete(self, prompt):
        self.prompts.append(prompt)
        tests = [{"first": 1, "second": 2, "reason": why, "code": code} for code, why in self.tests] if len(self.prompts) == 1 else []
        return Reply(json.dumps({"tests": tests, "addressed_to_you": []}), Usage(prompt.size, 0))


SIZE = re.compile(r"does not fit|no room left|longer than|a long file")


def coverage(report, prompts: list) -> str:
    """How much of the material the prompt holds. Existing tests are always left out and do not count here."""
    if not prompts:
        return "not asked"
    lost = [o.path for o in report.omitted if "does not fit" in o.why]
    if any(p.endswith(".py") and "tests" not in p.split("/") and not p.split("/")[-1].startswith("test_") for p in lost):
        return "a source patch left out"
    if lost:
        return "a patch to another file left out"
    if any(SIZE.search(o.why) or o.why.startswith("neither changed") for o in report.omitted):
        return "all patches, part of the program"
    return "everything"


def relevant(report) -> int:
    """Python files that a side changed or that use a changed file, and that are left out for their size."""
    return sum(o.path.endswith(".py") and bool(re.search(r"no room left|longer than", o.why)) for o in report.omitted)


def dry(first: int) -> None:
    digest, rows = from_copy(), []
    seen: set[str] = set()
    for m in json.loads((OUT / "sample.json").read_text())["merges"]:
        if first and (len(seen) >= first or m["project"] in seen):
            continue
        seen.add(m["project"])
        scripted, start = Scripted(place(m)[0], m), time.monotonic()
        report = examine(m, scripted)
        p = scripted.prompts[0] if scripted.prompts else None
        why = {d.reason: d.why for d in report.dropped}
        other = Fixed(json.dumps({"conflicts": [{"first": 1, "second": 2, "reason": "r", "use": "u", "correct": "c", "given": "g"}], "addressed_to_you": []}))
        rec = Recorder(other, Ledger(OUT.parent.parent.parent / ".cache" / "realmerges" / "w5-dry-ledger.json"), "dry")
        second, again = arm_asked([1, 2], p, rec), first_prompt(m)
        rows.append({"project": m["project"], "sha": m["sha"], "status": report.status, "coverage": coverage(report, scripted.prompts),
                     "chars": len(p.system + p.stable + p.text) if p else 0, "worst_usd": worst_case(MODEL, p.size, p.max_tokens) if p else 0,
                     "stable": len(p.stable) if p else 0, "requests": len(scripted.prompts), "imports": why.get("imports the package", "accepted?"),
                     "always_fails": why.get("always fails", "accepted?"), "merged_state": [w.reason for w in report.witnesses], "notes": report.notes,
                     "arm_2": second["status"], "arm_2_claims": sum(len(claims(c["text"])) for c in rec.calls),
                     "same_material": bool(p) and bool(again) and material(p) == material(other.prompts[0]) == material(again), "relevant_left_out": relevant(report),
                     "omitted": [f"{o.path}: {o.why}" for o in report.omitted if o.why != "an existing test"][:400],
                     "seconds": round(time.monotonic() - start, 1)})  # fmt: skip
        r = rows[-1]
        print(m["project"], m["sha"][:8], r["status"], r["coverage"], r["chars"], "|", r["imports"], "|", r["merged_state"], r["seconds"], flush=True)
    (OUT / ("dry-first.json" if first else "dry.json")).write_text(json.dumps({"source": digest, "rows": rows}, indent=1) + "\n")


# ------------------------------------------------------------------------------------------ the paid run


def finished(calls: list[dict]) -> bool:
    """Nothing was sent for a reason in the material, or the provider answered. Only unanswered requests are repeated."""
    return not calls or any("usage" in c for c in calls)


def run() -> None:
    from helix.bench.agent import client

    from_copy()
    if not MARK.exists():
        MARK.write_text(json.dumps({"spent_before": Ledger(LEDGER).spent(), "cap": CAP}) + "\n")
    api = AnthropicProvider(MODEL, EFFORT, client=client())
    ask(json.loads((OUT / "sample.json").read_text())["merges"], lambda *_: api,
        Ledger(LEDGER, min(json.loads(MARK.read_text())["spent_before"] + CAP, STOP)), RESULTS)  # fmt: skip


def ask(sample: list[dict], providers, ledger: Ledger, path: Path, study: str = "w5") -> None:
    """Both arms, merge by merge. A merge is begun only if the worst case of all its requests fits, so that a stop hits both alike."""
    past = [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []
    done, digest = {(r["sha"], r["arm"]) for r in past if r["finished"]}, json.loads(VERSION.read_text())["source"]
    for m in sample:
        todo = [arm for arm in ("witness", "asked") if (m["sha"], arm) not in done]
        if not todo:
            continue
        most = worst_case(MODEL, 99_000 - 2000, 16_000)  # the longest prompt below the price step; one repair in arm 1
        if ledger.left() < (2 * ("witness" in todo) + ("asked" in todo)) * most:
            raise SystemExit("the cap of the study is reached; the rest of the sample was not examined, in either arm")
        prompt = None
        for arm in todo:
            rec = Recorder(providers(m, arm), ledger, f"{study}:{arm}:{m['project']}")
            if arm == "witness":
                report = examine(m, rec)
                prompt = rec.prompts[0] if rec.prompts else None
                got = {"status": report.status, "coverage": coverage(report, rec.calls), "relevant_left_out": relevant(report), "report": report.model_dump(mode="json")}
            else:
                got = arm_asked([1, 2], prompt or first_prompt(m), rec)
                got = {"status": got["status"], "claims": [c for x in rec.calls for c in claims(x.get("text", ""))]}
            if any("refused" in c for c in rec.calls):
                raise SystemExit("the ledger refused a request; the rest of the sample was not examined")
            row = {"project": m["project"], "sha": m["sha"], "arm": arm, "source": digest, "date": time.strftime("%Y-%m-%dT%H:%M:%S"),
                   "finished": finished(rec.calls), "material": material(rec.prompts[0]) if rec.prompts else "", "requests": rec.calls, **got}  # fmt: skip
            with path.open("a") as f:
                f.write(json.dumps(row) + "\n")
            n = len(got["report"]["witnesses"]) if arm == "witness" else len(got["claims"])
            print(f"{m['project']} {m['sha'][:16]} {arm} {got['status']} {n} requests {len(rec.calls)} spent {ledger.spent():.4f}", flush=True)


# ------------------------------------------------------------------------------------------ for the readers


def functions(source: bytes | None) -> dict[str, str]:
    """Qualified name -> syntax tree, for functions and classes. Bodies of nested definitions count for the outer one too."""
    out: dict[str, str] = {}

    def walk(node: ast.AST, prefix: str) -> None:
        for n in ast.iter_child_nodes(node):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = prefix + n.name
                out[name] = out.get(name, "") + ast.dump(n)
                walk(n, name + ".")
            else:
                walk(n, prefix)

    try:
        tree = ast.parse(source or b"")
    except (SyntaxError, ValueError, RecursionError):
        return {}
    walk(tree, "")
    rest = [ast.dump(n) for n in tree.body if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
    out["(module level)"] = "\n".join(rest)
    return out


def touched(git: Git, old: str, new: str, paths: set[str] | None = None) -> dict[str, set[str]]:
    """path -> functions whose syntax differs between two commits. A class is named only if none of its members differs."""
    before, after, out = git.ls_tree(old), git.ls_tree(new), {}
    names = [p for p in {*before, *after} if p.endswith(".py") and before.get(p) != after.get(p) and (paths is None or p in paths)]
    blobs = git.read_blobs([s for p in names for s in (before.get(p), after.get(p)) if s])
    for p in names:
        x, y = functions(blobs.get(before.get(p, ""))), functions(blobs.get(after.get(p, "")))
        diff = {n for n in {*x, *y} if x.get(n) != y.get(n)}
        out[p] = {n for n in diff if not any(o.startswith(n + ".") for o in diff)}
    return {p: v for p, v in out.items() if v}


def later(git: Git, m: dict, limit: int = 40) -> tuple[list[dict], int]:
    """Commits after the merge, oldest first, that change a function which either side had changed; and how many there are.
    The merge commit itself comes first if its author changed what Git had produced."""
    wanted: dict[str, set[str]] = {}
    for side in "ab":
        for p, names in touched(git, m["base"], m[side]).items():
            wanted.setdefault(p, set()).update(names)
    wanted = {p: v for p, v in wanted.items() if is_source(p)}
    out = []
    edit = git.run("diff", "--no-ext-diff", "--no-textconv", m["merged_tree"], m["sha"] + "^{tree}", "--", "*.py")
    if edit.strip():
        out.append({"sha": m["sha"], "subject": "(changes made in the merge commit itself)", "functions": [], "patch": edit[:20_000]})
    log = git.run("log", "--reverse", "--no-merges", "--format=%H", f"{m['sha']}..HEAD", "--", *wanted) if wanted else ""
    total = 0
    for sha in log.split():
        hit = {p: wanted[p] & names for p, names in touched(git, sha + "^", sha, set(wanted)).items()}
        hit = {p: v for p, v in hit.items() if v}
        if hit:
            total += 1
            if total <= limit:
                out.append({"sha": sha, "subject": git.run("log", "-1", "--format=%cs %s", sha).strip(), "functions": sorted(f"{p}::{n}" for p, v in hit.items() for n in v),
                            "patch": git.run("show", "--no-ext-diff", "--no-textconv", "--format=", sha, "--", *hit)[:12_000]})  # fmt: skip
    return out, total


def bare(code: str) -> str:
    """A test without comments, docstrings and messages of assertions: there the model gives its reasons."""
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError):
        return code
    for n in ast.walk(tree):
        if isinstance(n, ast.Assert):
            n.msg = None
        if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and ast.get_docstring(n, clean=False) is not None:
            n.body = n.body[1:] or [ast.Pass()]
    return ast.unparse(tree)


HEAD = """Two people changed this project independently, and Git merged their changes without a textual conflict. The question for each \
scenario below: does it show a real defect of the merged program that neither change has alone? A scenario is a use of the program with the result \
that is claimed to be correct, as a test or in words. Judge each one for itself, from the code; "change 1" is A and "change 2" is B. Nobody has checked the \
scenarios, and any number of them may be wrong."""


def sheet(number: str, m: dict, git: Git, scenarios: list[str]) -> str:
    """The scenarios, both patches, the later commits. Not who named them, not the model's reason, not the outcomes and no opinion."""
    history, total = later(git, m)
    lines = [f"# {number}", "", HEAD, "", f"Project {m['project']}, <{git.run('config', 'remote.origin.url').strip()}>. Base `{m['base']}`, change A `{m['a']}`, "
             f"change B `{m['b']}`.", ""]  # fmt: skip
    for k, text in enumerate(scenarios, 1):
        lines += [f"## Scenario {number}.{k}", "", text.rstrip(), ""]
    for side in "ab":
        c = change(git, m, side)
        patch = git.run("diff", "--no-ext-diff", "--no-textconv", m["base"], m[side])
        cut = f"\n[cut: {len(patch)} characters in all; `git diff {m['base'][:12]} {m[side][:12]}`]" if len(patch) > 60_000 else ""
        lines += [f"## Change {side.upper()}", "", c.title, "", c.task, "", "````diff", patch[:60_000] + cut, "````", ""]
    lines += ["## Later commits that change a function which A or B had changed", "",
              f"{total} commit(s) up to the end of the history we have" + (", the first 40 are shown." if total > 40 else "."), ""]  # fmt: skip
    for h in history:
        lines += [f"### {h['sha'][:12]} {h['subject']}", "", ", ".join(h["functions"]), "", "````diff", h["patch"].rstrip(), "````", ""]
    return "\n".join(lines)


def aftermath(repo: Path, python: str, m: dict, w: dict) -> dict:
    """The accepted test on further states, twice each: free, mechanical, and kept from the readers."""
    trees, config = Trees(repo), WitnessConfig(enabled=True)
    try:
        bench = rules.Bench(trees, Sandbox.select(config.limits, require_isolation=True), repo, python)
        states = {"base": m["base"], "recorded_merge": m["sha"], "latest": Git(repo).head()}
        out = {k: {n: o.state for n, (o, _) in bench.run(c, w["test"], w["failing"]).items()} for k, c in states.items()}
        bare = unguard(w["test"])
        out["guards_removed"], out["guards_left"] = bare.removed, bare.left
        if bare.removed:
            both = trees.commit(m["merged_tree"], m["a"], m["b"])
            got = {"both": bench.run(both, bare.code, w["failing"]), **{s: bench.run(m[s], bare.code, w["failing"], both) for s in "ab"}}
            out["without_guards"] = {n: rules.verdict(got["both"][n], [got["a"][n], got["b"][n]]) or "still a witness" for n in w["failing"]}
        return out
    finally:
        trees.close()


def scenarios(rows: list[dict]) -> list[dict]:
    """Everything that either arm named for one merge. A test that was sent back counts in its last version; if the model withdrew
    all of them, the first versions are shown, because the pair was named."""
    out = []
    for r in rows:
        if r["arm"] == "asked":
            out += [{"arm": "asked", "kind": "claim", "text": f"Use: {c['use'].strip()}\n\nCorrect result: {c['correct'].strip()}", "claim": c} for c in r["claims"]]
            continue
        out += [{"arm": "witness", "kind": "accepted", "test": w["test"], "witness": w} for w in r["report"]["witnesses"]]
        lost = [d for d in r["report"]["dropped"] if d["pair"]]
        last = [d for d in lost if not d["why"].startswith("sent back once")]
        answered = sum("usage" in c for c in r["requests"]) > 1
        shown = last if answered else lost
        kind = "rejected"
        if not shown and not r["report"]["witnesses"]:
            shown, kind = lost, "withdrawn"
        out += [{"arm": "witness", "kind": kind, "test": d["test"], "why": d["why"], "reason": d["reason"]} for d in shown]
    for x in out:
        if "test" in x:
            x["text"] = f"```python\n{bare(x['test'])}\n```"
    return out


def sheets() -> None:
    from_copy()
    rows = [r for r in map(json.loads, RESULTS.read_text().splitlines()) if r["finished"]]
    found = []
    for m in json.loads((OUT / "sample.json").read_text())["merges"]:
        if named := scenarios([r for r in rows if r["sha"] == m["sha"]]):
            found.append((m, named))
    random.Random(0).shuffle(found)
    write_sheets(OUT / "reading", found)


def write_sheets(top: Path, found: list[tuple[dict, list[dict]]]) -> None:
    (top / "sheets").mkdir(parents=True, exist_ok=True)
    key, rng = {}, random.Random(1)
    for i, (m, named) in enumerate(found, 1):
        repo, python = place(m)
        name = f"W{i:02}"
        named = rng.sample(named, len(named))
        (top / "sheets" / f"{name}.md").write_text(sheet(name, m, Git(repo), [x["text"] for x in named]))
        for k, x in enumerate(named, 1):
            more = aftermath(repo, python, m, x["witness"]) if x["kind"] == "accepted" else {}
            key[f"{name}.{k}"] = {"project": m["project"], "sha": m["sha"], **{a: b for a, b in x.items() if a != "text"}, **more}
    (top / "key.json").write_text(json.dumps(key, indent=1) + "\n")
    (top / "labels-template.csv").write_text("scenario,label (real defect | deliberate change | wrong test | cannot tell),repaired by commit,why\n" + "".join(f"{n},,,\n" for n in key))
    print(f"{len(found)} sheet(s) with {len(key)} scenario(s) in {top}")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("what", choices=["freeze", "dry", "run", "sheets"])
    p.add_argument("--first", type=int, default=0, help="dry: only the first merge of this many projects")
    p.add_argument("--paid", action="store_true")
    args = p.parse_args()
    if args.what == "run" and not args.paid:
        p.error("this costs money; add --paid")
    {"freeze": freeze, "dry": lambda: dry(args.first), "run": run, "sheets": sheets}[args.what]()


if __name__ == "__main__":
    main()
