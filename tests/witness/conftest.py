import json
import textwrap

import pytest

from helix.core.gitio import Git
from helix.core.store import Store
from helix.witness import Change, Reply, Usage, WitnessChecker, WitnessConfig


class Scripted:
    """A provider that gives prepared answers and keeps the prompts."""

    def __init__(self, *answers, usage=Usage(1000, 200)):
        self.answers, self.usage, self.prompts = list(answers), usage, []

    def complete(self, prompt):
        self.prompts.append(prompt)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, Reply):
            return answer
        tests, quotes = answer if isinstance(answer, tuple) else (answer, [])
        return Reply(json.dumps({"tests": tests, "addressed_to_you": quotes}), self.usage)

    @property
    def sent(self):
        return "\n".join(p.system + p.stable + p.text for p in self.prompts)


def a_test(code, first=1, second=2, reason="They do not fit."):
    return {"first": first, "second": second, "reason": reason, "code": textwrap.dedent(code)}


class Project:
    def __init__(self, top):
        self.top, self.root = top, top / "repo"
        self.root.mkdir()
        self.git = Git(self.root)
        self.git.run("init", "-q", "-b", "main")
        self.git.run("config", "user.email", "t@example.com")
        self.git.run("config", "user.name", "T")
        self.store = Store()

    def write(self, files, where=None):
        for name, text in files.items():
            p = (where or self.root) / name
            if text is None:
                p.unlink()
                continue
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(textwrap.dedent(text))

    def commit(self, files, message="change", force=False):
        self.write(files)
        self.git.run("add", "-A", *(["-f"] if force else []))
        self.git.run("commit", "-qm", message)
        return self.git.head()

    def change(self, name, files, base=None, **kw):
        """A commit next to the trunk, which stays where it is."""
        here = self.git.head()
        self.git.run("checkout", "-q", "--detach", base or here)
        sha = self.commit(files, name)
        self.git.run("checkout", "-q", "main")
        return Change(name, commit=sha, title=kw.pop("title", name), **kw)

    def checker(self, *answers, usage=Usage(1000, 200), store=None, **config):
        provider = answers[0] if answers and hasattr(answers[0], "complete") else Scripted(*answers, usage=usage)
        return WitnessChecker(self.root, store or self.store, WitnessConfig(**{"enabled": True, **config}), provider)


@pytest.fixture
def project(tmp_path):
    p = Project(tmp_path)
    p.commit({"shop/__init__.py": "", "shop/price.py": """\
        def price(item):
            \"\"\"Price in dollars.\"\"\"
            return 5
        """, "shop/cart.py": """\
        from .price import price


        def total(items):
            return sum(price(i) for i in items)
        """})  # fmt: skip
    return p


@pytest.fixture
def pair(project):
    """Cents on one side, a shipping rule in dollars on the other. Right alone, wrong together."""
    cents = project.change("cents", {"shop/price.py": """\
        def price(item):
            \"\"\"Price in cents.\"\"\"
            return 500
        """, "shop/cart.py": """\
        from .price import price


        def total(items):
            return sum(price(i) for i in items) / 100
        """}, title="Keep prices in cents", task="price() returns cents. total() stays in dollars.")  # fmt: skip
    shipping = project.change("shipping", {"shop/shipping.py": """\
        from .price import price


        def free(item):
            \"\"\"An item of 50 dollars or more ships free.\"\"\"
            return price(item) >= 50
        """}, title="Free shipping", task="Add free(item): items of 50 dollars or more ship free.")  # fmt: skip
    return [cents, shipping]


# one-sided: shop.shipping exists only with the second change
FREE = """\
from shop.shipping import free


def test_1():
    assert free("pen") is False
"""
