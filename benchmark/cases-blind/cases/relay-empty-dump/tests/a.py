import pytest

from relay import Bus, Queue
from relay.queue import Empty


def test_empty():
    queue = Queue()
    with pytest.raises(Empty):
        queue.take()
    queue.put({"id": "a"})
    assert queue.take() == {"id": "a"}


def test_bus_with_nothing_to_do():
    bus = Bus()
    assert bus.deliver_next() is False
    bus.run()
