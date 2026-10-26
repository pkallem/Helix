"""Outgoing mail. Messages are queued here; a separate process delivers them."""

outbox = []


def send(to: str, subject: str) -> None:
    outbox.append((to, subject))
