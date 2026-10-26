import pytest

from helpdesk import events
from helpdesk.tickets import (
    add_comment, assign, comments, create_ticket, get_ticket, list_tickets, set_status,
)


def test_create_and_get(conn):
    t = get_ticket(conn, create_ticket(conn, " Printer ", "ann@example.com", now=5))
    assert (t.title, t.requester, t.status, t.assignee, t.created) == ("Printer", "ann@example.com", "open", None, 5)


def test_missing_ticket(conn):
    with pytest.raises(KeyError):
        get_ticket(conn, 1)


def test_title_required(conn):
    with pytest.raises(ValueError):
        create_ticket(conn, "  ", "ann@example.com")


def test_first_page(conn):
    ids = [create_ticket(conn, f"T{n}", "ann@example.com", now=n) for n in range(3)]
    assert [t.id for t in list_tickets(conn)] == ids


def test_status_and_assignee(conn):
    ticket_id = create_ticket(conn, "Printer", "ann@example.com")
    set_status(conn, ticket_id, "waiting")
    assign(conn, ticket_id, "bob")
    t = get_ticket(conn, ticket_id)
    assert (t.status, t.assignee) == ("waiting", "bob")
    with pytest.raises(ValueError):
        set_status(conn, ticket_id, "lost")


def test_comments(conn):
    ticket_id = create_ticket(conn, "Printer", "ann@example.com")
    add_comment(conn, ticket_id, "bob", "on it")
    assert comments(conn, ticket_id) == [("bob", "on it")]


def test_events():
    seen = []
    events.subscribe("x", lambda **data: seen.append(data))
    events.publish("x", a=1)
    events.publish("y", a=2)
    events.reset()
    assert seen == [{"a": 1}]
