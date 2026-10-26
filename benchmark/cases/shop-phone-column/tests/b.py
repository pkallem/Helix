from shopkit.customers import add_customer, close_account
from shopkit.orders import place_order
from shopkit.reports import inactive_customers


def test_inactive(conn, ada):
    add_customer(conn, "zed@example.com", "Zed")
    add_customer(conn, "bob@example.com", "Bob")
    close_account(conn, add_customer(conn, "gone@example.com", "Gone"))
    place_order(conn, ada, {"PEN": 1})
    assert inactive_customers(conn) == ["bob@example.com", "zed@example.com"]
