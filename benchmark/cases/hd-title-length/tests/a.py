from helpdesk.tickets import create_ticket, get_ticket


def test_long_titles(conn):
    assert get_ticket(conn, create_ticket(conn, " " + "x" * 80, "a@example.com")).title == "x" * 80
    assert get_ticket(conn, create_ticket(conn, "x" * 81, "a@example.com")).title == "x" * 79 + "…"
