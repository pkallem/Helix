from shopkit.orders import place_order
from shopkit.reports import low_stock, revenue


def test_revenue(conn, ada):
    place_order(conn, ada, {"MUG": 1})
    place_order(conn, ada, {"PEN": 2})
    assert revenue(conn) == 17.00


def test_low_stock(conn):
    assert low_stock(conn) == ["LAMP"]
