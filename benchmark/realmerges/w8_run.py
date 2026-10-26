"""W8, stage 2: runs the tests of the recorded merge on Git's merge and on both parents.

Rules: docs/RESEARCH_AGENDA.md, W8, and research/realmerges.md, section 6.2. Project code runs only in the sandbox, without network.

    python -m realmerges.w8_run control            controls on known cases
    python -m realmerges.w8_run go                 the candidates of stage 1, until the limit
"""

from __future__ import annotations

import ast
import configparser
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import date, timedelta
from pathlib import Path

from helix.core.gitio import Git, GitError
from helix.verify.sandbox import Sandbox
from helix.verify.trees import Trees

from . import projects, w7
from .common import CACHE, MIN_PASSING, MIN_TESTS, append, load
from .study import Suite
from .w8 import KEEP_FREE, free

TOP, LIMIT_SECONDS, RUNS, MOST_TESTS = CACHE / "w8", 8 * 3600, 3, 8
CHECK_SECONDS, SAME = 4 * 3600, "Git's merge equals a parent"
OLD_PYTHON = "2021-04-03"  # 180 days after Python 3.9, the oldest interpreter here
RELEASED = {"3.9": "2020-10-05", "3.10": "2021-10-04", "3.11": "2022-10-24", "3.12": "2023-10-02"}
START = "import sys; sys.path.insert(0, sys.argv.pop(1)); from pip._internal.cli.main import main; sys.exit(main())"


# ------------------------------------------------------------------------- environments


def interpreter(day: str) -> str:
    """The newest of our Pythons that was at least 180 days old, else the oldest."""
    old = [v for v, d in RELEASED.items() if date.fromisoformat(d) + timedelta(180) <= date.fromisoformat(day)]
    return old[-1] if old else "3.9"


def python(version: str) -> str:
    return f"/opt/homebrew/bin/python{version}"


def pip(version: str, args: list[str], timeout: float = 420) -> tuple[bool, str]:
    """pip from a directory of ours, under the bare interpreter: .pth files of installed wheels never run outside the sandbox."""
    own = TOP / ("pip-3.9" if version == "3.9" else "pip-only")
    env = {"PATH": "/usr/bin:/bin", "HOME": str(CACHE), "PIP_CONFIG_FILE": os.devnull, "PIP_CACHE_DIR": str(CACHE / "pip"), "PIP_DISABLE_PIP_VERSION_CHECK": "1", "PIP_NO_INPUT": "1"}
    try:
        p = subprocess.run([python(version), "-I", "-c", START, str(own), "install", "-q", "--only-binary=:all:", *args], env=env, cwd=CACHE, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, "pip timed out"
    return p.returncode == 0, p.stderr.decode(errors="replace")[-1500:]


class At:
    """A commit in the place of HEAD, for the functions that read a project's requirements."""

    def __init__(self, git: Git, sha: str):
        self.git, self.sha = git, sha

    def ls_tree(self, _):
        return self.git.ls_tree(self.sha)

    def show(self, _, path):
        return self.git.show(self.sha, path)


def runtime_requirements(repo: At) -> list[str]:
    """What the package itself needs, as far as it is written down as data."""
    files, found = set(repo.ls_tree("HEAD")), []
    py = projects._toml(repo, "pyproject.toml")
    found += [r for r in py.get("project", {}).get("dependencies", []) if isinstance(r, str)]
    found += [d for d in py.get("tool", {}).get("poetry", {}).get("dependencies", {}) if d != "python"]
    if "setup.cfg" in files:
        cfg = configparser.RawConfigParser(strict=False)
        try:
            cfg.read_string(repo.show("HEAD", "setup.cfg").decode(errors="replace"))
            found += cfg.get("options", "install_requires", fallback="").splitlines()
        except configparser.Error:
            pass
    if "setup.py" in files:
        try:
            tree = ast.parse(repo.show("HEAD", "setup.py"))
        except (SyntaxError, ValueError):
            tree = ast.Module([], [])
        names = {t.id: n.value for n in ast.walk(tree) if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)}
        for n in ast.walk(tree):
            if isinstance(n, ast.keyword) and n.arg in ("install_requires", "tests_require"):
                try:
                    got = ast.literal_eval(names.get(n.value.id, n.value) if isinstance(n.value, ast.Name) else n.value)
                except (ValueError, TypeError, SyntaxError):
                    continue
                found += [got] if isinstance(got, str) else [x for x in got if isinstance(x, str)]
    return list(dict.fromkeys(r.strip() for r in found if projects._name(r) and "://" not in r))


def dated_env(name: str, git: Git, sha: str, day: str) -> dict:
    """An environment with packages uploaded by ``day``. Like projects.build_env: wheels only, the released project itself is taken out."""
    version, until = interpreter(day), (date.fromisoformat(day) + timedelta(1)).isoformat() + "T00:00:00Z"
    repo, key = At(git, sha), f"{name}-{sha[:12]}-{day}"
    top = TOP / "envs" / key
    record = top / "record.json"
    if record.exists():
        return json.loads(record.read_text())
    shutil.rmtree(top, ignore_errors=True)
    top.mkdir(parents=True)
    subprocess.run([python(version), "-I", "-m", "venv", "--without-pip", str(top / "venv")], check=True, capture_output=True)
    site = next((top / "venv/lib").glob("python3*")) / "site-packages"
    exact = [r for r in [*runtime_requirements(repo), *projects.test_requirements(repo)] if projects._name(r) != projects._name(name)]
    names = list(dict.fromkeys(re.match(r"\s*[\w.-]+(\[[^\]]*\])?", r)[0].strip() + (";" + r.split(";", 1)[1] if ";" in r else "") for r in exact))
    limit, dropped = ["--uploaded-prior-to", until], []

    def attempt(reqs: list[str]) -> tuple[bool, str]:
        shutil.rmtree(site, ignore_errors=True)
        site.mkdir()
        return pip(version, [*limit, "--target", str(site), "pytest", "setuptools", *reqs])

    ok, log = attempt([name, *exact])
    if not ok:
        ok, log = attempt([name, *names])
    if not ok:
        keep = [r for r in [name, *names] if pip(version, [*limit, "--dry-run", "--target", str(top / "none"), r], 120)[0]]
        dropped = [r for r in [name, *names] if r not in keep]
        ok, log = attempt(keep)
        if not ok:
            dropped, (ok, log) = [name, *names], attempt([])
    if not ok:
        return {"error": log[-400:]}
    norm = lambda s: re.sub(r"[-_.]+", "-", s).lower()  # noqa: E731
    own = next((p.name[:-10].rsplit("-", 1)[1] for p in site.glob("*.dist-info") if norm(p.name[:-10].rsplit("-", 1)[0]) == norm(name)), None)
    out = {"python": str(top / "venv/bin/python"), "dropped": dropped, "versions": sorted(p.name[:-10] for p in site.glob("*.dist-info")), "day": day, "interpreter": version,
           "generated": projects._remove_own_code(name, own, site, repo) if own else {}}  # fmt: skip
    record.write_text(json.dumps(out))
    return out


# --------------------------------------------------------------------------------- runs


class Lab(w7.Lab):
    """The runs of W7 (tests of one commit on the program of another), in a given environment."""

    def __init__(self, name: str, repo: Path, env: dict, head: str):
        self.name, self.row, self.repo, self.env, self.git = name, {"head": head}, repo, env, Git(repo)
        self.trees = Trees(repo)
        self.suite = Suite(name, self.trees, env)
        self.sandbox, self.clear = Sandbox.select(w7.LIMITS, require_isolation=True), True
        self.path, self.seen = Path(os.devnull), {}
        self.executed, self.seconds, self._mixed = 0, 0.0, {}
        self._last, self._rewritten = ("", {}), {}


def ladder(m: dict) -> list[str]:
    """The days whose packages are tried in turn: today, the merge's day, and for merges older than our oldest Python a day that fits it."""
    return ["today", m["date"], *([OLD_PYTHON] if m["date"] < OLD_PYTHON else [])]


def share(out: dict) -> tuple[int, int]:
    states = [o["state"] for k, o in out.items() if "::" in k and not k.startswith("collect ")]
    return states.count("passes"), sum(s in ("passes", "fails", "inapplicable") for s in states)


def collected(out: dict) -> frozenset[str]:
    """Files such as ``tests.py`` at the top, which the usual rule does not take for test files: pytest found tests there, and the name says so."""
    return frozenset(p for p in {k.split("::")[0] for k in out if "::" in k and not k.startswith("collect ")} if re.search(r"(^|[/_])tests?\.py$", p) and not w7.is_test(p))


def on_side(lab: Lab, merge: str, side: str, tests: str, files: list[str], test: str, bad: list[str], attempt: int) -> dict:
    """The outcome on a parent; a file that the merge has and this parent lacks makes a test inapplicable (W8)."""
    got = dict(lab.state(side, tests, files, test, bad, attempt))
    path = got.get("no file")
    if got["state"] == "fails" and path and path in lab._all(merge) and path not in lab._all(side):
        got["state"] = "inapplicable"
    return got


def examine(lab: Lab, m: dict, at_r: dict) -> dict:
    """``m`` has the commits or trees ``recorded``, ``automatic``, ``a`` and ``b``. ``at_r`` is the first run on the recorded merge."""
    rec, auto = m["sha"], m["automatic"]
    good = {t for t, o in at_r.items() if o["state"] == "passes"}
    at_m = lab.run(lab.mixed(auto, rec), [])
    broken = at_m.get("(run)", {}).get("type", "")
    first = lambda t: at_m.get(t) or at_m.get("collect " + t.split("::")[0]) or {"state": "unclear", "type": "not collected"}  # noqa: E731
    bad = sorted(t for t in good if first(t)["state"] == "fails")
    row = {"pass on the recorded merge": len(good), "on the automatic merge": dict(Counter(first(t)["state"] for t in good)), "run ended early": broken, "found": []}
    functions: dict[str, str] = {}
    for t in bad:
        functions.setdefault(w7.function(t), t)
    row["functions that fail"] = len(functions)
    for t in list(functions.values())[:MOST_TESTS]:
        files, got = [t.split("::")[0]], {}
        for name, runner in (("recorded", lambda k: lab.state(rec, rec, files, t, [t], k)), ("automatic", lambda k: lab.state(auto, rec, files, t, [t], k)),
                             ("a", lambda k: on_side(lab, auto, m["a"], rec, files, t, [t], k)), ("b", lambda k: on_side(lab, auto, m["b"], rec, files, t, [t], k))):  # fmt: skip
            runs = [runner(k + 1) for k in range(RUNS)]
            same = len({(r["state"], w7.kind(r)) for r in runs}) == 1
            got[name] = {**runs[0], "state": runs[0]["state"] if same else "differs"}
        s = {k: v["state"] for k, v in got.items()}
        problems = []
        if s["recorded"] != "passes" or s["automatic"] != "fails":
            problems.append("not reproduced")
        if "passes" not in (s["a"], s["b"]):
            problems.append("passes on neither parent")
        if not {s["a"], s["b"]} <= {"passes", "inapplicable"}:
            problems.append("a parent fails" if "fails" in (s["a"], s["b"]) else "a parent is unclear")
        row["found"].append({"test": t, "confirmed": not problems, "problems": problems, "states": got})
    row["confirmed"] = any(x["confirmed"] for x in row["found"])
    return row


def investigate(name: str, repo: Path, m: dict, today: dict | None, days: list[str] | None = None) -> dict:
    """Takes the first environment in which the recorded merge's suite works, else the one with most passing tests."""
    row, best, tried = {"project": name, "sha": m["sha"], "date": m["date"]}, None, {}
    try:
        for day in days or ladder(m):
            env = today if day == "today" else dated_env(name, Git(repo), m["sha"], day)
            if not env or "error" in env:
                tried[day] = "no environment: " + (env or {}).get("error", "").strip()[-150:]
                continue
            lab = Lab(name, repo, env, m["sha"])
            out = lab.run(lab.mixed(m["sha"], m["sha"]), [])
            good, ran = share(out)
            lab.extra = collected(out)
            lab._last, lab._mixed = ("", {}), {}
            tried[day] = [good, ran, out.get("(run)", {}).get("type", "")]
            if not good:
                why = Counter(f"{o.get('type')}: {re.split(r'[(/]', o.get('message', '') if k != '(run)' else o.get('message', '').strip().splitlines()[-1:][0] if o.get('message', '').strip() else '')[0][:80]}" for k, o in out.items())
                tried[day] += [x for x, _ in why.most_common(1)]
            if best is None or good > best[0]:
                if best:
                    best[1].close()
                best = good, lab, out, day
            else:
                lab.close()
            if good >= MIN_TESTS and good >= MIN_PASSING * ran:
                break
        row["packages of"] = tried
        if not best or not best[0]:
            return {**row, "why": "no test passes on the recorded merge"}
        row |= {"used": best[3], "interpreter": best[1].env.get("interpreter", "3.12"), **examine(best[1], m, best[2])}
        return row
    finally:
        if best:
            best[1].close()
        for env in (TOP / "envs").glob(f"{name}-{m['sha'][:12]}-*"):
            shutil.rmtree(env, ignore_errors=True)


# ---------------------------------------------------------------------------- the study


def order(found: list[dict], ranks: dict[str, int]) -> list[dict]:
    """One merge of each project in turn, projects by rank, newest merges first."""
    by: dict[str, list[dict]] = {}
    for f in sorted(found, key=lambda f: (f["date"], f["sha"]), reverse=True):
        by.setdefault(f["project"], []).append(f)
    turns = [(k, ranks[n], f) for n, fs in by.items() for k, f in enumerate(fs)]
    return [f for _, _, f in sorted(turns, key=lambda t: t[:2])]


def today_env(name: str, version: str, git: Git) -> dict | None:
    env = projects.build_env(name, version, git)
    return None if "error" in env else env


def equal_parent(repo: Path, m: dict) -> str:
    """'a' or 'b' when Git's merge is that parent's tree. Then every test does the same on both, and nothing can be confirmed."""
    trees = projects.git("rev-parse", m["a"] + "^{tree}", m["b"] + "^{tree}", cwd=repo).split()
    return "ab"[trees.index(m["automatic"])] if m["automatic"] in trees else ""


def one(m: dict, project: dict, lock: threading.Lock) -> dict:
    name, start = m["project"], time.monotonic()
    row = {"project": name, "sha": m["sha"], "date": m["date"]}
    try:
        with lock:  # the clone and today's packages are shared by the merges of a project
            repo = projects.clone(name, project["url"], project["head"])
            with_tree(repo, m)
            same = equal_parent(repo, m)
            today = None if same else today_env(name, project["version"], Git(repo))
        row = {**row, "why": SAME, "parent": same} if same else investigate(name, repo, m, today)
    except Exception as e:  # recorded and counted
        row["why"] = f"error: {type(e).__name__}: {str(e)[:200]}"
    return {**row, "turn": m["turn"], "seconds": round(time.monotonic() - start, 1)}


def more(rows: list[dict], turn: int) -> bool:
    """Whether a merge of this turn may start: 8 hours in all, and after 4 hours with fewer than 2 confirmed merges outside Pygments only the turn that was open then."""
    used, confirmed = 0.0, 0
    for r in rows:  # in the order in which they ended
        used, confirmed = used + r["seconds"], confirmed + (r.get("confirmed", False) and r["project"] != "pygments")
        if used > CHECK_SECONDS and confirmed < 2:
            return used < LIMIT_SECONDS and turn <= r["turn"]
        if used > CHECK_SECONDS:
            break
    return sum(r["seconds"] for r in rows) < LIMIT_SECONDS


def go(workers: int = 3) -> None:
    rows = {r["project"]: r for r in load("w8/projects") if "drop" not in r}
    done, keep = {r["sha"] for r in load("w8/runs")}, {p["project"] for p in load("projects") if "head" in p and "drop" not in p}
    found = order([f for f in load("w8/differences") if f["project"] in rows], {n: r["rank"] for n, r in rows.items()})
    turns: Counter = Counter()
    for m in found:
        m["turn"] = turns[m["project"]]
        turns[m["project"]] += 1
    todo, locks = [m for m in found if m["sha"] not in done], {n: threading.Lock() for n in turns}
    left, waiting = Counter(m["project"] for m in todo), iter(todo)
    with ThreadPoolExecutor(workers) as pool:
        running: dict = {}
        while True:
            while len(running) < workers and (m := next(waiting, None)):
                if not more(load("w8/runs"), m["turn"]) or free() < KEEP_FREE + 0.8e9:
                    print("stopped: time, few cases, or disk", flush=True)
                    waiting = iter(())
                    break
                running[pool.submit(one, m, rows[m["project"]], locks[m["project"]])] = m
            if not running:
                break
            for r in wait(running, return_when=FIRST_COMPLETED).done:
                m, row = running.pop(r), r.result()
                append("w8/runs", row)
                name = m["project"]
                print(m["turn"], name, m["sha"][:10], m["date"], row["seconds"], row.get("why") or (row["used"], row["packages of"], "CONFIRMED" if row["confirmed"] else [(x["test"][:60], x["problems"]) for x in row["found"]]), flush=True)
                left[name] -= 1
                if name not in keep and not left[name]:
                    projects.forget(name)  # made by this study, and not needed any more


def with_tree(repo: Path, m: dict) -> dict:
    """Git's merge is made again in the clone, because stage 1 threw its objects away. Needed until the clone is deleted."""
    out = projects.git("merge-tree", "--write-tree", "--no-messages", m["a"], m["b"], cwd=repo).split()[0]
    if out != m["automatic"]:
        raise GitError("the automatic merge is not the one of stage 1")
    return m


# ----------------------------------------------------------------------------- controls


def control() -> None:
    """Known cases. (1) Pygments merges confirmed in R4, today's packages. (2) Tabulate 34dec68b, a real conflict that was repaired later, as if it had been
    repaired in the merge, with a made-up test: packages of the merge's day only. (3) Old Flask, whose suite does not start with today's packages."""
    today = {p["project"]: p for p in load("projects") if "head" in p}
    out = []

    def show(what: str, row: dict) -> None:
        out.append({"control": what, **row})
        print(what, json.dumps({k: v for k, v in row.items() if k != "found"}), [(x["test"], x["confirmed"], x["problems"], {k: (v["state"], v.get("type"), v.get("message", "")[:80]) for k, v in x["states"].items()}) for x in row.get("found", [])], flush=True)

    repo = projects.clone("pygments", today["pygments"]["url"])
    for short in ("c9389509", "2d639d54"):
        m = next(f for f in load("w8/differences") if f["sha"].startswith(short))
        show("pygments", investigate("pygments", repo, with_tree(repo, m), today_env("pygments", today["pygments"]["version"], Git(repo))))

    source = projects.clone("tabulate", today["tabulate"]["url"])
    with tempfile.TemporaryDirectory(dir=TOP) as t:
        projects.git("clone", "-q", "--bare", "--no-local", str(source), f"{t}/r")
        repo = Path(t) / "r"
        merge = projects.git("rev-parse", "34dec68b", cwd=repo).strip()
        show("tabulate", investigate("tabulate", repo, tabulate(repo, merge), None, [projects.git("log", "-1", "--format=%cs", merge, cwd=repo).strip()]))

    repo = projects.clone("flask", today["flask"]["url"])
    sha = projects.git("rev-list", "-n1", "--min-parents=2", "--before=2022-06-01T00:00:00Z", "HEAD", cwd=repo).strip()
    a, b = projects.git("rev-parse", sha + "^1", sha + "^2", cwd=repo).split()
    m = {"sha": sha, "date": projects.git("log", "-1", "--format=%cs", sha, cwd=repo).strip(), "a": a, "b": b}
    m["automatic"] = projects.git("merge-tree", "--write-tree", "--no-messages", a, b, cwd=repo).split()[0]
    show("flask", investigate("flask", repo, m, today_env("flask", today["flask"]["version"], Git(repo))))
    (w7.DATA / "w8" / "controls.json").write_text(json.dumps(out, indent=1))


def tabulate(repo: Path, merge: str) -> dict:
    """The merge as if its author had repaired it at once: the later repair's program files and one made-up test on top of Git's merge."""
    a, b = projects.git("rev-parse", merge + "^1", merge + "^2", cwd=repo).split()
    auto = projects.git("merge-tree", "--write-tree", "--no-messages", a, b, cwd=repo).split()[0]
    git, sources = Git(repo), {}
    code = next(p for p in ("tabulate/__init__.py", "tabulate.py") if p in git.ls_tree(auto))
    old = git.show(auto, code).decode()
    new = old.replace("_type(cell, numparse)(cell)", "str(_type(cell, numparse)(cell))")
    if old == new:
        raise ValueError("the line of the known repair is not there")
    sources[code] = new
    test = "test/test_textwrapper.py"
    sources[test] = git.show(auto, test).decode() + "\n\ndef test_header_like_a_boolean():\n    out = tabulate([[1]], headers=['True'], maxheadercolwidths=2)\n    assert 'Tr' in out and 'ue' in out\n"
    env = {"PATH": os.environ["PATH"], "HOME": str(CACHE), "GIT_DIR": str(repo), "GIT_INDEX_FILE": str(repo / "w8-index"), "GIT_CONFIG_GLOBAL": os.devnull,
           **{f"GIT_{who}_{what}": v for who in ("AUTHOR", "COMMITTER") for what, v in (("NAME", "x"), ("EMAIL", "x@localhost"))}}  # fmt: skip

    def run(*args: str, input: str = "") -> str:
        return subprocess.run(["git", *args], env=env, input=input.encode(), capture_output=True, check=True).stdout.decode().strip()

    run("read-tree", auto)
    for path, text in sources.items():
        run("update-index", "--cacheinfo", f"100644,{run('hash-object', '-w', '--stdin', input=text)},{path}")
    recorded = run("commit-tree", run("write-tree"), "-p", a, "-p", b, "-m", "x")
    return {"sha": recorded, "date": projects.git("log", "-1", "--format=%cs", merge, cwd=repo).strip(), "a": a, "b": b, "automatic": auto}


def main() -> None:
    (TOP / "envs").mkdir(parents=True, exist_ok=True)
    control() if sys.argv[1] == "control" else go()


if __name__ == "__main__":
    main()
