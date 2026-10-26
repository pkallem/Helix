from relay import Bus


def test_urgent_first():
    bus, seen = Bus(urgent={"alarm"}), []
    for topic in ("stats", "alarm"):
        bus.subscribe(topic, lambda m: seen.append(m["id"]))
    bus.publish("stats", {}, id="s1")
    bus.publish("stats", {}, id="s2")
    bus.publish("alarm", {}, id="a1")
    bus.run()
    assert seen == ["a1", "s1", "s2"]
