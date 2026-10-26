import pytest

from shopkit.config import load
from shopkit.errors import AuthError
from shopkit.sessions import SessionStore


def test_remember_me(conn, ada):
    store = SessionStore(load({"SHOP_SESSION_TTL": "100"}))
    token = store.login(conn, "ada@example.com", now=0)
    store.remember(token, now=50)
    assert store.customer_id(token, now=1449) == ada.id
    with pytest.raises(AuthError):
        store.customer_id(token, now=1450)


def test_only_live_sessions(conn, ada):
    store = SessionStore(load({"SHOP_SESSION_TTL": "100"}))
    token = store.login(conn, "ada@example.com", now=0)
    for bad, now in ((token, 100), ("nope", 0)):
        with pytest.raises(AuthError):
            store.remember(bad, now=now)
