from helpdesk.models import Ticket
from helpdesk.payload import to_payload


def test_new_fields():
    p = to_payload(Ticket(1, "T", "a@example.com", urgent=True, created=5.0))
    assert (p["created"], p["urgent"]) == (5.0, True)
