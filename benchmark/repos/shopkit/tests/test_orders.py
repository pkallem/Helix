import pytest

from shopkit import catalog
from shopkit.errors import InvalidOrder, OutOfStock
from shopkit.orders import order_status, place_order, set_status


def test_place_order_takes_stock(conn, ada):
    order_id = place_order(conn, ada, {"PEN": 3})
    assert order_status(conn, order_id) == "open"
    assert conn.execute("SELECT stock FROM products WHERE sku = 'PEN'").fetchone()["stock"] == 97


def test_out_of_stock(conn, ada):
    with pytest.raises(OutOfStock):
        place_order(conn, ada, {"LAMP": 6})


def test_empty_order(conn, ada):
    with pytest.raises(InvalidOrder):
        place_order(conn, ada, {})


def test_status(conn, ada):
    order_id = place_order(conn, ada, {"PEN": 1})
    set_status(conn, order_id, "shipped")
    assert order_status(conn, order_id) == "shipped"


def test_unknown_price(conn):
    with pytest.raises(KeyError):
        catalog.price_of(conn, "NOPE")
