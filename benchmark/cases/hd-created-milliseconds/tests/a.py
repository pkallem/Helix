from helpdesk.tickets import create_ticket, get_ticket


def test_milliseconds(conn):
    created = get_ticket(conn, create_ticket(conn, "Printer", "ann@example.com", now=12.3456)).created
    assert created == 12346 and isinstance(created, int)
