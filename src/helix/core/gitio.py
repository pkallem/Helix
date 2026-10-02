"""Thin wrapper over the git CLI. Argument lists only; repository config cannot run hooks or pagers."""

from __future__ import annotations

import os
import re
import subprocess
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

_SAFE = [
    "-c", "core.hooksPath=/dev/null",
    "-c", "core.pager=cat",
    "-c", "core.fsmonitor=false",
    "-c", "core.quotePath=false",
    "-c", "diff.external=",
    "-c", "commit.gpgSign=false",
]


_FULL_SHA = re.compile(r"[0-9a-f]{40}([0-9a-f]{24})?")
_KEEP_BYTES = 32 * 1024 * 1024  # per Git object; analysis reads the same few files again for every pair


class GitError(RuntimeError):
    pass


@dataclass
class CommitInfo:
    sha: str
    parents: list[str]
    author: str
    ts: int
    subject: str
    files: list[tuple[str, str, str | None]] = field(default_factory=list)  # status, path, old_path


def check_ref(ref: str) -> str:
    if not ref or ref.startswith("-") or any(c in ref for c in "\0\n\r "):
        raise GitError(f"invalid ref: {ref!r}")
    return ref


class Git:
    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()
        self._shown: OrderedDict[tuple[str, str], bytes] = OrderedDict()
        self._shown_bytes = 0
        self._shown_lock = threading.Lock()

    def run_bytes(self, *args: str, check: bool = True, input: bytes | None = None, cwd=None) -> bytes:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", LC_ALL="C")
        p = subprocess.run(
            ["git", *_SAFE, *args], cwd=str(cwd or self.root), input=input, capture_output=True, env=env
        )
        if check and p.returncode:
            raise GitError(f"git {' '.join(args[:3])}: {p.stderr.decode(errors='replace').strip()}")
        return p.stdout

    def run(self, *args: str, check: bool = True, input: bytes | None = None, cwd=None) -> str:
        return self.run_bytes(*args, check=check, input=input, cwd=cwd).decode(errors="replace")

    def resolve(self, ref: str) -> str:
        return self.run("rev-parse", "--verify", "--end-of-options", check_ref(ref) + "^{commit}").strip()

    def head(self) -> str:
        return self.resolve("HEAD")

    def branch(self) -> str | None:
        return self.run("symbolic-ref", "--short", "-q", "HEAD", check=False).strip() or None

    def merge_base(self, a: str, b: str) -> str:
        return self.run("merge-base", check_ref(a), check_ref(b)).strip()

    def ls_tree(self, ref: str) -> dict[str, str]:
        out: dict[str, str] = {}
        for rec in self.run("ls-tree", "-r", "-z", check_ref(ref)).split("\0"):
            if rec:
                meta, path = rec.split("\t", 1)
                mode, typ, sha = meta.split()
                if typ == "blob" and mode != "120000":  # skip submodules and symlinks
                    out[path] = sha
        return out

    def show(self, ref: str, path: str) -> bytes:
        """Content of a file at a ref. Kept in memory only for a full object id, whose content cannot change."""
        fixed = _FULL_SHA.fullmatch(ref) is not None
        if fixed:
            with self._shown_lock:
                if (ref, path) in self._shown:
                    self._shown.move_to_end((ref, path))
                    return self._shown[ref, path]
        data = self.run_bytes("cat-file", "blob", f"{check_ref(ref)}:{path}")
        if fixed and len(data) <= _KEEP_BYTES // 8:
            with self._shown_lock:
                if (ref, path) not in self._shown:
                    self._shown[ref, path] = data
                    self._shown_bytes += len(data)
                while self._shown_bytes > _KEEP_BYTES:
                    self._shown_bytes -= len(self._shown.popitem(last=False)[1])
        return data

    def read_blobs(self, shas: list[str]) -> dict[str, bytes]:
        shas = list(dict.fromkeys(shas))
        if not shas:
            return {}
        data = self.run_bytes("cat-file", "--batch", input=("\n".join(shas) + "\n").encode())
        out, i = {}, 0
        for sha in shas:
            nl = data.index(b"\n", i)
            head = data[i:nl].split()
            i = nl + 1
            if head[-1] == b"missing":
                continue
            size = int(head[2])
            out[sha] = data[i : i + size]
            i += size + 1
        return out

    @staticmethod
    def _name_status(tokens: list[str]) -> list[tuple[str, str, str | None]]:
        out, i = [], 0
        while i < len(tokens) and tokens[i]:
            st = tokens[i][0]
            if st in "RC":
                out.append((st, tokens[i + 2], tokens[i + 1]))
                i += 3
            else:
                out.append((st, tokens[i + 1], None))
                i += 2
        return out

    def changed_files(self, a: str, b: str) -> list[tuple[str, str, str | None]]:
        raw = self.run("diff", "--no-ext-diff", "--name-status", "-M", "-z", check_ref(a), check_ref(b), "--")
        return self._name_status(raw.split("\0"))

    def log(self, ref: str = "HEAD", limit: int | None = None, first_parent: bool = False) -> list[CommitInfo]:
        """Newest first. Merge commits carry no file list unless first_parent is set."""
        args = ["log", "-z", "-M", "--name-status", "--format=%x01%H%x02%P%x02%an%x02%ct%x02%s%x02"]
        if first_parent:
            args += ["--first-parent", "-m"]
        if limit:
            args.append(f"-n{int(limit)}")
        out = []
        for rec in self.run(*args, check_ref(ref), "--").split("\x01")[1:]:
            sha, parents, author, ts, subject, rest = rec.split("\x02", 5)
            toks = [t for t in rest.replace("\n", "").split("\0") if t]
            out.append(CommitInfo(sha, parents.split(), author, int(ts), subject, self._name_status(toks)))
        return out

    def diff(self, a: str, b: str | None = None, cwd=None) -> bytes:
        """Binary-safe patch. Without b, compares a with the working tree (tracked files)."""
        refs = [check_ref(a)] + ([check_ref(b)] if b else [])
        return self.run_bytes("diff", "--no-ext-diff", "--no-textconv", "--binary", *refs, "--", cwd=cwd)

    def worktree_add(self, path: str | Path, ref: str, branch: str | None = None) -> None:
        args = ["worktree", "add", "-q"]
        args += ["-b", check_ref(branch)] if branch else ["--detach"]
        self.run(*args, str(Path(path).resolve()), check_ref(ref))

    def worktree_remove(self, path: str | Path) -> None:
        """Removes this worktree only. No ``prune``: it would also forget a user's worktree on an unmounted disk."""
        self.run("worktree", "remove", "--force", str(Path(path).resolve()), check=False)

    def apply_patch(self, patch: bytes, cwd, three_way: bool = True) -> list[str]:
        """Apply to the index and tree. Returns conflicted files; raises if nothing could apply."""
        if not patch.strip():
            return []
        args = ["apply", "--index", "--whitespace=nowarn"] + (["--3way"] if three_way else [])
        try:
            self.run(*args, "-", input=patch, cwd=cwd)
            return []
        except GitError:
            bad = self.run("diff", "--name-only", "--diff-filter=U", "-z", cwd=cwd).split("\0")
            bad = [b for b in bad if b]
            if not bad:
                raise
            return bad
