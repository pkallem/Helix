from __future__ import annotations


class HelixError(RuntimeError):
    """A request Helix refused. ``status`` uses HTTP codes in both clients."""

    def __init__(self, detail: str, status: int = 400):
        super().__init__(detail)
        self.detail = detail
        self.status = status
