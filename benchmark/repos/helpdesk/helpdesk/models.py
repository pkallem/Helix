from dataclasses import dataclass

STATUSES = ("open", "waiting", "closed")


@dataclass
class Ticket:
    id: int
    title: str
    requester: str
    status: str = "open"
    assignee: str | None = None
    urgent: bool = False
    created: float = 0.0
