from helpdesk.tickets import create_ticket, set_status


def test_double_submission(conn):
    first = create_ticket(conn, "Printer", "ann@example.com")
    assert create_ticket(conn, " Printer", "ann@example.com") == first
    assert create_ticket(conn, "Printer", "bob@example.com") != first
    set_status(conn, first, "closed")
    assert create_ticket(conn, "Printer", "ann@example.com") != first
