from shopkit.orders import place_order
from shopkit.pricing import order_total
from shopkit.shipping import shipping_cost


def test_threshold_is_dollars(conn, ada):
    order_id = place_order(conn, ada, {"MUG": 4})
    assert order_total(conn, order_id) == 4800
    assert shipping_cost(conn, order_id) == 4.95
