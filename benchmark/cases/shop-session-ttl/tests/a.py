from datetime import timedelta

import pytest

from shopkit.config import Settings, load
from shopkit.errors import AuthError
from shopkit.sessions import SessionStore


@pytest.mark.parametrize("text, seconds", [("45", 45), ("90s", 90), ("30m", 1800), ("12h", 43200), ("7d", 604800)])
def test_durations(text, seconds):
    assert load({"SHOP_SESSION_TTL": text}).session_ttl == timedelta(seconds=seconds)


def test_default_and_expiry(conn, ada):
    assert Settings().session_ttl == timedelta(minutes=30)
    store = SessionStore(load({"SHOP_SESSION_TTL": "1m"}))
    token = store.login(conn, "ada@example.com", now=0)
    assert store.customer_id(token, now=59) == ada.id
    with pytest.raises(AuthError):
        store.customer_id(token, now=60)
