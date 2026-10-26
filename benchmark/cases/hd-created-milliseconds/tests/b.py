from helpdesk.stale import stale_tickets
from helpdesk.tickets import create_ticket, set_status

DAY = 86400


def test_stale(conn):
    old, closed, new = (create_ticket(conn, "T", "ann@example.com", now=n * DAY) for n in (100, 100, 109))
    set_status(conn, closed, "closed")
    assert [t.id for t in stale_tickets(conn, 7, now=110 * DAY)] == [old]
