from helpdesk.phone import log_call
from helpdesk.tickets import get_ticket


def test_log_call(conn):
    t = get_ticket(conn, log_call(conn, "5550100", "No dial tone"))
    assert (t.title, t.requester) == ("No dial tone", "tel:5550100")
