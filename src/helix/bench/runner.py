"""The benchmark's judge: runs pytest on a commit or directory and reads the outcomes.

It uses the project's sandbox (benchmark code and code written by models is untrusted) but none of the
verifier's logic, so that a mistake in the verifier cannot grade itself.
"""

from __future__ import annotations

import io
import shutil
import sys
import tarfile
import tempfile
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from ..genome.linker import is_test_path
from ..verify.sandbox import Sandbox, make_box, read_untrusted, tool_grants
from .cases import Case, git


@dataclass
class TestRun:
    __test__ = False
    ok: bool
    outcomes: dict[str, str] = field(default_factory=dict)  # test id -> passed | failed | skipped
    seconds: float = 0.0
    tail: str = ""

    @property
    def failed(self) -> list[str]:
        return sorted(k for k, v in self.outcomes.items() if v == "failed")


@lru_cache(1)
def sandbox() -> Sandbox:
    return Sandbox.select(require_isolation=True)


def _outcomes(xml: bytes) -> dict[str, str]:
    out: dict[str, str] = {}
    for tc in ET.fromstring(xml).iter("testcase"):
        name, tags = f"{tc.get('classname', '')}::{tc.get('name', '')}", {c.tag for c in tc}
        state = "failed" if tags & {"failure", "error"} else "skipped" if "skipped" in tags else "passed"
        if out.get(name) != "failed":  # subtests repeat the name of their test
            out[name] = state
    return out


def pytest_in(box: Path, targets: list[str] | None = None, timeout: float = 180, python: str = sys.executable) -> TestRun:
    report = box / "tmp" / "report.xml"
    report.unlink(missing_ok=True)
    r = sandbox().run([python, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--tb=short", f"--junitxml={report}",
                       f"--basetemp={box / 'tmp' / 'pytest'}", *(targets or [])],
                      box, reads=tool_grants(python), timeout=timeout)
    try:
        outcomes = _outcomes(read_untrusted(report) or b"")
    except ET.ParseError:
        outcomes = {}
    return TestRun(r.returncode == 0 and bool(outcomes), outcomes, r.seconds, r.killed or r.output[-6000:])


def suite(repo: Path, base: str, commit: str) -> TestRun:
    """A plain run of the tests, and then the test files changed since ``base`` that it did not collect.

    A repository may limit what a plain run collects. The verifier names new test files in any case, so
    whatever is compared with it has to run them too.
    """
    new = [f for f in git(repo, "diff", "--name-only", "--diff-filter=AMR", base, commit).stdout.decode().splitlines()
           if is_test_path(f) and f.endswith(".py") and not f.endswith("conftest.py")]
    with commit_box(repo, commit) as box:
        r = pytest_in(box)
        ran = {t.split("::")[0] for t in r.outcomes}
        left = [f for f in new if not any(m == (name := f.removesuffix(".py").replace("/", ".")) or m.startswith(name + ".") for m in ran)]
        if not left:
            return r
        more = pytest_in(box, left)
    return TestRun(r.ok and more.ok, {**r.outcomes, **more.outcomes}, r.seconds + more.seconds, r.tail if not r.ok else more.tail)


@contextmanager
def commit_box(repo: Path, sha: str) -> Iterator[Path]:
    """A sandbox box whose tree is the given commit, without Git metadata."""
    with tempfile.TemporaryDirectory(prefix="bench-box-") as t:
        box = make_box(Path(t))
        with tarfile.open(fileobj=io.BytesIO(git(repo, "archive", sha).stdout)) as tar:
            tar.extractall(box / "tree", filter="data")
        yield box


@contextmanager
def directory_box(cwd: Path) -> Iterator[Path]:
    """A sandbox box with a copy of a working directory."""
    with tempfile.TemporaryDirectory(prefix="bench-box-") as t:
        box = make_box(Path(t))
        shutil.copytree(cwd, box / "tree", dirs_exist_ok=True, symlinks=True,
                        ignore=shutil.ignore_patterns(".git", "__pycache__", ".helix-state", ".pytest_cache"))
        yield box


def grade(repo: Path, sha: str, case: Case, sides: tuple[str, ...], full_suite: bool = False) -> dict[str, TestRun]:
    """Run the graders' copies of the given test files on a commit, optionally with the repository's suite."""
    with commit_box(repo, sha) as box:
        out = {}
        if full_suite:
            out["suite"] = pytest_in(box)
        for side in sides:
            path = box / "tree" / case.test_path(side)
            path.parent.mkdir(exist_ok=True)
            path.unlink(missing_ok=True)
            path.write_text(case.test_source(side))
            out[side] = pytest_in(box, [case.test_path(side)])
        return out
