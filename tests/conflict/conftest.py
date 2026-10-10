import textwrap

import pytest

from helix.conflict.detector import ConflictDetector, DetectorConfig
from helix.core.gitio import Git
from helix.core.models import Transaction
from helix.core.store import Store
from helix.genome.engine import GenomeEngine


class Lab:
    """A real repository with one branch per side, analysed by the real engine."""

    def __init__(self, root, base):
        self.git, self.n = Git(root), 0
        self.git.run("init", "-q", "-b", "main")
        self.git.run("config", "user.email", "t@example.com")
        self.git.run("config", "user.name", "T")
        self.base = self.commit(base)
        self.engine = GenomeEngine(root, Store())

    def commit(self, files, start=None):
        if start:
            self.git.run("checkout", "-q", "--detach", start)
        for path, text in files.items():
            p = self.git.root / path
            if text is None:
                p.unlink()
            else:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(textwrap.dedent(text))
        self.git.run("add", "-A")
        self.git.run("commit", "-qm", "c")
        return self.git.head()

    def tx(self, name, files=None, base=None, **kw):
        self.n += 1
        base = base or self.base
        head = self.commit(files, base) if files else None
        return Transaction(id=f"tx_{name}", agent_id=name, title=name, base_commit=base, head_commit=head,
                           created_at=self.n, **kw)

    def detector(self, config=None, **kw):
        return ConflictDetector(self.engine, config=config or DetectorConfig(), **kw)

    def detect(self, a, b, config=None, **kw):
        snaps = {t.id: self.engine.snapshot(t.head_commit) for t in (a, b) if t.head_commit}
        return self.detector(config, **kw).detect(a, b, snaps)

    def trunk(self, tx, old, new, **kw):
        s = self.engine.snapshot
        anchor = kw.pop("anchor", None)
        return self.detector(**kw).detect_against_trunk(tx, s(old), s(new), anchor=s(anchor) if anchor else None)


@pytest.fixture
def lab(tmp_path):
    return lambda base: Lab(tmp_path, base)
