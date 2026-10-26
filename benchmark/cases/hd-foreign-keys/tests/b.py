from helpdesk.preview import preview_close
from helpdesk.tickets import create_ticket, get_ticket


def test_preview_leaves_the_data_alone(conn):
    ids = [create_ticket(conn, f"T{n}", "ann@example.com") for n in range(3)]
    assert preview_close(conn, ids[:2]) == {"closed": 2, "open": 1}
    assert [get_ticket(conn, i).status for i in ids] == ["open"] * 3
