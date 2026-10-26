import pytest

from helpdesk.tickets import assign, create_ticket, get_ticket, set_status


def test_owner_needed(conn):
    t = create_ticket(conn, "Printer", "ann@example.com")
    with pytest.raises(ValueError):
        set_status(conn, t, "closed")
    assert get_ticket(conn, t).status == "open"
    set_status(conn, t, "waiting")
    assign(conn, t, "bob")
    set_status(conn, t, "closed")
    assert get_ticket(conn, t).status == "closed"
