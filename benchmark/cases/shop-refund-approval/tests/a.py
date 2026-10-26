from shopkit.orders import place_order
from shopkit.refunds import approve_refund, refund, refunded_amount


def test_small_refund_is_paid(conn, ada):
    order_id = place_order(conn, ada, {"LAMP": 1})
    assert refund(conn, order_id).status == "paid"
    assert refunded_amount(conn, order_id) == 80


def test_large_refund_waits(conn, ada):
    order_id = place_order(conn, ada, {"LAMP": 2})
    r = refund(conn, order_id)
    assert r.status == "pending"
    assert refunded_amount(conn, order_id) == 0
    approve_refund(conn, r.id)
    assert refunded_amount(conn, order_id) == 160
