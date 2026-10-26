"""The JSON shape of a ticket, for the web client and integrations."""

from .models import Ticket


def to_payload(ticket: Ticket) -> dict:
    return {
        "id": ticket.id,
        "title": ticket.title,
        "status": ticket.status,
        "assignee": ticket.assignee,
    }
