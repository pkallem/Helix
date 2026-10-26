import pytest

from shopkit.customers import add_customer, find_customer
from shopkit.profile import change_email


def test_change_email(conn, ada):
    assert change_email(conn, "ada@example.com", "Ada@New.example").email == "ada@new.example"
    assert find_customer(conn, "ada@new.example").id == ada.id
    assert find_customer(conn, "ada@example.com") is None


def test_rejected(conn, ada):
    add_customer(conn, "bob@example.com", "Bob")
    with pytest.raises(ValueError):
        change_email(conn, "ghost@example.com", "x@example.com")
    with pytest.raises(ValueError):
        change_email(conn, "ada@example.com", "bob@example.com")
