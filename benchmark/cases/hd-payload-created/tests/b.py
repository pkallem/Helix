from helpdesk.payload import to_payload
from helpdesk.tickets import assign, create_ticket, get_ticket, set_status
from helpdesk.workload import workload


def test_counts_open_work(conn):
    ids = [create_ticket(conn, f"T{n}", "ann@example.com") for n in range(5)]
    for i in ids[:3]:
        assign(conn, i, "bob")
    set_status(conn, ids[0], "closed")
    assert workload([to_payload(get_ticket(conn, i)) for i in ids]) == {"bob": 2, None: 2}
