"""Paths, append-only JSONL checkpoints and the pure rules of the protocol."""

from __future__ import annotations

import ast
import configparser
import json
import re
import shlex
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
CACHE = HERE.parent / ".cache" / "realmerges"
DATA = HERE / "data"

SINCE = "2022-01-01"
MIN_MERGES, MIN_ELIGIBLE, CAP = 10, 5, 40
MIN_TESTS, MIN_PASSING = 20, 0.9
FAILED = ("failed", "error")


def load(name: str) -> list[dict]:
    path = DATA / f"{name}.jsonl"
    if not path.exists():
        return []
    rows = []
    for line in path.read_text().splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:  # a run that was stopped in the middle of a write
            continue
    return rows


def append(name: str, row: dict) -> None:
    DATA.mkdir(exist_ok=True)
    path = DATA / f"{name}.jsonl"
    torn = path.exists() and path.stat().st_size and not path.read_bytes().endswith(b"\n")
    with path.open("a") as f:
        f.write(("\n" if torn else "") + json.dumps(row, sort_keys=True) + "\n")


# --------------------------------------------------------------------------- selection

_NOT_SOURCE_TOP = {"doc", "docs", "example", "examples", "testing", "samples"}
_PACKAGING = {"setup.py", "conf.py", "noxfile.py", "tasks.py", "conftest.py"}


def is_source(path: str) -> bool:
    """A .py file outside tests, documentation, examples and packaging files."""
    *dirs, name = path.split("/")
    if not name.endswith(".py") or name in _PACKAGING:
        return False
    if name.startswith("test_") or name.endswith("_test.py") or name in ("test.py", "tests.py"):
        return False
    return not ({"test", "tests"} & set(dirs) or (dirs and dirs[0] in _NOT_SOURCE_TOP))


def code_changed(before: bytes | None, after: bytes | None) -> bool:
    """Whether the syntax tree differs. A missing side or a file that does not parse counts as changed."""
    if before == after:
        return False
    if before is None or after is None:
        return True
    try:
        return ast.dump(ast.parse(before)) != ast.dump(ast.parse(after))
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return True


_PERMISSIVE = re.compile(r"\b(MIT|BSD|Apache|ISC|PSF|Python Software Foundation|Zlib|Unlicense|0BSD|MIT-0|MIT-CMU)", re.I)
_OTHER = re.compile(r"GPL|MPL|Mozilla|EPL|Eclipse|CDDL|Proprietary|Commercial|Creative|CC-BY|EUPL|Artistic", re.I)


def permissive(info: dict) -> bool:
    """From PyPI metadata: the SPDX expression, else the classifiers, else a short licence field."""
    classifiers = " ; ".join(c for c in info.get("classifiers") or [] if c.startswith("License ::"))
    for text in (info.get("license_expression"), classifiers, (info.get("license") or "")[:100]):
        if text and (_PERMISSIVE.search(text) or _OTHER.search(text)):
            return bool(_PERMISSIVE.search(text)) and not _OTHER.search(text)
    return False


# --------------------------------------------------------------------- test selection

_WITH_VALUE = {"-m", "-k", "--ignore", "--ignore-glob", "--deselect", "--import-mode"}


def kept_options(configs: dict[str, str]) -> list[str]:
    """The options in a project's ``addopts`` that choose tests or how they are imported. Everything else in
    ``addopts`` (coverage, parallelism, reporting) is dropped. The first configuration file that pytest would use counts."""
    text = ""
    for name in ("pytest.toml", ".pytest.toml", "pytest.ini", ".pytest.ini", "pyproject.toml", "tox.ini", "setup.cfg"):
        if name not in configs:
            continue
        found: object = None
        try:
            if name.endswith(".toml"):
                data = tomllib.loads(configs[name])
                tool = data.get("tool", {}).get("pytest", {})
                table = data.get("pytest") if name != "pyproject.toml" else {k: v for k, v in tool.items() if k != "ini_options"} or tool.get("ini_options")
                found = table.get("addopts", "") if isinstance(table, dict) else None
            else:
                cfg = configparser.RawConfigParser(strict=False)
                cfg.read_string(configs[name])
                section = "tool:pytest" if name == "setup.cfg" else "pytest"
                found = cfg.get(section, "addopts", fallback="") if cfg.has_section(section) else None
        except (ValueError, configparser.Error):
            continue
        if found is not None or name.endswith("pytest.ini"):
            text = shlex.join(map(str, found)) if isinstance(found, list) else str(found or "")
            break
    try:
        words = shlex.split(text)
    except ValueError:
        return []
    out, i = [], 0
    while i < len(words):
        name = words[i].split("=", 1)[0]
        if words[i] in _WITH_VALUE and i + 1 < len(words):
            out += words[i : i + 2]
            i += 1
        elif "=" in words[i] and name in _WITH_VALUE and name.startswith("--"):
            out.append(words[i])
        i += 1
    return out


# ---------------------------------------------------------------------- classification


def status(run: dict, test: str) -> str | None:
    """Outcome of a test; a module that could not be loaded takes its tests with it. None if absent."""
    got = run["outcomes"].get(test)
    if got is None and run["outcomes"].get(test.split("::")[0]) in FAILED:
        return "error"
    return got


def share(run: dict) -> tuple[int, int]:
    """(passed, passed or failed)"""
    states = list(run["outcomes"].values())
    good = states.count("passed")
    return good, good + sum(s in FAILED for s in states)


def usable(run: dict) -> str:
    """'' or why this parent cannot be used."""
    if not run["report"]:
        return "parent timeout" if run["timed_out"] else "parent run ended without a report"
    good, ran = share(run)
    if good < MIN_TESTS:
        return "fewer than 20 passing tests on a parent"
    return "" if good >= MIN_PASSING * ran else "parent below 90% passing"


def classify(a: dict, b: dict, merge: dict) -> dict:
    """One run of each. ``candidates`` are tests that both parents (or the only parent that has it) pass and the
    merge fails; the special name ``<suite>`` means that the merge produced no report at all."""
    for run in (a, b):
        if why := usable(run):
            return {"class": "unusable", "reason": why}
    strict = all(good == ran for good, ran in map(share, (a, b)))
    if not merge["report"]:
        return {"class": "candidate", "candidates": ["<suite>"], "vanished": 0, "strict": strict,
                "preexisting": 0}
    known = set(a["outcomes"]) | set(b["outcomes"])
    candidates, vanished, old = [], 0, 0
    for test in sorted(known):
        sides = [s for s in (status(a, test), status(b, test)) if s is not None]
        now = status(merge, test)
        if any(s in FAILED for s in sides):
            old += 1
        elif all(s == "passed" for s in sides):
            if now in FAILED:
                candidates.append(test)
            elif now is None and len(sides) == 2:
                vanished += 1
    return {"class": "candidate" if candidates else "clean", "candidates": candidates, "vanished": vanished,
            "strict": strict, "preexisting": old}  # fmt: skip


def reproduced(candidates: list[str], a: list[dict], b: list[dict], merge: list[dict]) -> list[str]:
    """The candidates that fail in every run of the merge and pass in every run of each parent that has them."""
    out = []
    for test in candidates:
        if test == "<suite>":
            ok = not any(m["report"] for m in merge) and not any(usable(r) for r in [*a, *b])
        else:
            sides = [[status(r, test) for r in runs] for runs in (a, b)]
            present = [s for s in sides if any(x is not None for x in s)]
            ok = (all(status(m, test) in FAILED or not m["report"] for m in merge)
                  and bool(present) and all(x == "passed" for s in present for x in s))
        if ok:
            out.append(test)
    return out
