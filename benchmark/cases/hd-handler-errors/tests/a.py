from helpdesk import events


def test_errors_are_isolated(conn, caplog):
    seen = []
    events.subscribe("x", lambda: 1 / 0)
    events.subscribe("x", lambda: seen.append(1))
    events.publish("x")
    assert seen == [1] and "x failed" in caplog.text
