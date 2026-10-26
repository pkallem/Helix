from collections import defaultdict


class Bus:
    def __init__(self):
        self._handlers = defaultdict(list)

    def on(self, topic, handler):
        self._handlers[topic].append(handler)

    def off(self, topic, handler):
        self._handlers[topic].remove(handler)

    def emit(self, topic, **data):
        for handler in self._handlers[topic]:
            handler(**data)
