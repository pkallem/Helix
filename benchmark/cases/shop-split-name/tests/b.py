from shopkit.customers import add_customer
from shopkit.orders import place_order
from shopkit.reports import top_customers


def test_top_customers(conn, ada):
    bob = add_customer(conn, "bob@example.com", "Bob Stone")
    zoe = add_customer(conn, "zoe@example.com", "Zoe Young")
    for customer, n in ((ada, 1), (bob, 3), (zoe, 1)):
        for _ in range(n):
            place_order(conn, customer, {"PEN": 1})
    assert [tuple(r) for r in top_customers(conn)] == [("Bob Stone", 3), ("Ada Lovelace", 1), ("Zoe Young", 1)]
    assert len(top_customers(conn, limit=1)) == 1
