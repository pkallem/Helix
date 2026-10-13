"""Run builds and tests in one checked-out box and turn the results into ``TestOutcome`` records."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import sys
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from pathlib import Path

import yaml

from ..core.models import RunResult, TestOutcome
from .calls import Calls
from .coverage import Recorded
from .interactions import Watch
from .sandbox import Sandbox, SandboxResult, read_untrusted, tool_grants

INJECT = Path(__file__).resolve().parent / "_inject"
CHECK_PREFIX = "test_helix_check_"
FAILED = ("failed", "error", "timeout")
_RANK = {"skipped": 0, "passed": 1, "failed": 2, "error": 3, "timeout": 4}


@dataclass(frozen=True)
class Settings:
    """The ``verify`` section of .helix.yml. It comes from the repository, so it can only name
    commands (which run inside the sandbox) and source roots. It cannot loosen isolation or limits.

    verify:
      command: [npx, vitest, run, --reporter=junit, "--outputFile={junit}", "{tests}"]
      build: npm run build
      python_path: [backend]
    ``{tests}`` becomes the selected test files (nothing means all) and ``{junit}`` a report path. Without
    ``{junit}`` the command counts as one test that passes when it exits with 0.
    """

    command: tuple[str, ...] = ()
    build: tuple[str, ...] = ()
    python_path: tuple[str, ...] = ()

    @classmethod
    def parse(cls, raw: bytes) -> Settings:
        if len(raw) > 65536:
            raise ValueError(".helix.yml is larger than 64 KB")
        try:
            data = yaml.safe_load(raw) or {}
        except (yaml.YAMLError, UnicodeDecodeError, RecursionError) as e:
            raise ValueError(f".helix.yml is not valid YAML: {e}") from None
        section = data.get("verify") if isinstance(data, dict) else None
        if section is None:
            return cls()
        if not isinstance(section, dict):
            raise ValueError("verify in .helix.yml must be a mapping")

        def words(key: str, split: bool) -> tuple[str, ...]:
            v = section.get(key) or []
            v = (shlex.split(v) if split else [v]) if isinstance(v, str) else v
            if not isinstance(v, list) or not all(isinstance(x, str) and "\0" not in x for x in v):
                raise ValueError(f"verify.{key} in .helix.yml must be a string or a list of strings")
            return tuple(v)

        paths = words("python_path", False)
        if any(p.startswith("/") or ".." in p.split("/") for p in paths):
            raise ValueError("verify.python_path must stay inside the repository")
        return cls(words("command", True), words("build", True), paths)


@dataclass
class Plan:
    """What to run. ``None`` means everything, an empty list means nothing."""

    python: list[str] | None = field(default_factory=list)  # node ids, files or directories
    other: list[str] | None = field(default_factory=list)  # test files for the configured command
    checks: dict[str, str] = field(default_factory=dict)  # file name -> pytest source
    build: bool = False
    trace: bool = False
    collect_only: bool = False
    cover: bool = False  # record which functions each test executes
    calls: bool = False  # with ``cover``: also who calls whom; see ``calls``
    added: bool = False  # ``python`` lists files that pytest did not reach; leave out what the repository excludes
    timeout: float | None = None
    watch: list[Watch] = field(default_factory=list)  # suspected interactions to look for; needs ``cover``


@dataclass
class Variant:
    result: RunResult
    status: dict[str, str] = field(default_factory=dict)
    crashed: bool = False  # the test process ended without a report
    collected: list[str] = field(default_factory=list)
    edges: list[tuple[str, str]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    cover: Recorded | None = None
    calls: Calls | None = None
    timed_out: bool = False
    pairs: list[dict] = field(default_factory=list)  # raw records about ``Plan.watch``
    facts: dict[str, list] = field(default_factory=dict)  # pytest's own settings, and files it excludes

    def of(self, test: str) -> str | None:
        """Status of a test here. A module that failed to load takes all of its tests with it, and so
        does a run that crashed before its first test."""
        if test in self.status:
            return self.status[test]
        parent = self.status.get(test.split("::")[0])
        if parent in FAILED:
            return parent
        return "error" if self.crashed and not self.status else None


def is_python_test(test: str) -> bool:
    path = test.split("::")[0]
    return path.endswith(".py") or "." not in path.rsplit("/", 1)[-1]


class Runner:
    def __init__(self, root: Path, sandbox: Sandbox, settings: Settings, python: str | None = None):
        self.root, self.sandbox, self.settings = root, sandbox, settings
        self.python = python or self._interpreter()

    def _interpreter(self) -> str:
        """The repository's own virtualenv if it has pytest, else ours. Decided without running it."""
        for name in (".venv", "venv"):
            env = self.root / name
            real = (env / "pyvenv.cfg").is_file() and not env.is_symlink() and (env / "bin/python").exists()
            if real and any(env.glob("lib/python*/site-packages/pytest/__init__.py")):
                return str(env / "bin/python")
        return sys.executable

    def run(self, box: Path, label: str, plan: Plan, files: dict[str, str]) -> Variant:
        """``files`` lists what this tree contains, so tests that only another variant has are not asked for.

        ``RunResult.ok`` means that something was executed and nothing failed. It is False when no test ran
        (none selected in this tree, or all skipped), and ``log_tail`` then starts with "no tests ran". A run
        whose only outcome is a passing build is ok, and ``log_tail`` says that only the build was checked.
        So "not ok" is not the same as "failed": verdicts are derived from the outcomes, never from ``ok``.
        """
        v = Variant(RunResult(label=label, ok=True, sandbox=self.sandbox.describe()))
        modules = box / "tree/node_modules"
        source = self.root / "node_modules"
        if source.is_dir() and not source.is_symlink() and not modules.exists() and not modules.is_symlink():
            modules.symlink_to(source)
        if plan.build and self.settings.build:
            self._command(v, box, self.settings.build, "build", None, plan.timeout)
        self._pytest(v, box, plan, files)
        if self.settings.command and not plan.collect_only and (plan.other is None or plan.other):
            present = None if plan.other is None else [t for t in plan.other if t.split("::")[0] in files]
            if present is None or present:
                self._command(v, box, self.settings.command, "command", present, plan.timeout)
        v.status = {}
        for o in v.result.outcomes:
            if _RANK[o.outcome] >= _RANK.get(v.status.get(o.node_id, ""), -1):
                v.status[o.node_id] = o.outcome
        ran = {t for t, s in v.status.items() if s != "skipped"}
        v.result.ok = bool(ran) and not v.crashed and not any(s in FAILED for s in v.status.values())
        if not v.crashed and not any(not t.startswith("build:") for t in ran):
            said = "no tests ran"
            if v.status.keys() - ran:
                said += f"; {len(v.status.keys() - ran)} skipped"
            if ran:
                said += "; only the build was checked"
            v.result.log_tail = f"{said}\n{v.result.log_tail}".strip()
        return v

    def _finish(self, v: Variant, r: SandboxResult) -> None:
        v.result.seconds = round(v.result.seconds + r.seconds, 3)
        v.result.log_tail = (v.result.log_tail + r.output)[-4000:]
        v.timed_out |= r.timed_out
        if r.killed:
            v.notes.append(f"{v.result.label}: stopped, {r.killed}")

    def _command(self, v: Variant, box: Path, argv: tuple[str, ...], kind: str, tests: list[str] | None,
                 timeout: float | None = None) -> None:  # fmt: skip
        report = box / "tmp" / f"rg-{kind}.xml"
        full: list[str] = []
        for a in argv:
            if a == "{tests}":
                full += [f"./{t}" if t.startswith("-") else t for t in tests or []]
            else:
                full.append(a.replace("{junit}", str(report)))
        node = shutil.which("node")
        tool = shutil.which(full[0]) or full[0]
        reads = [g for t in (tool, node) if t and os.path.isabs(t) for g in tool_grants(t)]
        source = self.root / "node_modules"
        if source.is_dir() and not source.is_symlink():
            reads.append(source.resolve())
        bins = [os.path.dirname(t) for t in (tool, node) if t and os.path.isabs(t)]
        path = os.pathsep.join(dict.fromkeys([*bins, "/usr/bin", "/bin"]))
        r = self.sandbox.run(full, box, reads=reads, env={"PATH": path, "CI": "1"}, timeout=timeout)
        self._finish(v, r)
        outcomes = None
        if any("{junit}" in a for a in argv):
            outcomes = parse_junit(read_untrusted(report), box / "tree")
            if outcomes is None:
                v.notes.append(f"{v.result.label}: {kind} wrote no usable JUnit report")
        failed = r.returncode != 0
        if not outcomes or (failed and not any(o.outcome in FAILED for o in outcomes)):
            state = "timeout" if r.timed_out else "failed" if failed else "passed"
            outcomes = [*(outcomes or []), TestOutcome(node_id=f"{kind}:{shlex.join(argv)}", outcome=state,
                                                      seconds=r.seconds, message=r.output[-1000:] if failed else "")]  # fmt: skip
        v.result.outcomes += outcomes

    def _pytest(self, v: Variant, box: Path, plan: Plan, files: dict[str, str]) -> None:
        tree, tmp = box / "tree", box / "tmp"
        select = plan.python
        if select is not None:
            wanted = dict.fromkeys(t.split("::")[0].rstrip("/") for t in select)
            targets = [t for t in wanted if t in files or any(f.startswith(t + "/") for f in files)]
        else:
            targets = []
        if not plan.checks and not targets and (select is not None or not any(f.endswith(".py") for f in files)):
            return
        extra = []
        for name, source in plan.checks.items():
            # O_EXCL: the tree may contain a link with this name.
            fd = os.open(tree / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(source)
            extra.append(name)
        if select is not None and not targets:
            targets, extra = extra, []
        progress, report, trace = tmp / "rg-progress", tmp / "rg-junit.xml", tmp / "rg-trace"
        calls = tmp / "rg-calls" if plan.calls and plan.cover and not plan.trace else None
        names = list(plan.checks) if select is not None else []
        data = {"root": str(tree), "extra": extra, "added": plan.added, "progress": str(progress), "trace": str(trace) if plan.trace else "",
                "cover": plan.cover and not plan.trace, "calls": str(calls or ""), "watch": [asdict(w) for w in plan.watch],
                "select": None if select is None else [*select, *names]}  # fmt: skip
        (tmp / "rg-plan.json").write_text(json.dumps(data))
        roots = [str(INJECT), *(str(tree / p) for p in self.settings.python_path)]
        roots += [str(tree / "src")] if any(f.startswith("src/") for f in files) else []
        env = {"PYTHONPATH": os.pathsep.join([*roots, str(tree)]), "HELIX_PLAN": str(tmp / "rg-plan.json")}
        argv = [self.python, "-m", "pytest", "-p", "helix_probe", "-p", "no:cacheprovider", f"--rootdir={tree}",
                f"--junitxml={report}", "-o", "junit_family=xunit1", "--maxfail=0", "--tb=short", "-q",
                "--continue-on-collection-errors"]  # fmt: skip
        argv += ["--collect-only"] if plan.collect_only else []
        argv += [f"./{t}" if t.startswith("-") else t for t in targets]
        r = self.sandbox.run(argv, box, reads=[*tool_grants(self.python), INJECT], env=env, timeout=plan.timeout)
        self._finish(v, r)

        records = []
        for line in (read_untrusted(progress) or b"").splitlines():
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict):
                records.append(record)
        for rec in records:
            if isinstance(rec.get("collected"), list):
                v.collected = [str(x) for x in rec["collected"]]
            if isinstance(rec.get("facts"), dict):
                v.facts |= {k: x for k, x in rec["facts"].items() if isinstance(x, list)}
        if plan.collect_only:
            return
        if plan.cover:
            v.pairs = [r for r in records if r.keys() & {"pairs", "located", "executable"}]
            v.cover = Recorded.read(records)
            v.cover.tests = {t: s for t, s in v.cover.tests.items() if t.split("::")[0] not in plan.checks}
        if calls:
            v.calls = Calls.read(read_untrusted(calls), files)
        outcomes = parse_junit(read_untrusted(report), tree, [*files, *plan.checks], self.settings.python_path)
        if outcomes is None:
            v.crashed = True
            done = {str(x["done"]): x for x in records if "done" in x}
            outcomes = [TestOutcome(node_id=t, outcome=str(x.get("outcome")), seconds=float(x.get("seconds") or 0))
                        for t, x in done.items() if x.get("outcome") in _RANK]  # fmt: skip
            running = [str(x["start"]) for x in records if "start" in x]
            if running and running[-1] not in done:
                why = r.killed or f"the test process ended with status {r.returncode}"
                state = "timeout" if r.timed_out else "error"
                outcomes.append(TestOutcome(node_id=running[-1], outcome=state, message=why))
        v.result.outcomes += outcomes
        if plan.trace:
            try:
                pairs = json.loads(read_untrusted(trace) or b"[]")
                v.edges = [(str(a), str(b)) for a, b in pairs]
            except (ValueError, TypeError):
                v.notes.append(f"{v.result.label}: the trace was unreadable")


def parse_junit(data: bytes | None, tree: Path, files: list[str] | None = None,
                roots: tuple[str, ...] = ()) -> list[TestOutcome] | None:  # fmt: skip
    """None when there is no usable report. With ``files``, names are mapped back to pytest node ids."""
    if not data or b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        return None
    try:
        top = ET.fromstring(data)
    except (ET.ParseError, ValueError):
        return None
    dotted = {p[:-3].replace("/", "."): p for p in files or [] if p.endswith(".py")}
    out: list[TestOutcome] = []

    def relative(text: str) -> str:
        return text.replace(str(tree) + "/", "")

    def python_id(case: ET.Element) -> str:
        cls, name = case.get("classname", ""), case.get("name", "")
        whole = f"{cls}.{name}" if cls else name
        if whole in dotted and case.find("error") is not None:
            return dotted[whole]  # the module itself failed to load
        parts = cls.split(".")
        for n in range(len(parts), 0, -1):
            path = dotted.get(".".join(parts[:n]))
            if path:
                return "::".join([path, *parts[n:], name])
        return dotted.get(name) or f"{cls}::{name}".strip(":")

    def walk(el: ET.Element, suites: tuple[str, ...]) -> None:
        for child in el:
            if child.tag == "testsuite":
                walk(child, (*suites, relative(child.get("name", ""))))
            elif child.tag == "testcase":
                state, message = "passed", ""
                for tag, outcome in (("skipped", "skipped"), ("failure", "failed"), ("error", "error")):
                    found = child.find(tag)
                    if found is not None:
                        state = outcome
                        message = ((found.get("message") or "") + "\n" + (found.text or "")).strip()[:2000]
                if files is not None:
                    node_id = python_id(child)
                else:
                    label = relative(child.get("file") or "")
                    node_id = "::".join(dict.fromkeys(x for x in (label, *suites, relative(child.get("name", ""))) if x))
                try:
                    seconds = float(child.get("time") or 0)
                except ValueError:
                    seconds = 0.0
                out.append(TestOutcome(node_id=node_id, outcome=state, seconds=seconds, message=message))

    walk(top, ())
    return out
