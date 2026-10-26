from shopkit.orders import place_order
from shopkit.refunds import refund, refunded_amount


def test_refund(conn, ada):
    order_id = place_order(conn, ada, {"MUG": 1})
    assert refund(conn, order_id).status == "paid"
    assert refunded_amount(conn, order_id) == 12.00
