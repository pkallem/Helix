"""Python SDK.

``connect()`` works on a repository in this process; ``connect("http://127.0.0.1:7461")`` talks to
``helix serve``. Both clients have the same methods, return the same models and raise
``HelixError``.
"""

from __future__ import annotations

from pathlib import Path

from .errors import HelixError
from .http import HttpClient
from .local import LocalClient

__all__ = ["HttpClient", "LocalClient", "HelixError", "connect"]


def connect(target: str | Path = ".") -> HttpClient | LocalClient:
    t = str(target)
    return HttpClient(t) if t.startswith(("http://", "https://")) else LocalClient(target)
