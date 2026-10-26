from helpdesk.checklist import open_checklist
from helpdesk.tickets import comments, get_ticket, set_status


def test_one_ticket_per_room(conn):
    ids = open_checklist(conn, "Check the projector", "fay@example.com", ["Oak", "Elm", "Ash"])
    assert [comments(conn, i) for i in ids] == [[("fay@example.com", room)] for room in ("Oak", "Elm", "Ash")]
    set_status(conn, ids[0], "closed")
    assert [get_ticket(conn, i).status for i in ids] == ["closed", "open", "open"]
