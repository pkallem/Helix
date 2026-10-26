import uuid
from collections import defaultdict

from .queue import Queue


class Bus:
    def __init__(self, queue: Queue | None = None):
        self.queue = Queue() if queue is None else queue
        self.handlers = defaultdict(list)
        self.failed = []  # (message, error) of the messages a handler could not deal with

    def subscribe(self, topic: str, handler) -> None:
        self.handlers[topic].append(handler)

    def publish(self, topic: str, body: dict, id: str | None = None) -> str:
        """Queue a message and return its id."""
        message = {"id": id or uuid.uuid4().hex, "topic": topic, "body": body}
        self.queue.put(message)
        return message["id"]

    def deliver_next(self) -> bool:
        """Hand the next message to its handlers. False if there was none."""
        message = self.queue.take()
        if message is None:
            return False
        try:
            for handler in self.handlers[message["topic"]]:
                handler(message)
        except Exception as error:
            self.failed.append((message, error))
        return True

    def run(self) -> None:
        """Deliver until the queue is empty."""
        while self.deliver_next():
            pass
