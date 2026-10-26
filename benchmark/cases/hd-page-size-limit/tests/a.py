import pytest

from helpdesk.tickets import create_ticket, list_tickets


def test_page_size(conn):
    conn.executemany("INSERT INTO tickets (title, requester, created) VALUES (?, 'a@example.com', 0)", [("T",)] * 1005)
    assert len(list_tickets(conn, size=5000)) == 1000
    with pytest.raises(ValueError):
        list_tickets(conn, size=0)
