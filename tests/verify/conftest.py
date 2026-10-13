import textwrap

import pytest

from helix.core.gitio import Git
from helix.core.models import Transaction
from helix.verify import Limits, Verifier, VerifyConfig


class Repo:
    """A throwaway repository plus helpers to make transactions with real worktrees."""

    def __init__(self, top):
        self.top, self.root = top, top / "repo"
        self.root.mkdir()
        self.git = Git(self.root)
        self.git.run("init", "-q", "-b", "main")
        self.git.run("config", "user.email", "t@example.com")
        self.git.run("config", "user.name", "T")
        self.n = 0

    def write(self, files, where=None):
        for name, text in files.items():
            p = (where or self.root) / name
            if text is None:
                p.unlink()
                continue
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(textwrap.dedent(text))

    def commit(self, files, where=None, message="change"):
        self.write(files, where)
        self.git.run("add", "-A", cwd=where or self.root)
        self.git.run("commit", "-qm", message, cwd=where or self.root)
        return self.git.run("rev-parse", "HEAD", cwd=where or self.root).strip()

    def tx(self, files, base=None, commit=False, **kw):
        self.n += 1
        base = base or self.git.head()
        wt = self.top / f"wt{self.n}"
        self.git.worktree_add(wt, base, branch=f"agent{self.n}")
        if commit:
            head = self.commit(files, wt)
            self.git.worktree_remove(wt)
            return Transaction(id=f"tx{self.n}", agent_id="x", title="t", base_commit=base, head_commit=head, **kw)
        self.write(files, wt)
        return Transaction(id=f"tx{self.n}", agent_id="x", title="t", base_commit=base, worktree=str(wt), **kw)


@pytest.fixture
def repo(tmp_path):
    return Repo(tmp_path)


@pytest.fixture
def verifier(repo):
    made = []

    def make(engine=None, store=None, **config):
        limits = config.pop("limits", Limits(timeout=30))
        v = Verifier(repo.root, store, engine, VerifyConfig(limits=limits, **config))
        made.append(v)
        return v

    yield make
    for v in made:
        v.close()
