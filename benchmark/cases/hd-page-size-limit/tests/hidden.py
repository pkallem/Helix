from helpdesk.export import export_csv


def test_large_export(conn):
    conn.executemany("INSERT INTO tickets (title, requester, created) VALUES (?, 'a@example.com', 0)", [("T",)] * 1005)
    assert len(export_csv(conn).splitlines()) == 1006
