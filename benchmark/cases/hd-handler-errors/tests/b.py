from helpdesk import mailer, survey
from helpdesk.tickets import create_ticket, set_status


def test_requester_gets_a_survey(conn):
    survey.install()
    ticket_id = create_ticket(conn, "Printer", "ann@example.com")
    set_status(conn, ticket_id, "waiting")
    assert mailer.outbox == []
    set_status(conn, ticket_id, "closed")
    assert mailer.outbox == [("ann@example.com", "How did we do on: Printer?")]
