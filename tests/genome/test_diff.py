import pytest


def changes(repo, before, after):
    a = repo.commit(before if isinstance(before, dict) else {"m.py": before})
    b = repo.commit(after if isinstance(after, dict) else {"m.py": after})
    d = repo.engine.diff(a, b)
    assert repo.engine.diff(a, a).changes == []
    return d.changes


def one(repo, before, after):
    c = changes(repo, before, after)
    assert len(c) == 1, [(x.kind.value, x.symbol_id, x.detail) for x in c]
    return c[0]


def test_comments_docstrings_and_formatting_are_not_changes(repo):
    before = "import os\ndef f(a, b=1, *, c='x'):\n    return {'k': [a, b]}\nclass A:\n    x: int = 1\nY = ('a', 'b')\n"
    after = (
        'import os\n\n\ndef f(\n    a,\n    b=1,\n    *,\n    c="x",\n):\n    """Doc."""\n    # why\n    return {\n        "k": [a, b],\n    }\n\n\n'
        'class A:\n    """D."""\n\n    x: int = 1  # c\n\n\nY = (\n    "a",\n    "b",\n)\n'
    )
    assert changes(repo, before, after) == []


@pytest.mark.parametrize("old,new,kind,breaking", [
    ("def f(a): return 1", "def f(a, b): return 1", "signature", True),
    ("def f(a): return 1", "def f(a, b=2): return 1", "signature", False),
    ("def f(a, b=2): return 1", "def f(a): return 1", "signature", True),
    ("def f(a, b): return 1", "def f(b, a): return 1", "signature", True),
    ("def f(a, b): return 1", "def f(a, c=1, b=2): return 1", "signature", True),
    ("def f(a, b=1): return 1", "def f(a, b=2): return 1", "signature", None),
    ("def f(a, b=1): return 1", "def f(a, *, b=1): return 1", "signature", True),
    ("def f(a, *, b): return 1", "def f(a, b): return 1", "signature", False),
    ("def f(a, b=1): return 1", "def f(a, b): return 1", "signature", True),
    ("def f(a): return 1", "def f(z): return 1", "signature", True),
    ("def f(a, /): return 1", "def f(z, /): return 1", "signature", False),
    ("def f(a: int): return 1", "def f(a: str): return 1", "signature", None),
    ("def f(a) -> int: return 1", "def f(a) -> str: return 1", "signature", None),
    ("def f(a): return 1", "async def f(a): return 1", "signature", True),
    ("def f(a): return 1", "def f(a, *args, **kw): return 1", "signature", False),
    ("def f(a): return 1", "def f(a): return 2", "body", None),
    ("X = 1", "X = 2", "value", None),
    ("X = [1, 2]", "X = [1, 3]", "value", None),
    ("X = {'a': 1}\n", "", "removed", True),
    ("def _f(a): return 1", "", "removed", None),
    ("", "def f(a): return 1", "added", False),
    ("class A:\n    x: int\n    y: int\n", "class A:\n    x: int\n", "fields", True),
    ("class A:\n    x: int\n", "class A:\n    x: str\n", "fields", None),
    ("@dataclass\nclass A:\n    x: int\n", "@dataclass\nclass A:\n    x: int\n    y: int\n", "fields", True),
    ("@dataclass\nclass A:\n    x: int\n", "@dataclass\nclass A:\n    x: int\n    y: int = 0\n", "fields", False),
    ("class A(BaseModel):\n    x: int = 1\n", "class A(BaseModel):\n    x: int\n", "fields", True),
    ("class A(Enum):\n    P = 1\n    Q = 2\n", "class A(Enum):\n    P = 1\n", "fields", True),
    ("print(1)", "print(2)", "body", None),
])  # fmt: skip
def test_single_changes(repo, old, new, kind, breaking):
    c = one(repo, "KEEP = 1\n" + old, "KEEP = 1\n" + new)
    assert (c.kind.value, c.breaking) == (kind, breaking), c


@pytest.mark.parametrize("old,new,breaking", [
    ("(a: number)", "(a: number, b: number)", True), ("(a: number)", "(a: number, b?: number)", None), ("(a: number, b: string)", "(a: number)", True),
    ("(a: number)", "(z: number)", False), ("(a: number, b: number)", "(b: number, a: number)", True), ("(a?: number)", "(a: number)", True),
    ("(b: number)", "(a: number, b: number)", True), ("(a = 1)", "(a = 2)", None),
])  # fmt: skip
def test_typescript_signatures(repo, old, new, breaking):
    c = one(repo, {"m.ts": f"export function f{old} {{ return 1 }}\n"}, {"m.ts": f"export function f{new} {{ return 1 }}\n"})
    assert (c.kind.value, c.breaking) == ("signature", breaking), c


def test_typescript_interface(repo):
    c = one(repo, {"m.ts": "export interface A { x: number }\n"}, {"m.ts": "export interface A { x: number; y: string }\n"})
    assert (c.kind.value, c.breaking) == ("fields", True)
    c = one(repo, {"m.ts": "export interface A { x: number }\n"}, {"m.ts": "export interface A { x: number; y?: string }\n"})
    assert c.breaking is False


BODY = "    total = 0\n    for r in rows:\n        if r.kind == 'x':\n            total += r.amount * 2\n    return round(total, 2)\n"


def test_rename_with_edit_and_signature(repo):
    c = changes(repo, f"def compute(rows):\n{BODY}def other(): return 1\n", f"def compute_total(rows, scale):\n{BODY.replace('* 2', '* scale')}def other(): return 1\n")
    kinds = {x.kind.value: x for x in c}
    assert set(kinds) == {"renamed", "signature", "body"}
    r = kinds["renamed"]
    assert (r.symbol_id, r.new_symbol_id, r.breaking) == ("m.py::compute", "m.py::compute_total", True) and 0.6 < r.confidence < 1
    assert kinds["signature"].breaking is True


def test_unrelated_functions_are_not_a_rename(repo):
    c = changes(repo, f"def compute(rows):\n{BODY}", "def connect(host, port):\n    s = socket.create(host)\n    s.settimeout(3)\n    return s\n")
    assert sorted(x.kind.value for x in c) == ["added", "removed"]


def test_move_between_files_and_reexport(repo):
    keep = "K = 1\n"
    c = one(repo, {"a.py": f"def compute(rows):\n{BODY}{keep}", "b.py": "Z = 1\n"}, {"a.py": keep, "b.py": f"Z = 1\ndef compute(rows):\n{BODY}"})
    assert (c.kind.value, c.new_symbol_id, c.breaking) == ("moved", "b.py::compute", True) and c.confidence == 1
    c = one(repo, {"a.py": f"def compute(rows):\n{BODY}{keep}", "b.py": "Z = 1\n"}, {"a.py": f"from b import compute\n{keep}", "b.py": f"Z = 1\ndef compute(rows):\n{BODY}"})
    assert c.kind.value == "moved" and c.breaking is False


def test_file_move_and_class_rename_carry_members(repo):
    src = f"class Calc:\n    rate: int = 1\n    def run(self, rows):\n{BODY.replace('    ', '        ', 1)}\n".replace("\n    for", "\n        for")
    src = "class Calc:\n    rate: int = 1\n    def run(self, rows):\n        t = [r.amount * self.rate for r in rows]\n        return sum(t)\n"
    c = changes(repo, {"m.py": None} if False else {"a.py": src}, {"a.py": None, "pkg/a.py": src})
    assert {(x.kind.value, x.symbol_id, x.new_symbol_id) for x in c} == {
        ("moved", "a.py", "pkg/a.py"), ("moved", "a.py::Calc", "pkg/a.py::Calc"), ("moved", "a.py::Calc.run", "pkg/a.py::Calc.run")}  # fmt: skip
    c = changes(repo, {"pkg/a.py": src}, {"pkg/a.py": src.replace("Calc", "Calculator")})
    assert {(x.kind.value, x.symbol_id) for x in c} == {("renamed", "pkg/a.py::Calc"), ("renamed", "pkg/a.py::Calc.run")}


def test_endpoint_config_table_and_package_changes(repo):
    c = changes(repo, {
        "m.py": "import os\n@app.get('/a')\ndef a(x): return 1\ndef p(): return os.getenv('P', '1')\n",
        "s.sql": "CREATE TABLE t (id INT, name TEXT);", "requirements.txt": "flask==1\n",
    }, {
        "m.py": "import os\n@app.get('/b')\ndef a(x): return 1\ndef p(): return os.getenv('P', '2')\n",
        "s.sql": "CREATE TABLE t (id INT);", "requirements.txt": "flask==2\n",
    })  # fmt: skip
    got = {(x.kind.value, x.symbol_id): x.breaking for x in c}
    assert got[("removed", "endpoint:GET /a")] is True and got[("added", "endpoint:GET /b")] is False
    assert got[("fields", "table:t")] is True and ("value", "package:flask") in got and ("value", "config:P") in got


def test_method_changes_do_not_touch_the_class(repo):
    before = "class A:\n    def f(self): return 1\n    def g(self): return 1\n"
    assert one(repo, before, before.replace("g(self): return 1", "g(self): return 2")).symbol_id == "m.py::A.g"
    c = one(repo, before, before + "    def h(self): return 3\n")
    assert (c.kind.value, c.symbol_id) == ("added", "m.py::A.h")


def test_raised_exceptions_are_explained(repo):
    before = "def find(db, k):\n    return db.get(k)\n"
    after = "def find(db, k):\n    if k not in db:\n        raise CustomerNotFound(k)\n    return db.get(k)\n"
    c = one(repo, before, after)
    assert (c.kind.value, c.breaking) == ("body", None) and c.detail.startswith("now raises CustomerNotFound")
    assert c.after == "find(db, k) raises CustomerNotFound" and c.before == "find(db, k)"
    c = one(repo, after, after.replace("CustomerNotFound", "KeyError"))
    assert c.detail == "now raises KeyError and no longer raises CustomerNotFound"
    kinds = {x.kind.value: x for x in changes(repo, before, after.replace("(db, k)", "(db, k) -> Customer"))}
    assert set(kinds) == {"signature", "body"} and "CustomerNotFound" in kinds["body"].detail and "return type" in kinds["signature"].detail


def test_raising_a_variable_reports_its_type(repo):
    s = repo.commit({"m.py": "def f(x, given):\n    try:\n        x()\n    except errors.Bad as e:\n        raise e\n    err = ValueError('q')\n    if x:\n        raise err\n    raise given\n"})
    assert s.nodes["m.py::f"].signature.raises == ["errors.Bad", "ValueError"]


def test_unreadable_code_is_not_deleted_code(repo):
    a = repo.commit({"m.py": "def f(a): return 1\ndef g(a): return 2\n", "u.py": "from m import f\n"})
    b = repo.commit({"m.py": "def f(a:: return 1\n)\ndef g(a): return 2\n"})
    got = [c for c in repo.engine.diff(a, b).changes if c.symbol_id.startswith("m.py")]
    assert not [c for c in got if c.kind.value in ("removed", "renamed", "moved") or c.breaking]
    assert any(c.symbol_id == "m.py" and "syntax error" in c.detail for c in got)
    back = repo.engine.diff(b, a).changes
    assert not [c for c in back if c.breaking]


@pytest.mark.parametrize("old,new", [
    ("TIMEOUT = 30\n", "PORT = 30\n"), ("DEBUG = False\n", "CACHE = False\n"),
    ("class NotFound(Exception): pass\n", "class Timeout(Exception): pass\n"),
    ("class A:\n    def on_open(self): pass\n", "class A:\n    def on_close(self): pass\n"),
])  # fmt: skip
def test_equal_trivial_values_are_not_a_rename(repo, old, new):
    assert {c.kind.value for c in changes(repo, {"m.py": old}, {"m.py": new})} == {"removed", "added"}


def test_a_small_rename_is_found_through_its_users(repo):
    got = changes(repo, {"m.py": "LIMIT = 30\n", "u.py": "from m import LIMIT\ndef f(): return LIMIT\n"},
                    {"m.py": "MAXIMUM = 30\n", "u.py": "from m import MAXIMUM\ndef f(): return MAXIMUM\n"})  # fmt: skip
    assert [(c.symbol_id, c.new_symbol_id) for c in got if c.kind.value == "renamed"] == [("m.py::LIMIT", "m.py::MAXIMUM")]


@pytest.mark.parametrize("old,new,breaking", [
    ("def f(a, *args): pass", "def f(a, b=1, *args): pass", None),
    ("def f(d, /): pass", "def f(*, d=1): pass", True),
    ("def f(*, b): pass", "def f(b, /): pass", True),
    ("def f(**kw): pass", "def f(a=1, **kw): pass", None),
    ("def f(a): pass", "def f(a, *, b=1, **kw): pass", False),
    ("@dataclass\nclass D:\n    a: int\n    b: int = 1", "@dataclass\nclass D:\n    a: int\n    c: int = 0\n    b: int = 1", True),
    ("@dataclass(kw_only=True)\nclass D:\n    a: int\n    b: int = 1", "@dataclass(kw_only=True)\nclass D:\n    a: int\n    c: int = 0\n    b: int = 1", False),
    ("@dataclass\nclass D:\n    a: int\n@dataclass\nclass E(D):\n    z: int = 1", "@dataclass\nclass D:\n    a: int\n    b: int = 1\n@dataclass\nclass E(D):\n    z: int = 1", None),
])  # fmt: skip
def test_not_breaking_is_said_only_when_certain(repo, old, new, breaking):
    got = [c for c in changes(repo, {"m.py": old + "\n"}, {"m.py": new + "\n"}) if c.kind.value in ("signature", "fields")]
    assert [c.breaking for c in got] == [breaking], got


def test_an_added_override_changes_what_runs(repo):
    got = changes(repo, {"m.py": "class A:\n    def go(self): return 1\nclass B(A):\n    x = 1\n"}, {"m.py": "class A:\n    def go(self): return 1\nclass B(A):\n    x = 1\n    def go(self): return 2\n"})
    [c] = [c for c in got if c.kind.value == "added"]
    assert c.breaking is None and "m.py::A.go" in c.detail


def test_destructured_key_is_not_a_rename(repo):
    [c] = [c for c in changes(repo, {"m.ts": "export function f({ a }: P) {}\n"}, {"m.ts": "export function f({ b: a }: P) {}\n"}) if c.kind.value == "signature"]
    assert c.breaking is None
