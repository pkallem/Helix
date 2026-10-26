from relay import Bus


def test_duplicates():
    bus, seen = Bus(), []
    bus.subscribe("order", lambda m: seen.append(m["id"]))
    bus.publish("order", {}, id="x1")
    bus.publish("order", {}, id="x1")
    bus.run()
    bus.publish("order", {}, id="x1")
    bus.publish("order", {}, id="x2")
    bus.run()
    assert seen == ["x1", "x2"]
