from helpdesk.commands import COMMANDS, run


def test_help_describes_every_command(conn):
    lines = dict(line.split(": ", 1) for line in run(conn, "bob", "help").splitlines())
    assert set(lines) == set(COMMANDS) >= {"help", "show", "close"}
    assert all(lines.values())
