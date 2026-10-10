"""What an edit does, judged from the statements that changed."""

import textwrap

import pytest

from helix.conflict import compat, effects, sqltext

BASE = """
def close(ledger, day, note=None):
    seen = {}
    total = 0
    for row in ledger.rows:
        total += row.amount
    seen["rows"] = len(ledger.rows)
    if total < 0:
        label = "loss"
    else:
        label = "gain"
    ledger.mark(day)
    return Report(total, label, seen)
"""


def edit(*pairs, base=BASE):
    for old, new in pairs:
        assert base.count(old) == 1, old
        base = base.replace(old, new)
    return base


@pytest.mark.parametrize("a, b, low, high", [
    # different keys of one mapping, different arms of one if, a log line
    (('seen["rows"]', 'seen["days"] = 1\n    seen["rows"]'), ("    ledger.mark(day)", '    seen["who"] = note\n    ledger.mark(day)'), 0, 0.2),
    (('label = "loss"', 'label = "deficit"'), ('label = "gain"', 'label = "surplus"'), 0, 0.2),
    (("    total = 0", '    log.info("closing")\n    total = 0'), ("total += row.amount", "total += row.amount * row.rate"), 0, 0.2),
    # one variable, directly and through unchanged code
    (("total += row.amount", "total += row.amount * 100"), ("if total < 0:", "if total < -5:"), 0.9, 1),
    (("total += row.amount", "total += row.amount * 100"), ('label = "gain"', 'label = f"gain {total}"'), 0.9, 1),
    (("total = 0", "total = ledger.carry"), ("return Report(total, label, seen)", "return Report(total, label.upper(), seen)"), 0.9, 1),
    # leaving early, one statement twice, one object in some order
    (("    seen = {}", "    if not ledger.rows:\n        return None\n    seen = {}"), ("    ledger.mark(day)", "    ledger.mark(day)\n    ledger.save()"), 0.3, 0.6),
    (("return Report(total, label, seen)", "return Report(total, label)"), ("return Report(total, label, seen)", "return Report(-total, label, seen)"), 1, 1),
    (("    ledger.mark(day)", "    ledger.mark(day)\n    ledger.save()"), ("    total = 0", "    ledger.lock()\n    total = 0"), 0.3, 0.6),
])
def test_interaction_of_two_edits(a, b, low, high):
    x, y = edit(a), edit(b)
    for pair in ((x, y), (y, x)):
        value, why = effects.interaction(BASE, *pair)
        assert low <= value <= high, why


def test_renamed_local_used_by_the_other_side():
    a = BASE.replace("total", "balance")
    b = edit(("    ledger.mark(day)", "    ledger.check(total)\n    ledger.mark(day)"))
    assert effects.interaction(BASE, a, b) == (1.0, "one removed or renamed `total`, which the code of the other uses")


def test_unreadable_source_gives_no_verdict():
    assert effects.interaction(BASE, "def f(:", BASE) is None and effects.behaviour("x = 1", BASE) is None


OLD = """
def find(conn, name):
    row = conn.execute("SELECT id, name FROM pets WHERE name = ?", (name,)).fetchone()
    if row is None:
        return None
    return Pet(row["id"], row["name"])
"""


def test_additions_a_caller_cannot_notice():
    new = """
    def find(conn, name, *, strict=False, limit=None):
        \"\"\"Look a pet up.\"\"\"
        logger.debug("looking for %s", name)
        row = conn.execute("SELECT id, name, colour FROM pets WHERE name = ?", (name,)).fetchone()
        if strict and row is None:
            raise Missing(name)
        if limit is not None:
            row = row[:limit]
        if row is None:
            return None
        return Pet(row["id"], row["name"], row["colour"])
    """
    assert effects.behaviour(OLD, new, frozenset({"Pet"})).intact
    # without knowing that Pet gained a field, the further argument is a change of the result
    assert effects.behaviour(OLD, new).returns


def test_what_a_caller_can_notice():
    e = effects.behaviour(OLD, OLD.replace("return None", "raise Missing(name)"))
    assert (e.raised, e.none_gone, e.none_new) == (["Missing"], True, False)
    e = effects.behaviour(OLD, OLD.replace("WHERE name = ?", "WHERE name LIKE ?"))
    assert e.returns and not e.raised
    e = effects.behaviour(OLD, OLD.replace("    row = conn", "    conn.commit()\n    row = conn"))
    assert e.effects and not e.returns


@pytest.mark.parametrize("old, new, same", [
    ("return [x for x in xs]", "return sorted(xs)", True),
    ("return [x for x in xs]", "return (x for x in xs)", False),
    ("return list(xs)", "for x in xs:\n        yield x", False),
    ("return len(xs) * 60", "return timedelta(minutes=len(xs))", False),
    ("return (1, 2)", "return Pair(1, 2)", True),
    ("return (1, 2)", "return Box(1, 2)", False),
    ("return load(xs)", "return xs.first()", None),
])
def test_kind_of_result(old, new, same):
    e = effects.behaviour(f"def f(xs):\n    {old}\n", f"def f(xs):\n    {new}\n", classes={"Pair": "tuple", "Box": ""})
    assert e.same_kind is same


def test_adapted_caller():
    old = "def g(x):\n    return total(x) + 1\n"
    assert effects.adapted(old, "def g(x):\n    return total(x) / 100 + 1\n", "total")
    assert not effects.adapted(old, "def g(x):\n    log.info(x)\n    return total(x) + 1\n", "total")
    assert not effects.adapted(old, "def g(x):\n    return total(x, tax=2) + 1\n", "total")


@pytest.mark.parametrize("body, result", [
    ("f()", set()),
    ("if f():\n        pass", {"truth"}),
    ("return f() is None", {"none"}),
    ("v = f()\n    return v + 1", {"arithmetic"}),
    ("v = f()\n    if v is None:\n        return\n    for x in v:\n        pass", {"none", "iterate"}),
    ("a, b = f()", {"unpack"}),
    ("return f().name", {"attribute"}),
    ("return [k for k in f()]", {"iterate"}),
    ("return 'x' in f()", {"contains"}),
    ("send(f())", {"passed"}),
    ("return len(f())", {"iterate"}),
    ("return f'{f()}'", {"format"}),
])
def test_use_of_a_result(body, result):
    [c] = compat.uses(f"def g():\n    {body}\n", "python", "f").calls
    assert c.result == result


def test_return_type_matters_by_use():
    effect = compat.return_effect
    assert effect("float", "int", set()) == 0
    assert effect("float", "int", {"truth"}) < effect("float", "int", {"compare"}) == 1
    assert effect("Optional[Pet]", "Pet", {"attribute"}) == 0 < effect("Optional[Pet]", "Pet", {"none"})
    assert effect("Pet", "Pet | None", {"attribute"}) == 1 > effect("Pet", "Pet | None", {"none", "attribute"}) > 0
    assert effect("List[int]", "list[int]", {"iterate"}) == effect("Union[A, None]", "Optional[A]", {"item"}) == 0
    assert effect("dict[str, int]", "dict[str, str]", {"item"}) == 1


def test_sql_columns():
    join = "SELECT p.name AS label, COUNT(v.id) FROM pets p JOIN visits v ON v.pet = p.id WHERE cost > 3 ORDER BY label"
    got = sqltext.columns(join)
    assert got["pets", "name"] == got["visits", "pet"] == 1 and got["pets", "cost"] == got["visits", "cost"] == 0.5
    assert not {c for _, c in got} & {"label", "count", "p"}
    assert sqltext.columns("UPDATE pets SET name = 'colour' WHERE id = :id") == {("pets", "name"): 1, ("pets", "id"): 1}
    assert sqltext.tables("CREATE TABLE IF NOT EXISTS pets (id INTEGER, price DECIMAL(8, 2) NOT NULL, UNIQUE (id))") == {
        "pets": {"id": "INTEGER", "price": "DECIMAL(8, 2) NOT NULL"}}
    assert sqltext.inserted("INSERT INTO pets (id, name) VALUES (?, ?)") == ("pets", {"id", "name"})
    assert sqltext.everything("SELECT * FROM pets", "pets") and not sqltext.everything("SELECT COUNT(*) FROM pets", "pets")


@pytest.mark.parametrize("old, new, grown", [
    ("SELECT a FROM t WHERE b = ?", "SELECT a, c FROM t WHERE b = ?", True),
    ("SELECT a FROM t WHERE b = ?", "SELECT a, c FROM t WHERE b > ?", False),
    ("INSERT INTO t (a) VALUES (?)", "INSERT INTO t (a, b) VALUES (?, ?)", True),
    ("INSERT INTO t (a) VALUES (?)", "INSERT INTO u (a, b) VALUES (?, ?)", False),
    ("CREATE TABLE t (a TEXT)", "CREATE TABLE t (a TEXT, b TEXT NOT NULL DEFAULT '')", True),
    ("CREATE TABLE t (a TEXT)", "CREATE TABLE t (a TEXT, b TEXT NOT NULL)", False),
    ("CREATE TABLE t (a TEXT)", "CREATE TABLE t (a INTEGER)", False),
])
def test_sql_that_only_grows(old, new, grown):
    assert sqltext.extends(old, new) is grown


def test_class_growth():
    old = textwrap.dedent("""
        @dataclass
        class Pet:
            id: int
        """)
    assert effects.class_extends(old, old + "    colour: str = ''\n    def hi(self): ...\n")
    assert not effects.class_extends(old, old + "    colour: str\n")
    assert not effects.class_extends(old, old.replace("@dataclass", "@dataclass(frozen=True)"))
