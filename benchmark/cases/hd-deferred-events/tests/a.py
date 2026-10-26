from helpdesk import events
from helpdesk.commands import run
from helpdesk.tickets import create_ticket


def test_handlers_run_at_flush(conn):
    seen = []
    events.subscribe("x", lambda n: seen.append(n))
    events.publish("x", n=1)
    events.publish("x", n=2)
    assert seen == []
    events.flush()
    events.flush()
    assert seen == [1, 2]


def test_commands_flush(conn):
    seen = []
    events.subscribe("ticket.closed", lambda conn, ticket_id: seen.append(ticket_id))
    ticket_id = create_ticket(conn, "Printer", "ann@example.com")
    run(conn, "bob", f"close {ticket_id}")
    assert seen == [ticket_id]
