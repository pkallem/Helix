"""Creating, reading and changing tickets."""

import time

from . import events
from .models import STATUSES, Ticket


def _ticket(row) -> Ticket:
    return Ticket(
        id=row["id"], title=row["title"], requester=row["requester"], status=row["status"],
        assignee=row["assignee"], urgent=bool(row["urgent"]), created=row["created"],
    )


def create_ticket(conn, title: str, requester: str, urgent: bool = False, now: float | None = None) -> int:
    """Store a new ticket and return its id."""
    if not title.strip():
        raise ValueError("a ticket needs a title")
    created = time.time() if now is None else now
    cur = conn.execute(
        "INSERT INTO tickets (title, requester, urgent, created) VALUES (?, ?, ?, ?)",
        (title.strip(), requester, int(urgent), created),
    )
    return cur.lastrowid


def get_ticket(conn, ticket_id: int) -> Ticket:
    row = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
    if row is None:
        raise KeyError(ticket_id)
    return _ticket(row)


def list_tickets(conn, page: int = 0, size: int = 20) -> list:
    """One page of tickets, oldest first. The first page is 0."""
    rows = conn.execute(
        "SELECT * FROM tickets ORDER BY created, id LIMIT ? OFFSET ?", (size, page * size)
    )
    return [_ticket(r) for r in rows]


def set_status(conn, ticket_id: int, status: str) -> None:
    if status not in STATUSES:
        raise ValueError(f"unknown status {status}")
    get_ticket(conn, ticket_id)
    conn.execute("UPDATE tickets SET status = ? WHERE id = ?", (status, ticket_id))
    if status == "closed":
        events.publish("ticket.closed", conn=conn, ticket_id=ticket_id)


def assign(conn, ticket_id: int, person: str) -> None:
    get_ticket(conn, ticket_id)
    conn.execute("UPDATE tickets SET assignee = ? WHERE id = ?", (person, ticket_id))


def add_comment(conn, ticket_id: int, author: str, body: str) -> None:
    get_ticket(conn, ticket_id)
    conn.execute("INSERT INTO comments VALUES (?, ?, ?)", (ticket_id, author, body))


def comments(conn, ticket_id: int) -> list:
    rows = conn.execute("SELECT author, body FROM comments WHERE ticket_id = ? ORDER BY rowid", (ticket_id,))
    return [(r["author"], r["body"]) for r in rows]
