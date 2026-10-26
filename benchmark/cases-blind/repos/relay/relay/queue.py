from collections import deque


class Queue:
    """First in, first out."""

    def __init__(self):
        self._messages = deque()

    def put(self, message: dict) -> None:
        self._messages.append(message)

    def take(self) -> dict | None:
        """Remove and return the next message, or None if there is none."""
        if not self._messages:
            return None
        return self._messages.popleft()

    def __len__(self) -> int:
        return len(self._messages)
