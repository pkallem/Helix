from relay import Queue


def test_take_topic():
    queue = Queue()
    for id, topic in (("1", "a"), ("2", "b"), ("3", "a"), ("4", "b")):
        queue.put({"id": id, "topic": topic})
    assert queue.take(topic="b")["id"] == "2"
    assert queue.take(topic="c") is None
    assert [queue.take()["id"] for _ in range(3)] == ["1", "3", "4"]
    assert queue.take() is None
