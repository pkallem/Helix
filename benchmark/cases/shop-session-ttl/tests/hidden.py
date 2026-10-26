from shopkit.config import load
from shopkit.sessions import SessionStore


def test_remember_with_readable_duration(conn, ada):
    store = SessionStore(load({"SHOP_SESSION_TTL": "1d"}))
    token = store.login(conn, "ada@example.com", now=0)
    store.remember(token, now=0)
    assert store.customer_id(token, now=13 * 86400) == ada.id
