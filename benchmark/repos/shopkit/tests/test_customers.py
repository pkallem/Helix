from shopkit.customers import close_account, find_customer


def test_find_customer_ignores_case(conn, ada):
    assert find_customer(conn, " ADA@example.com ") == ada


def test_unknown_customer(conn):
    assert find_customer(conn, "nobody@example.com") is None


def test_close_account(conn, ada):
    close_account(conn, ada)
    assert conn.execute("SELECT closed FROM customers").fetchone()["closed"] == 1
