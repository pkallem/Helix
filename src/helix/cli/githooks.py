"""Opt-in Git hooks. An existing hook keeps running first, with its arguments, input and exit status."""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
from pathlib import Path

from ..sdk.errors import HelixError

HOOKS = ("post-commit", "pre-push")
MARK = "# installed by helix"
SAVED = ".before-helix"

_SCRIPT = """#!/bin/sh
{mark}; remove with: helix hooks uninstall
saved="$0{saved}"
{run_saved}
[ -x {python} ] || exit 0
{python} -m helix.cli hooks run {name}{flag} </dev/null
{ending}
"""
# pre-push receives the pushed refs on stdin; post-commit gets nothing and may hold a terminal.
_RUN_SAVED = {
    "pre-push": 'refs=$(cat)\nif [ -x "$saved" ]; then printf \'%s\\n\' "$refs" | "$saved" "$@" || exit $?; fi',
    "post-commit": 'status=0\nif [ -x "$saved" ]; then "$saved" "$@"; status=$?; fi',
}


def hooks_dir(root: Path) -> Path:
    """Where Git looks for hooks. Asked directly, because core.gitio disables hooks for its own calls."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}

    def git(*a: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["git", *a], cwd=root, capture_output=True, text=True, env=env)

    custom = git("config", "--get", "core.hooksPath").stdout.strip()
    if custom:
        raise HelixError(
            f"core.hooksPath is set to {custom!r}, so a hook manager owns the hooks. Add "
            "`helix hooks run pre-push` and `helix hooks run post-commit` to it instead."
        )
    p = git("rev-parse", "--path-format=absolute", "--git-path", "hooks")
    if p.returncode:
        raise HelixError(p.stderr.strip())
    return Path(p.stdout.strip())


def _ours(path: Path) -> bool:
    try:
        return MARK in path.read_text(errors="replace")
    except OSError:
        return False


def install(root: Path, block: bool = False) -> list[str]:
    d = hooks_dir(root)
    d.mkdir(parents=True, exist_ok=True)
    done = []
    for name in HOOKS:
        path, saved = d / name, d / (name + SAVED)
        exists = path.exists() or path.is_symlink()
        if exists and not _ours(path):
            if saved.exists() or saved.is_symlink():
                raise HelixError(f"{saved} already exists; move it away before installing")
            path.rename(saved)
        blocks = block and name == "pre-push"
        script = _SCRIPT.format(
            mark=MARK, saved=SAVED, run_saved=_RUN_SAVED[name], python=shlex.quote(sys.executable), name=name,
            flag=" --block" if blocks else "",
            ending="exit $?" if blocks else ("exit $status" if name == "post-commit" else "exit 0"),
        )
        tmp = d / f".{name}.helix-state-tmp"
        tmp.write_text(script)
        tmp.chmod(0o755)
        tmp.replace(path)
        done.append(f"{name}{' (blocking)' if blocks else ''}"
                    f"{', existing hook kept' if saved.exists() else ''}")
    return done


def uninstall(root: Path) -> list[str]:
    d, done = hooks_dir(root), []
    for name in HOOKS:
        path, saved = d / name, d / (name + SAVED)
        if not _ours(path):
            continue
        path.unlink()
        if saved.exists() or saved.is_symlink():
            saved.rename(path)
        done.append(name)
    return done
