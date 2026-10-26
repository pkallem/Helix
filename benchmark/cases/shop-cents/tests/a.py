from shopkit import api
from shopkit.orders import place_order
from shopkit.pricing import line_total, order_total
from shopkit.refunds import refund, refunded_amount
from shopkit.reports import revenue


def test_cents(conn, ada):
    order_id = place_order(conn, ada, {"PEN": 10, "MUG": 1})
    assert line_total(2.50, 10) == 2250
    assert order_total(conn, order_id) == 3450
    assert isinstance(order_total(conn, order_id), int)


def test_other_modules_still_use_dollars(conn, ada):
    order_id = place_order(conn, ada, {"MUG": 2})
    assert revenue(conn) == 24.00
    assert refund(conn, order_id).amount == 24.00
    assert refunded_amount(conn, order_id) == 24.00
    assert api.post_order(conn, {"email": "ada@example.com", "items": {"MUG": 2}})[1]["total"] == "24.00"
