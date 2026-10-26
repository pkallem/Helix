from helpdesk.preview import preview_close
from helpdesk.tickets import add_comment, create_ticket


def test_preview_with_comments(conn):
    t = create_ticket(conn, "Printer", "ann@example.com")
    add_comment(conn, t, "bob", "on it")
    assert preview_close(conn, [t]) == {"closed": 1}
