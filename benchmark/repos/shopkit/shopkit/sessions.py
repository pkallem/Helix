"""Login sessions, kept in memory."""

import secrets
import time

from .config import Settings
from .customers import find_customer
from .errors import AuthError


class SessionStore:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._sessions = {}

    def login(self, conn, email: str, now: float | None = None) -> str:
        customer = find_customer(conn, email)
        if customer is None:
            raise AuthError(f"unknown customer {email}")
        now = time.time() if now is None else now
        token = secrets.token_hex(8)
        self._sessions[token] = (customer.id, now + self.settings.session_ttl)
        return token

    def customer_id(self, token: str, now: float | None = None) -> int:
        now = time.time() if now is None else now
        customer_id, expires = self._sessions.get(token, (None, 0))
        if customer_id is None or now >= expires:
            raise AuthError("session expired")
        return customer_id
