import pytest

from shopkit import api
from shopkit.config import Settings
from shopkit.customers import find_customer
from shopkit.errors import AuthError, CustomerNotFound, ShopError
from shopkit.sessions import SessionStore


def test_unknown_customer_raises(conn):
    with pytest.raises(CustomerNotFound):
        find_customer(conn, "ghost@example.com")
    assert issubclass(CustomerNotFound, ShopError)


def test_callers_unchanged(conn, ada):
    assert find_customer(conn, "ada@example.com") == ada
    assert api.get_customer(conn, "ghost@example.com")[0] == 404
    assert api.post_order(conn, {"email": "ghost@example.com", "items": {"PEN": 1}})[0] == 404
    with pytest.raises(AuthError):
        SessionStore(Settings()).login(conn, "ghost@example.com")
