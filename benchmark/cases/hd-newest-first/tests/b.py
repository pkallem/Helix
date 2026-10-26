from helpdesk.queue import next_ticket
from helpdesk.tickets import assign, create_ticket


def test_longest_waiting_first(conn):
    assert next_ticket(conn) is None
    first, second = (create_ticket(conn, f"T{n}", "ann@example.com", now=n) for n in range(2))
    assert next_ticket(conn).id == first
    assign(conn, first, "bob")
    assert next_ticket(conn).id == second


def test_urgent_first(conn):
    create_ticket(conn, "T", "ann@example.com", now=1)
    urgent = create_ticket(conn, "U", "ann@example.com", urgent=True, now=2)
    assert next_ticket(conn).id == urgent
