import pytest

from shopkit.config import Settings
from shopkit.customers import close_account, find_customer
from shopkit.errors import AuthError
from shopkit.sessions import SessionStore


def test_closed_accounts(conn, ada):
    store = SessionStore(Settings())
    assert store.login(conn, "ada@example.com")
    close_account(conn, ada)
    assert find_customer(conn, "ada@example.com") == ada
    assert find_customer(conn, "ada@example.com", include_closed=False) is None
    with pytest.raises(AuthError):
        store.login(conn, "ada@example.com")
