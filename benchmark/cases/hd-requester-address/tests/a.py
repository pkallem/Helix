import pytest

from helpdesk.tickets import create_ticket


@pytest.mark.parametrize("requester", ["", "ann", "@example.com", "ann@", "a@b@c"])
def test_requester_must_be_an_address(conn, requester):
    with pytest.raises(ValueError):
        create_ticket(conn, "Printer", requester)
