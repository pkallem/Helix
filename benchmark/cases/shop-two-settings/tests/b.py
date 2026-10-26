import pytest

from shopkit.config import Settings, load
from shopkit.errors import AuthError
from shopkit.sessions import SessionStore


def test_oldest_session_dropped(conn, ada):
    store = SessionStore(load({"SHOP_MAX_LOGINS": "2"}))
    first, second, third = (store.login(conn, "ada@example.com", now=t) for t in (1, 2, 3))
    with pytest.raises(AuthError):
        store.customer_id(first, now=4)
    assert store.customer_id(second, now=4) == store.customer_id(third, now=4) == ada.id


def test_default():
    assert Settings().max_logins == 3
