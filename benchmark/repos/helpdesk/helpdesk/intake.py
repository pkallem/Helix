"""Turning incoming mail into tickets."""

from .tickets import create_ticket


def ticket_from_mail(conn, sender: str, subject: str, now: float | None = None) -> int:
    urgent = subject.lower().startswith("urgent")
    return create_ticket(conn, subject, sender, urgent=urgent, now=now)
