from helpdesk.models import Ticket
from helpdesk.payload import to_payload


def test_assignee_object():
    assert to_payload(Ticket(1, "T", "a@example.com", assignee="bob"))["assignee"] == {"name": "bob", "initial": "B"}
    assert to_payload(Ticket(1, "T", "a@example.com"))["assignee"] is None
