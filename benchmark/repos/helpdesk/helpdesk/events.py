"""A tiny in-process event bus."""

from collections import defaultdict

_subscribers = defaultdict(list)


def subscribe(name: str, handler) -> None:
    _subscribers[name].append(handler)


def publish(name: str, **data) -> None:
    for handler in list(_subscribers[name]):
        handler(**data)


def reset() -> None:
    _subscribers.clear()
