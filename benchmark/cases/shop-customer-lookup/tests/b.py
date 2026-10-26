from shopkit.checkout import checkout_guest
from shopkit.pricing import order_total


def owner(conn, order_id):
    return conn.execute(
        "SELECT email FROM customers JOIN orders ON customers.id = customer_id WHERE orders.id = ?", (order_id,)
    ).fetchone()["email"]


def test_new_guest_gets_an_account(conn):
    order_id = checkout_guest(conn, "Eve@example.com", "Eve", {"PEN": 2})
    assert owner(conn, order_id) == "eve@example.com"
    assert order_total(conn, order_id) == 5.00


def test_known_email_reuses_the_account(conn, ada):
    checkout_guest(conn, "ada@example.com", "Someone", {"PEN": 1})
    assert conn.execute("SELECT COUNT(*) AS n FROM customers").fetchone()["n"] == 1
