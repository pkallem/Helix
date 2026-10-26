import pytest

from helpdesk.tickets import create_ticket, list_tickets


def test_pages_start_at_one(conn):
    ids = [create_ticket(conn, f"T{n}", "ann@example.com", now=n) for n in range(3)]
    assert [t.id for t in list_tickets(conn, size=2)] == ids[:2]
    assert [t.id for t in list_tickets(conn, page=1, size=2)] == ids[:2]
    assert [t.id for t in list_tickets(conn, page=2, size=2)] == ids[2:]
    with pytest.raises(ValueError):
        list_tickets(conn, page=0)
