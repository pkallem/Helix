from shopkit import api
from shopkit.customers import add_customer, find_customer


def test_split(conn):
    c = add_customer(conn, "grace@example.com", "Grace Brewster Hopper")
    assert (c.first_name, c.last_name, c.name) == ("Grace", "Brewster Hopper", "Grace Brewster Hopper")
    assert find_customer(conn, "grace@example.com") == c
    assert api.get_customer(conn, "grace@example.com")[1]["name"] == "Grace Brewster Hopper"


def test_single_name(conn):
    c = add_customer(conn, "cher@example.com", "Cher")
    assert (c.first_name, c.last_name, c.name) == ("Cher", "", "Cher")


def test_columns(conn):
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(customers)")}
    assert {"first_name", "last_name"} <= cols and "name" not in cols
