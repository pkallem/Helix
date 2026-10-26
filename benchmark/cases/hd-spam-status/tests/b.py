import pytest

from helpdesk.board import board
from helpdesk.models import STATUSES
from helpdesk.tickets import create_ticket, set_status


def test_every_ticket_is_on_the_board(conn):
    for status in STATUSES:
        set_status(conn, create_ticket(conn, f"a {status} ticket", "ann@example.com"), status)
    shown = [title for column in board(conn).values() for title in column]
    assert sorted(shown) == sorted(f"a {status} ticket" for status in STATUSES)
