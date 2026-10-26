from helpdesk.commands import run
from helpdesk.intake import ticket_from_mail
from helpdesk.payload import to_payload
from helpdesk.tickets import create_ticket, get_ticket


def test_commands(conn):
    create_ticket(conn, "Printer", "ann@example.com")
    assert run(conn, "bob", "show 1") == "#1 Printer [open]"
    assert run(conn, "bob", "close 1") == "closed #1"
    assert run(conn, "bob", "dance") == "unknown command dance"


def test_payload(conn):
    ticket_id = create_ticket(conn, "Printer", "ann@example.com")
    payload = to_payload(get_ticket(conn, ticket_id))
    assert (payload["id"], payload["title"], payload["status"]) == (ticket_id, "Printer", "open")


def test_mail(conn):
    t = get_ticket(conn, ticket_from_mail(conn, "ann@example.com", "URGENT: no coffee"))
    assert t.urgent and t.requester == "ann@example.com"
