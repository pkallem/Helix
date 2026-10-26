from helpdesk.merge import merge_tickets
from helpdesk.tickets import add_comment, comments, create_ticket, get_ticket


def test_merge(conn):
    keep, dup = (create_ticket(conn, t, "ann@example.com") for t in ("Printer", "Printer again"))
    add_comment(conn, keep, "bob", "on it")
    add_comment(conn, dup, "ann", "still broken")
    merge_tickets(conn, keep, dup)
    assert comments(conn, keep) == [("bob", "on it"), ("ann", "still broken")]
    assert get_ticket(conn, dup).status == "closed"
