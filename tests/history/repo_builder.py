"""Small real git repositories, shared by the history, memory and context tests."""

import textwrap

from helix.core.gitio import Git
from helix.core.store import Store


class Repo:
    def __init__(self, root):
        self.root = root
        self.git = Git(root)
        self.git.run("init", "-q", "-b", "main")
        self.git.run("config", "user.email", "t@example.com")
        self.git.run("config", "user.name", "Tess")
        self.store = Store()

    def commit(self, subject, files=None, move=(), delete=()):
        for old, new in move:
            (self.root / new).parent.mkdir(parents=True, exist_ok=True)
            self.git.run("mv", old, new)
        for path in delete:
            self.git.run("rm", "-q", path)
        for path, text in (files or {}).items():
            f = self.root / path
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(textwrap.dedent(text).lstrip("\n"))
        self.git.run("add", "-A")
        self.git.run("commit", "-q", "--allow-empty", "-m", subject)
        return self.git.head()

    def engine(self):
        from helix.genome.engine import GenomeEngine

        return GenomeEngine(self.root, self.store)

    def machine(self, engine=None):
        from helix.history.machine import TimeMachine

        return TimeMachine(self.root, self.store, engine or self.engine())
