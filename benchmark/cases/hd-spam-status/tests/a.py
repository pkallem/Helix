from helpdesk.commands import run
from helpdesk.tickets import create_ticket, get_ticket


def test_spam(conn):
    ticket_id = create_ticket(conn, "Cheap watches", "x@example.com")
    assert run(conn, "bob", f"spam {ticket_id}") == f"#{ticket_id} is spam"
    assert get_ticket(conn, ticket_id).status == "spam"
