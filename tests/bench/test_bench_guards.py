"""The rule by which study W4 takes self-skipping conditions out of generated tests."""

import ast

import pytest

from helix.bench.guards import unguard


def same(a: str, b: str) -> bool:
    return ast.dump(ast.parse(a)) == ast.dump(ast.parse(b))


GUARDS = {
    "attribute": ('def test_1():\n    b = Book()\n    if not hasattr(b, "note"):\n        return\n    assert b.note(1) == 2\n',
                  "def test_1():\n    b = Book()\n    assert b.note(1) == 2\n"),
    "inside a condition": ('def test_1():\n    if hasattr(b, "note"):\n        assert b.note(1) == 2\n', "def test_1():\n    assert b.note(1) == 2\n"),
    "file": ('def test_1():\n    if not os.path.exists("a/b.html"):\n        return\n    assert f() == 1\n', "def test_1():\n    assert f() == 1\n"),
    "path object": ('def test_1():\n    if not (Path("a") / "b.html").exists():\n        return\n    assert f() == 1\n', "def test_1():\n    assert f() == 1\n"),
    "import with a default": ("try:\n    from a import h\nexcept ImportError:\n    h = None\ndef test_1():\n    if h is None:\n        return\n    assert h.f() == 1\n",
                              "from a import h\ndef test_1():\n    assert h.f() == 1\n"),
    "import with a flag": ("try:\n    import h\n    HAVE = True\nexcept ImportError:\n    HAVE = False\ndef test_1():\n    if not HAVE:\n        return\n    assert h.f() == 1\n",
                           "import h\nHAVE = True\ndef test_1():\n    assert h.f() == 1\n"),
    "import that skips": ("def test_1():\n    try:\n        from a import h\n    except ImportError:\n        return\n    assert h() == 1\n",
                          "def test_1():\n    from a import h\n    assert h() == 1\n"),
    "constant in a listing": ('def test_1():\n    if "locker" not in codes():\n        return\n    assert q() == 1\n', "def test_1():\n    assert q() == 1\n"),
    "parameter": ('def test_1():\n    if "tz" not in inspect.signature(f).parameters:\n        return\n    assert f(tz=1) == 1\n', "def test_1():\n    assert f(tz=1) == 1\n"),
    "name that holds the answer": ('def test_1():\n    old = not hasattr(b, "note")\n    if old:\n        return\n    assert b.note() == 1\n',
                                   'def test_1():\n    old = not hasattr(b, "note")\n    assert b.note() == 1\n'),
    "helper and two branches": (
        "def there():\n    try:\n        return calc('2x', x=3) == 6\n    except Exception:\n        return False\n"
        "def test_1():\n    if there():\n        assert calc('a(1)', a=2) == 2\n    else:\n        try:\n            calc('a(1)', a=2)\n        except NameError:\n            return\n        assert False\n",
        "def there():\n    try:\n        return calc('2x', x=3) == 6\n    except Exception:\n        return False\ndef test_1():\n    assert calc('a(1)', a=2) == 2\n"),
    "several at once": ('def test_1():\n    if not hasattr(a, "x") or not hasattr(b, "y"):\n        return\n    assert a.x == b.y\n', "def test_1():\n    assert a.x == b.y\n"),
    "in an expression": ('def test_1():\n    n = a.x() if hasattr(a, "x") else 3\n    assert n == 3\n', "def test_1():\n    n = a.x()\n    assert n == 3\n"),
    "in an assertion": ('def test_1():\n    assert not hasattr(a, "x") or a.x() == 3\n', "def test_1():\n    assert a.x() == 3\n"),
    "pytest.skip": ('def test_1():\n    if not hasattr(a, "x"):\n        pytest.skip("no x")\n    assert a.x() == 3\n', "def test_1():\n    assert a.x() == 3\n"),
    "inside a with": ('def test_1():\n    with t() as d:\n        if hasattr(a, "x"):\n            assert a.x(d) == 3\n', "def test_1():\n    with t() as d:\n        assert a.x(d) == 3\n"),
}  # fmt: skip


@pytest.mark.parametrize("name", GUARDS)
def test_guard_is_taken_out(name):
    code, wanted = GUARDS[name]
    got = unguard(code)
    assert got.removed and not got.left
    assert same(got.code, wanted), got.code


TESTED = {
    "a result": "def test_1():\n    r = f(1)\n    if r is None:\n        return\n    assert r == 2\n",
    "a comparison": "def test_1():\n    if total(o) == 1000:\n        assert free(o)\n    else:\n        assert not free(o)\n",
    "a call with arguments": 'def test_1():\n    if "a" not in parse("a b"):\n        return\n    assert parse("a b")[0] == "a"\n',
    "a name from the input": "def test_1():\n    if n not in codes():\n        return\n    assert q(n) == 1\n",
    "existence is asserted": 'def test_1():\n    assert hasattr(b, "note")\n    assert "x" in codes()\n    assert os.path.exists("a")\n',
    "the feature should be gone": 'def test_1():\n    if not hasattr(m, "old"):\n        return\n    assert False, "old is still there"\n',
    "gone, the other way round": 'def test_1():\n    if hasattr(m, "old"):\n        raise AssertionError("old is still there")\n',
    "the import should fail": "def test_1():\n    try:\n        import old\n    except ImportError:\n        return\n    assert False\n",
    "an expected error": "def test_1():\n    try:\n        f(1)\n    except AttributeError:\n        return\n    assert False\n",
    "stops when it exists": 'def test_1():\n    if hasattr(m, "new"):\n        return\n    assert f() == 1\n',
    "a file the program wrote": "def test_1():\n    save(p)\n    if not os.path.exists(p):\n        return\n    assert open(p).read() == 'x'\n",
    "a name that changes": 'def test_1():\n    ok = hasattr(m, "x")\n    ok = f(ok)\n    if not ok:\n        return\n    assert m.x == 1\n',
    "a helper with an argument": "def ok(x):\n    try:\n        return f(x)\n    except ValueError:\n        return False\ndef test_1():\n    if not ok(3):\n        return\n    assert g(3)\n",
    "part of an assertion": 'def test_1():\n    assert hasattr(m, "x") and m.x == 1\n    assert hasattr(m, "x") or m.y == 1\n',
    "not Python": "def test_1(:\n",
    "no condition": "# kept to the letter\ndef test_1():\n    assert f( 1 )==2\n",
}


@pytest.mark.parametrize("name", TESTED)
def test_condition_that_is_tested_stays(name):
    got = unguard(TESTED[name])
    assert got.code == TESTED[name] and not got.removed


def test_early_exits_that_stay_are_listed():
    assert unguard(TESTED["a result"]).left == ["if r is None"]
    assert unguard(TESTED["an expected error"]).left == ["try: f(1)"]
    assert unguard(TESTED["the feature should be gone"]).left == ["if not hasattr(m, 'old')"]
    assert unguard(TESTED["no condition"]).left == []
