from relay import Bus, Queue


def test_delivery_in_order():
    bus, seen = Bus(), []
    bus.subscribe("order", lambda m: seen.append(m["body"]["n"]))
    for n in (1, 2, 3):
        bus.publish("order", {"n": n})
    bus.run()
    assert seen == [1, 2, 3]
    assert len(bus.queue) == 0
    assert bus.deliver_next() is False


def test_ids():
    bus = Bus()
    assert bus.publish("order", {}, id="x1") == "x1"
    assert bus.publish("order", {}) != bus.publish("order", {})


def test_failure_is_kept():
    bus = Bus()

    def broken(message):
        raise ValueError("no")

    bus.subscribe("order", broken)
    bus.publish("order", {}, id="x1")
    bus.run()
    assert [(m["id"], str(e)) for m, e in bus.failed] == [("x1", "no")]


def test_queue():
    queue = Queue()
    queue.put({"id": "a"})
    assert len(queue) == 1
    assert queue.take() == {"id": "a"}
