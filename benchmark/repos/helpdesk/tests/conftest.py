import pytest

from helpdesk import db, events, mailer


@pytest.fixture
def conn():
    conn = db.connect()
    mailer.outbox.clear()
    yield conn
    events.reset()
    conn.close()
