import pytest

from shopkit.customers import add_customer, close_account
from shopkit.profile import change_email


def test_closed_address_is_still_taken(conn, ada):
    close_account(conn, add_customer(conn, "old@example.com", "Old"))
    with pytest.raises(ValueError):
        change_email(conn, "ada@example.com", "old@example.com")
