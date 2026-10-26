import pytest

from shopkit.config import Settings, load
from shopkit.errors import AuthError
from shopkit.sessions import SessionStore


def test_login_and_expiry(conn, ada):
    store = SessionStore(Settings(session_ttl=60))
    token = store.login(conn, "ada@example.com", now=1000)
    assert store.customer_id(token, now=1059) == ada.id
    with pytest.raises(AuthError):
        store.customer_id(token, now=1060)


def test_login_unknown(conn):
    with pytest.raises(AuthError):
        SessionStore(Settings()).login(conn, "nobody@example.com")


def test_load_settings():
    settings = load({"SHOP_SESSION_TTL": "90", "SHOP_CURRENCY": "eur"})
    assert (settings.session_ttl, settings.currency, settings.report_limit) == (90, "EUR", 10)
