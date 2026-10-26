from shopkit.customers import add_customer
from shopkit.orders import place_order
from shopkit.reports import top_customers


def test_report_after_split(conn):
    cher = add_customer(conn, "cher@example.com", "Cher")
    assert cher.first_name == "Cher"
    place_order(conn, cher, {"PEN": 1})
    assert [tuple(r) for r in top_customers(conn)] == [("Cher", 1)]
