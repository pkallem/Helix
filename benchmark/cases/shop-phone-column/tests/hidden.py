from shopkit.customers import add_customer
from shopkit.reports import inactive_customers


def test_report_with_phones(conn):
    add_customer(conn, "bob@example.com", "Bob", phone="555-1")
    assert inactive_customers(conn) == ["bob@example.com"]
