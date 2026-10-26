from helpdesk import events, mailer, survey
from helpdesk.commands import run
from helpdesk.tickets import create_ticket


def test_survey_despite_a_broken_handler(conn):
    events.subscribe("ticket.closed", lambda **data: 1 / 0)
    survey.install()
    run(conn, "bob", f"close {create_ticket(conn, 'Printer', 'ann@example.com')}")
    assert len(mailer.outbox) == 1
