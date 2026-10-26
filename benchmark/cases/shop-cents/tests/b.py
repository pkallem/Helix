from shopkit.orders import place_order
from shopkit.shipping import shipping_cost


def test_small_order_pays(conn, ada):
    assert shipping_cost(conn, place_order(conn, ada, {"PEN": 2})) == 4.95


def test_big_order_is_free(conn, ada):
    assert shipping_cost(conn, place_order(conn, ada, {"LAMP": 1})) == 0


def test_boundary(conn, ada):
    assert shipping_cost(conn, place_order(conn, ada, {"PEN": 4, "MUG": 3})) == 4.95
    assert shipping_cost(conn, place_order(conn, ada, {"PEN": 1, "MUG": 4})) == 0
