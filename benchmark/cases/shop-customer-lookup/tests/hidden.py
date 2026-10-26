import pytest

from shopkit import api
from shopkit.checkout import checkout_guest
from shopkit.customers import find_customer
from shopkit.errors import CustomerNotFound


def test_guest_then_lookup(conn):
    with pytest.raises(CustomerNotFound):
        find_customer(conn, "eve@example.com")
    checkout_guest(conn, "eve@example.com", "Eve", {"MUG": 1})
    assert find_customer(conn, "eve@example.com").email == "eve@example.com"
    assert api.get_customer(conn, "eve@example.com")[0] == 200
