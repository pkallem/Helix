from helpdesk.tickets import create_ticket, list_tickets


def test_newest_first(conn):
    ids = [create_ticket(conn, f"T{n}", "ann@example.com", now=n // 2) for n in range(4)]
    assert [t.id for t in list_tickets(conn, size=3)] == [ids[3], ids[2], ids[1]]
