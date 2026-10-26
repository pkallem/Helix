from helpdesk.tickets import create_ticket
from helpdesk.export import export_csv


def test_every_ticket_is_exported_once(conn):
    ids = [create_ticket(conn, f"T{n}", "ann@example.com", now=n) for n in range(120)]
    lines = export_csv(conn).splitlines()
    assert lines[0] == "id,title,status"
    assert [int(line.split(",")[0]) for line in lines[1:]] == ids


def test_empty(conn):
    assert export_csv(conn) == "id,title,status\n"
