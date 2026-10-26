from shopkit.late import refund_late_orders
from shopkit.orders import order_status, place_order
from shopkit.refunds import refunded_amount

DAY = 86400


def test_unapproved_refund_is_not_reported_as_paid(conn, ada):
    small = place_order(conn, ada, {"MUG": 1}, now=0)
    large = place_order(conn, ada, {"LAMP": 2}, now=0)
    assert list(refund_late_orders(conn, now=20 * DAY)) == [small]
    assert refunded_amount(conn, large) == 0
    assert order_status(conn, large) != "closed"
