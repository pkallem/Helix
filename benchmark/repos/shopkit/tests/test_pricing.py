from shopkit.orders import place_order
from shopkit.pricing import bulk_discount, line_total, order_total


def test_bulk_discount():
    assert [bulk_discount(q) for q in (1, 10, 50)] == [0.0, 0.10, 0.25]


def test_line_total():
    assert line_total(2.50, 10) == 22.50


def test_order_total(conn, ada):
    order_id = place_order(conn, ada, {"PEN": 2, "MUG": 1})
    assert order_total(conn, order_id) == 17.00
