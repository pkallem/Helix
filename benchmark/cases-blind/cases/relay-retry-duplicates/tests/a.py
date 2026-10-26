from relay import Bus


def test_second_attempt():
    bus, calls = Bus(), []

    def flaky(message):
        calls.append(message["id"])
        if len(calls) == 1:
            raise OSError("away")

    bus.subscribe("order", flaky)
    bus.publish("order", {}, id="x1")
    bus.run()
    assert calls == ["x1", "x1"]
    assert bus.failed == []


def test_gives_up():
    bus, calls = Bus(), []

    def broken(message):
        calls.append(1)
        raise OSError("away")

    bus.subscribe("order", broken)
    bus.publish("order", {}, id="x1")
    bus.run()
    assert len(calls) == 3
    assert [m["id"] for m, _ in bus.failed] == ["x1"]
