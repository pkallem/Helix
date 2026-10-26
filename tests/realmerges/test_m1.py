"""Changes that a recorded run does not show at first sight. Every case: which tests must run again, and is every carried result right?"""

import subprocess
import sys

import pytest
from realmerges import m1

A = "from pkg import a\n"
BASE = {
    "pkg/__init__.py": "",
    "pkg/a.py": "def f():\n    return 1\n\ndef g():\n    return 2\n",
    "tests/test_a.py": A + "def test_f():\n    assert a.f() == 1\n\ndef test_g():\n    assert a.g() == 2\n",
    "tests/test_b.py": "def test_other():\n    assert True\n",
}
F, G, OTHER = "tests/test_a.py::test_f", "tests/test_a.py::test_g", "tests/test_b.py::test_other"

# name -> (files besides BASE, changed files (None: removed), tests that must run, tests that functions should carry)
CASES = {
    "a function body": ({}, {"pkg/a.py": "def f():\n    return 3\n\ndef g():\n    return 2\n"}, {F}, {G, OTHER}),
    "a comment": ({}, {"pkg/a.py": "# text\ndef f():\n    return 1\n\ndef g():\n    return 2\n"}, set(), {F, G, OTHER}),
    "a new function": ({}, {"pkg/a.py": BASE["pkg/a.py"] + "def h():\n    return 3\n"}, set(), {F, G, OTHER}),
    "a new function that hides another": ({}, {"pkg/a.py": BASE["pkg/a.py"] + "def f():\n    return 3\n"}, {F}, {G, OTHER}),
    "a new function that hides a builtin": (
        {"pkg/a.py": "def f():\n    return len('a')\n\ndef g():\n    return 2\n"},
        {"pkg/a.py": "def f():\n    return len('a')\n\ndef g():\n    return 2\n\ndef len(x):\n    return 7\n"}, {F}, {G, OTHER}),
    "a new definition that fails": ({}, {"pkg/a.py": BASE["pkg/a.py"] + "def h(x=missing):\n    return 3\n"}, {F, G}, {OTHER}),
    "a new import that fails": ({}, {"pkg/a.py": "from pkg.b import x\n" + BASE["pkg/a.py"]}, {F, G}, {OTHER}),
    "a new import in a circle": (
        {"pkg/a.py": "from pkg import c\n" + BASE["pkg/a.py"], "pkg/c.py": "from pkg import d\nX = 1\nY = 1\n", "pkg/d.py": "from pkg.c import __name__ as n\n"},
        {"pkg/d.py": "from pkg.c import __name__ as n\nfrom pkg.c import Y\n"}, {F, G}, {OTHER}),
    "a new import of a loaded module": (
        {"pkg/a.py": "from pkg.c import X\n" + BASE["pkg/a.py"], "pkg/c.py": "X = 1\nY = 1\n"}, {"pkg/a.py": "from pkg.c import X, Y\n" + BASE["pkg/a.py"]}, set(), {F, G, OTHER}),
    "a new version number": (
        {"pkg/__init__.py": "__version__ = '1'\n", "pkg/a.py": "import pkg\n\ndef f():\n    return int(pkg.__version__)\n\ndef g():\n    return 2\n"}, {"pkg/__init__.py": "__version__ = '3'\n"}, {F}, {G, OTHER}),
    "a changed function that generated code calls": (
        {"pkg/a.py": "def h():\n    return 1\n\ndef f():\n    d = {}\n    exec('from pkg.a import h\\nx = h()', d)\n    return d['x']\n\ndef g():\n    return 2\n"},
        {"pkg/a.py": "def h(y=1):\n    return 3\n\ndef f():\n    d = {}\n    exec('from pkg.a import h\\nx = h()', d)\n    return d['x']\n\ndef g():\n    return 2\n"}, {F}, {G, OTHER}),
    "another test in the same file": (
        {}, {"tests/test_a.py": A + "# text\ndef test_f():\n    assert a.f() == 1 + 0\n\ndef test_g():\n    assert a.g() == 2\n\ndef test_h():\n    pass\n"}, {F}, {G, OTHER}),
    "a new test class": (
        {"tests/test_c.py": "import unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.assertTrue(1)\n"},
        {"tests/test_c.py": "import unittest\nfrom unittest.mock import patch\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.assertTrue(1)\nclass U(unittest.TestCase):\n    def setUp(self):\n        self.fail()\n    @patch('os.getcwd')\n    def test_y(self, m):\n        pass\n"},
        set(), {"tests/test_c.py::T::test_x", F, G, OTHER}),
    "a new class": (
        {}, {"pkg/a.py": BASE["pkg/a.py"] + "class N:\n    def __init__(self):\n        self.x = 1\n    def __eq__(self, o):\n        return True\n"}, set(), {F, G, OTHER}),
    "a new class that enters itself in a list": (
        {"pkg/a.py": "class P:\n    all = []\n    def __init_subclass__(cls):\n        P.all.append(cls)\n\ndef f():\n    return 1 + len(P.all)\n\ndef g():\n    return 2\n"},
        {"pkg/a.py": "class P:\n    all = []\n    def __init_subclass__(cls):\n        P.all.append(cls)\n\nclass Q(P):\n    def __init__(self):\n        pass\n\ndef f():\n    return 1 + len(P.all)\n\ndef g():\n    return 2\n"}, {F}, {OTHER}),
    "a new class that is found by its base": (
        {"pkg/a.py": "class P:\n    pass\n\ndef f():\n    return 1 + len(P.__subclasses__())\n\ndef g():\n    return 2\n"},
        {"pkg/a.py": "class P:\n    pass\n\nclass Q(P):\n    pass\n\ndef f():\n    return 1 + len(P.__subclasses__())\n\ndef g():\n    return 2\n"}, {F}, {OTHER}),
    "a new function in a registry": (
        {"pkg/a.py": "R = []\ndef reg(f):\n    R.append(f)\n    return f\n\ndef f():\n    return 1 + len(R)\n\ndef g():\n    return 2\n"},
        {"pkg/a.py": "R = []\ndef reg(f):\n    R.append(f)\n    return f\n\n@reg\ndef h():\n    pass\n\ndef f():\n    return 1 + len(R)\n\ndef g():\n    return 2\n"}, {F}, {OTHER}),
    "a new annotation that fails": ({}, {"pkg/a.py": BASE["pkg/a.py"] + "def h(x: Missing):\n    return 3\n"}, {F, G}, {OTHER}),
    "a changed base class": (
        {"pkg/a.py": "class P:\n    def f(self):\n        return 1\n\nclass Q:\n    def f(self):\n        return 3\n\nclass C(P):\n    pass\n\ndef f():\n    return C().f()\n\ndef g():\n    return 2\n"},
        {"pkg/a.py": "class P:\n    def f(self):\n        return 1\n\nclass Q:\n    def f(self):\n        return 3\n\nclass C(Q):\n    pass\n\ndef f():\n    return C().f()\n\ndef g():\n    return 2\n"}, {F}, {OTHER}),
    "a new override": (
        {"pkg/a.py": "class P:\n    def x(self):\n        return 1\n\nclass C(P):\n    pass\n\ndef f():\n    return C().x()\n\ndef g():\n    return 2\n"},
        {"pkg/a.py": "class P:\n    def x(self):\n        return 1\n\nclass C(P):\n    def x(self):\n        return 3\n\ndef f():\n    return C().x()\n\ndef g():\n    return 2\n"}, {F}, {G, OTHER}),
    "a new override in a class of the library": (
        {"pkg/a.py": "import json\n\nclass E(json.JSONEncoder):\n    pass\n\ndef f():\n    return len(json.dumps([1], cls=E)) - 2\n\ndef g():\n    return 2\n"},
        {"pkg/a.py": "import json\n\nclass E(json.JSONEncoder):\n    def encode(self, o):\n        return 'xxxxx'\n\ndef f():\n    return len(json.dumps([1], cls=E)) - 2\n\ndef g():\n    return 2\n"}, {F}, {OTHER}),
    "a new special method": (
        {"pkg/a.py": "class C:\n    pass\n\ndef f():\n    return 1 if C() else 0\n\ndef g():\n    return 2\n"},
        {"pkg/a.py": "class C:\n    def __bool__(self):\n        return False\n\ndef f():\n    return 1 if C() else 0\n\ndef g():\n    return 2\n"}, {F}, {OTHER}),
    "a class made by a metaclass": (
        {"pkg/a.py": "class M(type):\n    def __new__(m, n, b, d):\n        c = super().__new__(m, n, b, d)\n        c.n = sum(k.startswith('do') for k in d)\n        return c\n\nclass C(metaclass=M):\n    def do1(self): pass\n\ndef f():\n    return C.n\n\ndef g():\n    return 2\n"},
        {"pkg/a.py": "class M(type):\n    def __new__(m, n, b, d):\n        c = super().__new__(m, n, b, d)\n        c.n = sum(k.startswith('do') for k in d)\n        return c\n\nclass C(metaclass=M):\n    def do1(self): pass\n    def do2(self): pass\n\ndef f():\n    return C.n\n\ndef g():\n    return 2\n"}, {F}, {OTHER}),
    "a module constant": (
        {"pkg/a.py": "N = 1\n\ndef f():\n    return N\n\ndef g():\n    return 2\n"}, {"pkg/a.py": "N = 3\n\ndef f():\n    return N\n\ndef g():\n    return 2\n"}, {F}, {G, OTHER}),
    "a constant used by another constant": (
        {"pkg/c.py": "N = 1\n", "pkg/a.py": "from pkg.c import N as K\nTWO = K * 1\n\ndef f():\n    return TWO\n\ndef g():\n    return 2\n"}, {"pkg/c.py": "N = 3\n"}, {F}, {OTHER}),
    "a constant under another name": (
        {"pkg/c.py": "N = 1\n", "pkg/a.py": "from pkg.c import N as K\n\ndef f():\n    return K\n\ndef g():\n    return 2\n"}, {"pkg/c.py": "N = 3\n"}, {F}, {G, OTHER}),
    "a constant that is gone": (
        {"pkg/c.py": "N = 1\nM = 1\n", "pkg/a.py": "from pkg.c import N\n\ndef f():\n    return 1\n\ndef g():\n    return 2\n"}, {"pkg/c.py": "M = 1\n"}, {F, G}, {OTHER}),
    "a decorator": (
        {"pkg/a.py": "def twice(f):\n    return lambda: f() * 2\n\ndef f():\n    return 1\n\ndef g():\n    return 2\n"},
        {"pkg/a.py": "def twice(f):\n    return lambda: f() * 2\n\n@twice\ndef f():\n    return 1\n\ndef g():\n    return 2\n"}, {F}, {OTHER}),
    "the body of a decorator": (
        {"pkg/d.py": "def same(f):\n    return f\n", "pkg/a.py": "from pkg.d import same\n\n@same\ndef f():\n    return 1\n\ndef g():\n    return 2\n"},
        {"pkg/d.py": "def same(f):\n    return lambda: 5\n"}, {F}, {OTHER}),
    "a default argument": (
        {"pkg/a.py": "def f(n=1):\n    return n\n\ndef g():\n    return 2\n"}, {"pkg/a.py": "def f(n=3):\n    return n\n\ndef g():\n    return 2\n"}, {F}, {G, OTHER}),
    "a function that a default argument calls": (
        {"pkg/c.py": "def one():\n    return 1\n", "pkg/a.py": "from pkg.c import one\n\ndef f(n=one()):\n    return n\n\ndef g():\n    return 2\n"}, {"pkg/c.py": "def one():\n    return 3\n"}, {F}, {OTHER}),
    "a signature that no longer fits": (
        {"pkg/a.py": "def f():\n    try:\n        h(1, 2)\n    except TypeError:\n        return 1\n    return 0\n\ndef h(x):\n    return 0\n\ndef g():\n    return 2\n"},
        {"pkg/a.py": "def f():\n    try:\n        h(1, 2)\n    except TypeError:\n        return 1\n    return 0\n\ndef h(x, y):\n    return 0\n\ndef g():\n    return 2\n"}, {F}, {G, OTHER}),
    "a docstring": (
        {"pkg/a.py": "def f():\n    return len(g.__doc__)\n\ndef g():\n    '1'\n    return 2\n"}, {"pkg/a.py": "def f():\n    return len(g.__doc__)\n\ndef g():\n    '333'\n    return 2\n"}, {F}, {OTHER}),
    "a fixture": (
        {"tests/conftest.py": "import pytest\n@pytest.fixture\ndef one():\n    return 1\n", "tests/test_c.py": "def test_c(one):\n    assert one == 1\n"},
        {"tests/conftest.py": "import pytest\n@pytest.fixture\ndef one():\n    return 3\n"}, {"tests/test_c.py::test_c"}, {F, G, OTHER}),
    "a shared fixture": (
        {"tests/conftest.py": "import pytest\n@pytest.fixture(scope='session')\ndef one():\n    return 1\n", "tests/test_c.py": "def test_c(one):\n    pass\ndef test_d(one):\n    assert one == 1\n"},
        {"tests/conftest.py": "import pytest\n@pytest.fixture(scope='session')\ndef one():\n    return 3\n"}, {"tests/test_c.py::test_c", "tests/test_c.py::test_d"}, {F, G, OTHER}),
    "a new automatic fixture": (
        {"tests/conftest.py": "import pytest\n"}, {"tests/conftest.py": "import pytest\nfrom pkg import a\n@pytest.fixture(autouse=True)\ndef z(monkeypatch):\n    monkeypatch.setattr(a, 'f', lambda: 9)\n"}, {F, G, OTHER}, set()),
    "a new conftest": ({}, {"tests/conftest.py": "from pkg import a\na.f = lambda: 9\n"}, {F, G, OTHER}, set()),
    "a fixture that hides another": (
        {"tests/conftest.py": "import pytest\n@pytest.fixture\ndef one():\n    return 1\n", "tests/test_c.py": "def test_c(one):\n    assert one == 1\n"},
        {"tests/test_c.py": "import pytest\n@pytest.fixture\ndef one():\n    return 3\ndef test_c(one):\n    assert one == 1\n"}, {"tests/test_c.py::test_c"}, {F, G, OTHER}),
    "a data file": (
        {"pkg/n.txt": "1", "pkg/a.py": "from pathlib import Path\n\ndef f():\n    return int((Path(__file__).parent / 'n.txt').read_text())\n\ndef g():\n    return 2\n"}, {"pkg/n.txt": "3"}, {F}, {G, OTHER}),
    "a data file read on import": (
        {"pkg/n.txt": "1", "pkg/a.py": "from pathlib import Path\nN = int((Path(__file__).parent / 'n.txt').read_text())\n\ndef f():\n    return N\n\ndef g():\n    return 2\n"}, {"pkg/n.txt": "3"}, {F}, {OTHER}),
    "a data file that is new": (
        {"pkg/a.py": "from pathlib import Path\n\ndef f():\n    return 3 if (Path(__file__).parent / 'n.txt').exists() else 1\n\ndef g():\n    return 2\n"}, {"pkg/n.txt": "3"}, {F}, {OTHER}),
    "a file in a listed directory": (
        {"d/x": "", "pkg/a.py": "import os\n\ndef f():\n    return len(os.listdir('d'))\n\ndef g():\n    return 2\n"}, {"d/y": ""}, {F}, {G, OTHER}),
    "a data file read through the import system": (
        {"pkg/n.txt": "1", "pkg/a.py": "import pkgutil\n\ndef f():\n    return int(pkgutil.get_data('pkg', 'n.txt'))\n\ndef g():\n    return 2\n"}, {"pkg/n.txt": "3"}, {F}, {G, OTHER}),
    "the size of a data file": (
        {"pkg/n.txt": "1", "pkg/a.py": "import os\n\ndef f():\n    return os.path.getsize('pkg/n.txt')\n\ndef g():\n    return 2\n"}, {"pkg/n.txt": "333"}, {F}, {OTHER}),
    "the source of a function": (
        {"pkg/a.py": "import inspect\n\ndef h():\n    pass\n\ndef f():\n    return len(inspect.getsource(h).splitlines()) - 1\n\ndef g():\n    return 2\n"},
        {"pkg/a.py": "import inspect\n\ndef h():\n    pass\n    pass\n\ndef f():\n    return len(inspect.getsource(h).splitlines()) - 1\n\ndef g():\n    return 2\n"}, {F}, {G, OTHER}),
    "a class attribute changed by an earlier test": (
        {"pkg/a.py": "class C:\n    n = 0\n    @classmethod\n    def up(cls):\n        cls.n = one()\n\ndef one():\n    return 1\n\ndef f():\n    C.up()\n    return 1\n\ndef g():\n    return C.n + 1\n"},
        {"pkg/a.py": "class C:\n    n = 0\n    @classmethod\n    def up(cls):\n        cls.n = one()\n\ndef one():\n    return 3\n\ndef f():\n    C.up()\n    return 1\n\ndef g():\n    return C.n + 1\n"}, {F, G}, {OTHER}),
    "a cached value read from a file by an earlier test": (
        {"pkg/n.txt": "1", "pkg/a.py": "from functools import lru_cache\nfrom pathlib import Path\n\n@lru_cache\ndef n():\n    return int((Path(__file__).parent / 'n.txt').read_text())\n\ndef f():\n    return n()\n\ndef g():\n    return n() + 1\n"},
        {"pkg/n.txt": "3"}, {F, G}, {OTHER}),
    "a cached function called by an earlier test": (
        {"pkg/a.py": "_n = {}\n\ndef one():\n    return 1\n\ndef n():\n    if 'n' not in _n:\n        _n['n'] = one()\n    return _n['n']\n\ndef f():\n    return n()\n\ndef g():\n    return n() + 1\n"},
        {"pkg/a.py": "_n = {}\n\ndef one():\n    return 3\n\ndef n():\n    if 'n' not in _n:\n        _n['n'] = one()\n    return _n['n']\n\ndef f():\n    return n()\n\ndef g():\n    return n() + 1\n"}, {F, G}, {OTHER}),
    "monkeypatching": (
        {"tests/test_c.py": A + "def h():\n    return 5\n\ndef test_c(monkeypatch):\n    monkeypatch.setattr(a, 'f', h)\n    assert a.f() == 5\n"},
        {"tests/test_c.py": A + "def h():\n    return 6\n\ndef test_c(monkeypatch):\n    monkeypatch.setattr(a, 'f', h)\n    assert a.f() == 5\n"}, {"tests/test_c.py::test_c"}, {F, G, OTHER}),
    "monkeypatching a name that is gone": (
        {"pkg/a.py": BASE["pkg/a.py"] + "def h():\n    return 5\n", "tests/test_c.py": "def test_c(monkeypatch):\n    monkeypatch.setattr('pkg.a.h', 1)\n"}, {"pkg/a.py": BASE["pkg/a.py"]}, {"tests/test_c.py::test_c"}, {F, G, OTHER}),
    "a module loaded by an earlier test": (
        {"pkg/late.py": "from pkg import a\na.N = 1\n", "pkg/a.py": "N = 0\n\ndef f():\n    import pkg.late\n    return N\n\ndef g():\n    return N + 1\n"},
        {"pkg/late.py": "from pkg import a\na.N = 3\n"}, {F, G}, {OTHER}),
    "a plugin loaded by its name in an earlier test": (
        {"pkg/p1.py": "V = 1\n", "pkg/a.py": "import importlib\n_seen = {}\n\ndef get(n):\n    if n not in _seen:\n        _seen[n] = importlib.import_module('pkg.p%d' % n)\n    return _seen[n]\n\ndef f():\n    return get(1).V\n\ndef g():\n    return getattr(get(1), 'V') + 1\n"},
        {"pkg/p1.py": "V = 3\n"}, {F, G}, {OTHER}),
    "a module that patches another on import": (
        {"pkg/patch.py": "import pkg.a\ndef new():\n    return 1\npkg.a.f = new\n", "tests/test_a.py": "import pkg.patch\n" + BASE["tests/test_a.py"]},
        {"pkg/patch.py": "import pkg.a\ndef new():\n    return 3\npkg.a.f = new\n"}, {F}, {OTHER}),
    "a new file that hides an import": (
        {"pkg/a.py": "try:\n    from pkg.fast import N\nexcept ImportError:\n    N = 1\n\ndef f():\n    return N\n\ndef g():\n    return 2\n"}, {"pkg/fast.py": "N = 3\n"}, {F}, {OTHER}),
    "a new package in place of a module": ({}, {"pkg/a/__init__.py": "def f():\n    return 3\n\ndef g():\n    return 2\n"}, {F}, {OTHER}),
    "a new file that hides the library": ({}, {"colorsys.py": "raise ImportError\n"}, {F, G, OTHER}, set()),
    "a dynamic name": (
        {"pkg/a.py": "def f():\n    return getattr(C(), 'do_' + 'x', lambda: 1)()\n\nclass C:\n    pass\n\ndef g():\n    return 2\n"},
        {"pkg/a.py": "def f():\n    return getattr(C(), 'do_' + 'x', lambda: 1)()\n\nclass C:\n    def do_x(self):\n        return 3\n\ndef g():\n    return 2\n"}, {F}, {G, OTHER}),
    "a child process": (
        {"pkg/n.py": "print(1)\n", "pkg/a.py": "import subprocess, sys\n\ndef f():\n    return int(subprocess.run([sys.executable, 'pkg/n.py'], capture_output=True).stdout)\n\ndef g():\n    return 2\n"},
        {"pkg/n.py": "print(3)\n"}, {F}, {G, OTHER}),
    "a forked process": (
        {"pkg/a.py": "import os\n\ndef h():\n    return 1\n\ndef f():\n    p = os.fork()\n    if not p:\n        os._exit(h())\n    return os.waitstatus_to_exitcode(os.waitpid(p, 0)[1])\n\ndef g():\n    return 2\n"},
        {"pkg/a.py": "import os\n\ndef h():\n    return 3\n\ndef f():\n    p = os.fork()\n    if not p:\n        os._exit(h())\n    return os.waitstatus_to_exitcode(os.waitpid(p, 0)[1])\n\ndef g():\n    return 2\n"}, {F}, {G, OTHER}),
    "the configuration": ({"pytest.ini": "[pytest]\n"}, {"pytest.ini": "[pytest]\nxfail_strict = true\n"}, {F, G, OTHER}, set()),
    "a parameter list": (
        {"pkg/c.py": "L = [1]\n", "tests/test_c.py": "import pytest\nfrom pkg.c import L\n@pytest.mark.parametrize('x', L)\ndef test_c(x):\n    assert x < 2\n"}, {"pkg/c.py": "L = [1, 2]\n"}, {"tests/test_c.py::test_c[1]", "tests/test_c.py::test_c[2]"}, {F, G, OTHER}),
    "a star import": (
        {"pkg/c.py": "N = 1\n", "pkg/a.py": "from pkg.c import *\n\ndef f():\n    return N\n\ndef g():\n    return 2\n"}, {"pkg/c.py": "N = 3\n"}, {F}, {OTHER}),
    "a module that is gone": ({"pkg/c.py": "N = 1\n", "pkg/a.py": "from pkg.c import N\n\ndef f():\n    return 1\n\ndef g():\n    return 2\n"}, {"pkg/c.py": None}, {F, G}, {OTHER}),
    "a generator": (
        {"pkg/a.py": "def h():\n    return []\n\ndef f():\n    return len(h())+1\n\ndef g():\n    return 2\n"}, {"pkg/a.py": "def h():\n    yield 1\n\ndef f():\n    return len(h())+1\n\ndef g():\n    return 2\n"}, {F}, {OTHER}),
    "a method of a test class": (
        {"tests/test_c.py": "import unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.assertTrue(1)\n"},
        {"tests/test_c.py": "import unittest\nclass T(unittest.TestCase):\n    def setUp(self):\n        self.fail()\n    def test_x(self):\n        self.assertTrue(1)\n"}, {"tests/test_c.py::T::test_x"}, {F, G, OTHER}),
    "nothing": ({}, {}, set(), {F, G, OTHER}),
}  # fmt: skip


@pytest.fixture(scope="module")
def make(tmp_path_factory):
    labs = []

    def tree(root, files):
        for path in root.glob("*"):
            if path.name != ".git":
                subprocess.run(["rm", "-r", str(path)], check=True)
        for path, text in files.items():
            if text is not None:
                (root / path).parent.mkdir(parents=True, exist_ok=True)
                (root / path).write_text(text)
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run([*git, "add", "-A"], cwd=root, check=True)
        subprocess.run([*git, "commit", "--allow-empty", "-qm", "x"], cwd=root, check=True)
        return subprocess.run([*git, "rev-parse", "HEAD"], cwd=root, check=True, capture_output=True, text=True).stdout.strip()

    def lab(*versions):
        root = tmp_path_factory.mktemp("repo")
        subprocess.run(["git", "init", "-qb", "main"], cwd=root, check=True)
        trees = [tree(root, v) for v in versions]
        old, m1.STORE = m1.STORE, tmp_path_factory.mktemp("store")
        labs.append(m1.Bench("t", root, {"python": sys.executable, "generated": {}}, False))
        m1.STORE = old
        return labs[-1], trees

    yield lab
    for x in labs:
        x.trees.close()


def outcomes(rows):
    assert rows[-1][0] != "broken", rows[-1]
    return {r[1]: r[2] for r in rows if r[0] == "result"}


@pytest.mark.parametrize("name", CASES)
def test_what_changed_is_seen(name, make):
    more, change, must, may = CASES[name]
    old = BASE | more
    bench, (a, b) = make(old, old | change)
    raw, _ = bench.run(a, "record")
    before, after = outcomes(raw), outcomes(bench.run(b)[0])
    files = {"a": bench.trees.files(a), "merge": bench.trees.files(b)}
    record = m1.build(raw, files["a"], bench.metas)
    configs = {k: m1.settings(f, bench.trees) for k, f in files.items()}
    for grain in ("file", "function"):
        plan = m1.decide({"a": record}, files["merge"], bench.metas, grain, bench.site, configs)
        assert not must & plan.carried.keys(), grain
        assert {t: o for t, (o, _) in plan.carried.items()} == {t: after.get(t) for t in plan.carried}, grain
        now = outcomes(bench.run(b, "select", plan)[0]) if plan.files else {}
        assert now.keys() | plan.carried.keys() == after.keys() and not now.keys() & plan.carried.keys(), grain
        assert {**now, **{t: o for t, (o, _) in plan.carried.items()}} == after, grain
    assert may <= plan.carried.keys()  # and functions carry what they should
    assert all(o == "passed" for o in before.values())


def test_results_come_from_both_sides(make):
    side_a = BASE | {"pkg/a.py": "def f():\n    return 1 + 0\n\ndef g():\n    return 2\n", "tests/test_a.py": BASE["tests/test_a.py"] + "\ndef test_new_a():\n    pass\n"}
    side_b = BASE | {"pkg/b.py": "", "tests/test_b.py": BASE["tests/test_b.py"] + "\ndef test_new_b():\n    pass\n"}
    bench, (_, a, b) = make(BASE, side_a, side_b)
    row = bench.merge(a, b, tree=bench.trees.tree(b))
    assert set(row["arms"]) == {"file", "function"} and row["conflicts"] == []
    merged = side_a | side_b | {"pkg/a.py": side_a["pkg/a.py"], "tests/test_a.py": side_a["tests/test_a.py"]}
    bench, (a, b, m) = make(side_a, side_b, merged)
    row = bench.merge(a, b, tree=bench.trees.tree(m))
    assert row["tests"] == {"passed": 5}
    assert row["arms"]["function"]["carried"] == 5 and not row["arms"]["function"]["wrong"]


def test_a_conflict_is_found(make):
    side_a = BASE | {"pkg/a.py": "def f(x):\n    return 1\n\ndef g():\n    return 2\n", "tests/test_a.py": A + "def test_f():\n    assert a.f(0) == 1\n"}
    side_b = BASE | {"tests/test_b.py": A + "def test_other():\n    assert a.f() == 1\n"}
    bench, (a, b, m) = make(side_a, side_b, side_a | {"tests/test_b.py": side_b["tests/test_b.py"]})
    row = bench.merge(a, b, tree=bench.trees.tree(m))
    assert row["conflicts"] == [OTHER]
    assert all(x["conflicts missed"] == [] and x["wrong"] == [] for x in row["arms"].values())
