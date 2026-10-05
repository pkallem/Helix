"""Helpers for the genome tests. Not in conftest.py, whose module name every test folder shares."""

import subprocess
import textwrap

from helix.core.store import Store
from helix.genome.engine import GenomeEngine


class Repo:
    def __init__(self, root):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        self.git("init", "-q", "-b", "main")
        self.store = Store(":memory:")
        self.engine = GenomeEngine(root, self.store)

    def git(self, *args):
        cmd = ["git", "-c", "user.email=t@example.com", "-c", "user.name=T", "-c", "commit.gpgSign=false", *args]
        return subprocess.run(cmd, cwd=self.root, check=True, capture_output=True, text=True).stdout

    def write(self, files):
        for p, text in files.items():
            f = self.root / p
            f.parent.mkdir(parents=True, exist_ok=True)
            if text is None:
                f.unlink()
            elif isinstance(text, bytes):
                f.write_bytes(text)
            else:
                f.write_text(textwrap.dedent(text).lstrip("\n"))

    def commit(self, files=None, msg="c"):
        self.write(files or {})
        self.git("add", "-A")
        self.git("commit", "-qm", msg, "--allow-empty")
        return self.engine.snapshot()

    def work(self, files=None):
        self.write(files or {})
        return self.engine.snapshot_worktree()


def edges(snap, kind=None, src=None, dst=None):
    return [e for e in snap.edges if (kind is None or e.kind.value == kind) and (src is None or e.src == src) and (dst is None or e.dst == dst)]


def edge(snap, src, dst, kind):
    found = edges(snap, kind, src, dst)
    assert len(found) == 1, f"{kind} {src} -> {dst}: from src {[(e.kind.value, e.dst) for e in edges(snap, src=src)]}"
    return found[0]


def prov(snap, src, dst, kind):
    return edge(snap, src, dst, kind).provenance.value
