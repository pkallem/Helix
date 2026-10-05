"""Columns in raw SQL, and schema changes that remove them."""

import random
from textwrap import dedent

import pytest

from helix.genome.analyzers.sql import read, schema_changes

SCHEMA = {
    "db/001.sql": "CREATE TABLE customers (id INT PRIMARY KEY, name TEXT, age INT);\nCREATE TABLE orders (id INT, customer_id INT REFERENCES customers, total INT);\n"
}


def cols(snap, src, table):
    """{column: (how, provenance, missing)} on the edge from src to the table."""
    es = [e for e in snap.edges if (e.src, e.dst, e.kind.value) == (src, f"table:{table}", "uses_model")]
    assert len(es) == 1, [(e.src, e.dst) for e in snap.edges if e.kind.value == "uses_model"]
    return {c["column"]: (c["how"], c["provenance"], c.get("missing", False)) for c in es[0].attrs["columns"]}


def seen(text):
    q = read(text)
    return {(tuple(c[0]), c[1], c[2], c[4]) for c in q["columns"]}, set(q["tables"]), q["partial"]


@pytest.mark.parametrize("text,columns,tables", [
    ("SELECT c.name, o.total AS t, count(*) FROM customers c JOIN public.orders AS o ON o.cid = c.id WHERE c.age > 3 ORDER BY t",
     {("customers", "name", "select"), ("orders", "total", "select"), ("customers", "age", "where"), ("orders", "cid", "join"), ("customers", "id", "join")}, {"customers", "orders"}),
    ("INSERT INTO t (a, b) VALUES (1, 2) ON CONFLICT (a) DO UPDATE SET b = excluded.b WHERE t.d > 0 RETURNING id",
     {("t", "a", "insert"), ("t", "b", "insert"), ("t", "a", "conflict"), ("t", "b", "update"), ("t", "d", "where"), ("t", "id", "returning")}, {"t"}),
    ("INSERT INTO t VALUES (1, 2)", {("t", "*", "insert")}, {"t"}),
    ("UPDATE users u SET name = :n, age = age + 1 WHERE u.id = 1",
     {("users", "name", "update"), ("users", "age", "update"), ("users", "id", "where")}, {"users"}),
    ("DELETE FROM users WHERE id = $1", {("users", "id", "where")}, {"users"}),
    ("WITH q AS (SELECT id FROM users WHERE a = 1) SELECT q.id FROM q", {("users", "id", "select"), ("users", "a", "where")}, {"users"}),
    ("SELECT CASE WHEN x IS NULL THEN 'name' ELSE y END z, CAST(w AS int), v::text, extract(year FROM d) FROM t GROUP BY z",
     {("t", c, "select") for c in "xywvd"}, {"t"}),
    ("SELECT a FROM t1 UNION SELECT b FROM t2", {("t1", "a", "select"), ("t2", "b", "select")}, {"t1", "t2"}),
])  # fmt: skip
def test_reading_statements(text, columns, tables):
    got, names, partial = seen(text)
    assert {(c[0], col, how) for c, col, how, _ in got} == columns and all(len(c) == 1 for c, *_ in got)
    assert (names, partial) == (tables, False)


def test_unqualified_columns_name_every_candidate():
    got, _, _ = seen("SELECT name FROM customers c JOIN orders o ON o.cid = c.id")
    assert (("customers", "orders"), "name", "select", "many") in got


@pytest.mark.parametrize("text", ["select an option from the list", "Update the docs", "from a import b", "SELECT"])
def test_prose_uses_no_table_of_the_repository(repo, text):
    s = repo.commit({**SCHEMA, "m.py": f"X = '{text}'\n"})
    assert not [e for e in s.edges if e.src.startswith("m.py") and e.kind.value == "uses_model"]


def test_dropped_column_meets_its_reader(repo):
    a = repo.commit({**SCHEMA, "r.py": """
        def names(db):
            return db.execute(
                "SELECT c.name, o.total "
                "FROM customers c JOIN orders o ON o.customer_id = c.id")
    """})  # fmt: skip
    assert cols(a, "r.py::names", "customers") == {"name": ("select", "resolver", False), "id": ("join", "resolver", False)}
    [e] = [e for e in a.edges if (e.src, e.dst) == ("r.py::names", "table:customers")]
    assert [c["line"] for c in e.attrs["columns"]] == [3, 4] and e.provenance.value == "resolver"
    b = repo.commit({"db/002.sql": "ALTER TABLE customers DROP COLUMN name, ADD COLUMN full_name TEXT;\n"})
    [c] = [c for c in repo.engine.diff(a, b).changes if c.symbol_id == "table:customers"]
    assert (c.kind.value, c.breaking) == ("fields", True) and "removed name" in c.detail
    assert cols(b, "r.py::names", "customers")["name"] == ("select", "heuristic", True)
    assert [i.symbol_id for i in repo.engine.impact(b, ["table:customers"]) if i.symbol_id.startswith("r.py")] == ["r.py::names"]


def test_what_is_not_certain_says_so(repo):
    s = repo.commit({**SCHEMA, "r.py": '''
        def star(db): db.execute("SELECT * FROM customers")
        def two(db): db.execute("SELECT name, id FROM customers, orders")
        def built(db, w): db.execute(f"SELECT name FROM customers WHERE {w}")
        def fmt(db, w): db.execute("SELECT name FROM customers WHERE {}".format(w))
        def percent(db, w): db.execute("SELECT name FROM customers WHERE %s" % w)
        def said(log): log.info("Update the menu set by default from customers")
        def grown(db, w):
            q = "SELECT name FROM customers"
            if w:
                q += " WHERE age > 3"
            db.execute(q)
        def plain(db): db.execute("""
            SELECT
                name
            FROM customers""")
    '''})  # fmt: skip
    assert cols(s, "r.py::star", "customers") == {"*": ("select", "heuristic", False)}
    assert cols(s, "r.py::two", "customers") == {"name": ("select", "heuristic", False), "id": ("select", "heuristic", False)}
    assert set(cols(s, "r.py::two", "orders")) == {"id"}
    for f in ("built", "fmt", "percent", "grown"):
        assert cols(s, f"r.py::{f}", "customers")["name"] == ("select", "heuristic", False), f
        [e] = [e for e in s.edges if e.src == f"r.py::{f}" and e.kind.value == "uses_model"]
        assert e.attrs["partial"] and e.provenance.value == "heuristic"
    assert cols(s, "r.py::grown", "customers")["age"] == ("where", "heuristic", False)
    assert all(e.provenance.value == "heuristic" for e in s.edges if e.src == "r.py::said" and e.kind.value == "uses_model")
    [e] = [e for e in s.edges if e.src == "r.py::plain" and e.kind.value == "uses_model"]
    assert e.attrs["columns"][0] == {"column": "name", "line": 14, "how": "select", "provenance": "resolver", "confidence": 0.95}


def test_typescript_strings(repo):
    s = repo.commit({**SCHEMA, "r.ts": """
        export async function a(db: any, x: string) { return db.query('SELECT c.name FROM customers c ' + 'WHERE c.age > $1', [x]); }
        export async function b(sql: any, x: string) { return sql`SELECT name FROM customers WHERE id = ${x}`; }
        export async function c(db: any, x: string) { return db.query(`SELECT name FROM customers WHERE ${x}`); }
    """})  # fmt: skip
    assert cols(s, "r.ts::a", "customers") == {"name": ("select", "resolver", False), "age": ("where", "resolver", False)}
    assert cols(s, "r.ts::b", "customers") == {"name": ("select", "resolver", False), "id": ("where", "resolver", False)}
    assert cols(s, "r.ts::c", "customers") == {"name": ("select", "heuristic", False)}


def test_two_definitions_of_a_table_leave_it_open(repo):
    s = repo.commit({"a.sql": "CREATE TABLE t (a INT);", "b.sql": "CREATE TABLE t (b INT);", "r.py": "def f(db): db.execute('SELECT a FROM t WHERE 1')\n"})
    assert s.nodes["table:t"].attrs["ambiguous_schema"] is True
    assert cols(s, "r.py::f", "t") == {"a": ("select", "heuristic", False)}


def test_migrations_in_code(repo):
    head = "import sqlalchemy as sa\nfrom alembic import op\n"
    files = {
        "v/zz.py": head + "revision = 'r1'\ndown_revision = None\ndef upgrade():\n    op.create_table('users', sa.Column('id', sa.Integer()), sa.Column('name', sa.Text()))\n"
                          "def downgrade():\n    op.drop_table('users')\n",
        "init.py": "def setup(db): db.execute('CREATE TABLE IF NOT EXISTS notes (id INTEGER, body TEXT)')\n",
        "tests/test_x.py": "def test_x(db): db.execute('CREATE TABLE scratch (id INTEGER)')\n",
    }  # fmt: skip
    a = repo.commit(files)
    assert set(a.nodes["table:users"].fields) == {"id", "name"} and set(a.nodes["table:notes"].fields) == {"id", "body"}
    assert "table:scratch" not in a.nodes
    b = repo.commit({"v/aa.py": head + "revision = 'r2'\ndown_revision = 'r1'\ndef upgrade():\n    op.drop_column('users', 'name')\n    op.add_column('users', sa.Column('mail', sa.Text()))\n"
                                       "def downgrade():\n    op.add_column('users', sa.Column('name', sa.Text()))\n"})  # fmt: skip
    assert set(b.nodes["table:users"].fields) == {"id", "mail"}  # by the chain of revisions, not by file name
    [c] = [c for c in repo.engine.diff(a, b).changes if c.symbol_id == "table:users"]
    assert c.breaking and "removed name" in c.detail


def test_broken_sql_is_never_fatal():
    rng = random.Random(5)
    words = "SELECT FROM WHERE JOIN ON ( ) , . * a b t AS ORDER BY UNION INSERT INTO VALUES UPDATE SET DELETE WITH USING CASE END 'x' \" ` $$ -- /* */ ; \0 %s :n ? [ ]"
    for _ in range(4000):
        s = rng.choice(["SELECT ", "UPDATE t SET ", "WITH a AS (", "INSERT INTO t ", "CREATE TABLE t (", "ALTER TABLE t "])
        s += " ".join(rng.choice(words.split()) for _ in range(rng.randint(0, 25)))
        read(s)
        schema_changes(s)
    assert read("SELECT " + "(" * 5000) is None
    q = read("WITH a AS (SELECT x FROM t) (SELECT y FROM a) UNION (SELECT z FROM u) ORDER BY 1")
    assert set(q["tables"]) == {"t", "u"}


def test_down_sections_are_not_replayed():
    ops = schema_changes(dedent("""
        -- +goose Up
        CREATE TABLE a (id int, b text);
        ALTER TABLE a RENAME COLUMN b TO c;
        -- +goose Down
        DROP TABLE a;
    """))
    assert [o["op"] for _, o in ops] == ["create", "rename"]
