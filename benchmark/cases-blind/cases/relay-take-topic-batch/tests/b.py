from relay import Bus


def test_limit():
    bus, seen = Bus(), []
    bus.subscribe("order", lambda m: seen.append(m["body"]["n"]))
    for n in range(5):
        bus.publish("order", {"n": n})
    assert bus.run(limit=2) == 2
    assert seen == [0, 1]
    assert bus.run(limit=0) == 0
    assert bus.run() == 3
