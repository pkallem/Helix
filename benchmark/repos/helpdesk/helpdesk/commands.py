"""Chat commands such as "close 12". Each command is a function registered by name."""

from . import tickets

COMMANDS = {}


def command(name: str):
    def register(func):
        COMMANDS[name] = func
        return func

    return register


def run(conn, user: str, line: str) -> str:
    """Run one line of chat input and return the reply."""
    name, *args = line.split()
    if name not in COMMANDS:
        return f"unknown command {name}"
    return COMMANDS[name](conn, user, *args)


@command("show")
def show(conn, user, ticket_id):
    """Show a ticket."""
    t = tickets.get_ticket(conn, int(ticket_id))
    return f"#{t.id} {t.title} [{t.status}]"


@command("close")
def close(conn, user, ticket_id):
    """Close a ticket."""
    tickets.set_status(conn, int(ticket_id), "closed")
    return f"closed #{ticket_id}"
