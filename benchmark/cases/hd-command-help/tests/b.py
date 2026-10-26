from helpdesk.commands import run
from helpdesk.tickets import create_ticket, get_ticket


def test_assign(conn):
    ticket_id = create_ticket(conn, "Printer", "ann@example.com")
    assert run(conn, "bob", f"assign {ticket_id} carol") == f"#{ticket_id} is now with carol"
    assert get_ticket(conn, ticket_id).assignee == "carol"
