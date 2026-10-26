from helpdesk.commands import run


def test_assign_is_described(conn):
    assert "assign: " in run(conn, "bob", "help")
