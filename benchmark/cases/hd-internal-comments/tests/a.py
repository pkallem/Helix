from helpdesk.tickets import add_comment, comments, create_ticket


def test_internal_comments(conn):
    t = create_ticket(conn, "Printer", "ann@example.com")
    add_comment(conn, t, "bob", "on it")
    add_comment(conn, t, "bob", "user error", internal=True)
    assert comments(conn, t) == [("bob", "on it")]
    assert comments(conn, t, include_internal=True) == [("bob", "on it"), ("bob", "user error")]
