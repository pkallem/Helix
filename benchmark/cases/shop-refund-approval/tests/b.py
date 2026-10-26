from shopkit.late import refund_late_orders
from shopkit.orders import order_status, place_order, set_status
from shopkit.refunds import refunded_amount

DAY = 86400


def test_late_orders_are_refunded(conn, ada):
    late = place_order(conn, ada, {"MUG": 1}, now=0)
    shipped = place_order(conn, ada, {"PEN": 1}, now=DAY)
    set_status(conn, shipped, "shipped")
    recent = place_order(conn, ada, {"PEN": 1}, now=10 * DAY)
    done = place_order(conn, ada, {"PEN": 1}, now=0)
    set_status(conn, done, "delivered")
    assert list(refund_late_orders(conn, now=20 * DAY)) == [late, shipped]
    assert order_status(conn, late) == "closed" and refunded_amount(conn, late) == 12.00
    assert order_status(conn, recent) == "open" and order_status(conn, done) == "delivered"
