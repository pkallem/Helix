import pytest

from helpdesk.tickets import create_ticket, get_ticket, set_priority


def test_priority(conn):
    t = create_ticket(conn, "Printer", "ann@example.com")
    assert get_ticket(conn, t).priority == 3
    set_priority(conn, t, 1)
    assert get_ticket(conn, t).priority == 1
    with pytest.raises(ValueError):
        set_priority(conn, t, 6)
