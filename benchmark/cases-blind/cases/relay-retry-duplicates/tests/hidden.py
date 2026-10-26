from relay import Bus


def test_no_message_disappears():
    bus, handled = Bus(), set()

    def flaky(message):
        if message["id"] == "bad" or (message["id"] == "slow" and not handled):
            handled.add("tried")
            raise OSError("away")
        handled.add(message["id"])

    bus.subscribe("order", flaky)
    for id in ("slow", "good", "bad"):
        bus.publish("order", {}, id=id)
    bus.run()
    assert (handled | {m["id"] for m, _ in bus.failed}) >= {"slow", "good", "bad"}
