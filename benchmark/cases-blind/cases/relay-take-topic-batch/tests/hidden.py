from relay import Bus


def test_batch_after_taking_one_topic():
    bus, seen = Bus(), []
    bus.subscribe("a", lambda m: seen.append(m["id"]))
    for id, topic in (("1", "a"), ("2", "b"), ("3", "a")):
        bus.publish(topic, {}, id=id)
    assert bus.queue.take(topic="b")["id"] == "2"
    assert bus.run(limit=1) == 1
    assert (seen, len(bus.queue)) == (["1"], 1)
