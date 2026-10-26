from helpdesk.cleanup import close_abandoned
from helpdesk.tickets import create_ticket, get_ticket, set_status

DAY = 86400


def test_close_abandoned(conn):
    old, new, still_open = (create_ticket(conn, f"T{d}", "ann@example.com", now=d * DAY) for d in (0, 29, 1))
    set_status(conn, old, "waiting")
    set_status(conn, new, "waiting")
    assert close_abandoned(conn, 14, now=30 * DAY) == [old]
    assert [get_ticket(conn, i).status for i in (old, new, still_open)] == ["closed", "waiting", "open"]
