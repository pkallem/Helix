"""Request screening. Any page in the user's browser can send requests to localhost, so binding to
loopback is not enough: a foreign Host means DNS rebinding, a foreign Origin means another site.
"""

from __future__ import annotations

import json
from typing import Iterable
from urllib.parse import urlsplit

LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (b"cross-origin-resource-policy", b"same-origin"),
    (b"content-security-policy",
     b"default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
     b"font-src 'self' data:; worker-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'"),
]


def _hostname(netloc: str) -> str | None:
    try:
        return urlsplit("//" + netloc).hostname
    except ValueError:
        return None


class Guard:
    def __init__(self, app, max_body: int = 1_000_000, allowed_origins: Iterable[str] = ()):
        self.app, self.max_body, self.origins = app, max_body, frozenset(allowed_origins)

    def refusal(self, scope, headers: dict[bytes, bytes]) -> tuple[int, str] | None:
        hosts = [v for k, v in scope["headers"] if k == b"host"]
        host = hosts[0].decode("latin-1") if len(hosts) == 1 else ""
        if _hostname(host) not in LOOPBACK:
            return 403, "unexpected Host header"
        origin = headers.get(b"origin", b"").decode("latin-1")
        if origin and (origin == f"{scope['scheme']}://{host}" or origin in self.origins):
            return None
        site = headers.get(b"sec-fetch-site", b"")
        api = scope["path"].startswith("/api")
        if api and site == b"cross-site":
            return 403, "cross-site request refused"
        if scope["method"] not in SAFE_METHODS and (origin or site == b"same-site"):
            return 403, "cross-origin write refused"
        return None

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return await self.app(scope, receive, send)
        if scope["type"] != "http":  # there are no WebSocket routes
            return await send({"type": "websocket.close", "code": 1008})

        headers = dict(scope["headers"])

        async def send_with_headers(msg):
            if msg["type"] == "http.response.start":
                msg = {**msg, "headers": [*msg.get("headers", []), *HEADERS]}
            await send(msg)

        async def refuse(status: int, detail: str, finished: bool = False):
            # Closing with unread input resets the connection and the client may lose this answer,
            # so discard a bounded amount first.
            seen = 0
            while not finished and seen < 32 * self.max_body:
                msg = await receive()
                if msg["type"] == "http.disconnect":
                    return
                seen += len(msg.get("body", b""))
                finished = not msg.get("more_body", False)
            body = json.dumps({"detail": detail}).encode()
            await send_with_headers({"type": "http.response.start", "status": status, "headers": [
                (b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
                (b"connection", b"close")]})
            await send({"type": "http.response.body", "body": body})

        if bad := self.refusal(scope, headers):
            return await refuse(*bad)

        length = headers.get(b"content-length", b"0")
        if not length.isdigit():
            return await refuse(400, "bad Content-Length")
        if int(length) > self.max_body:
            return await refuse(413, f"request body exceeds {self.max_body} bytes")
        if scope["method"] in SAFE_METHODS:
            return await self.app(scope, receive, send_with_headers)

        # A chunked body declares no length, so read it here and count.
        body, more = bytearray(), True
        while more:
            msg = await receive()
            if msg["type"] == "http.disconnect":
                return
            body += msg.get("body", b"")
            more = msg.get("more_body", False)
            if len(body) > self.max_body:
                return await refuse(413, f"request body exceeds {self.max_body} bytes", finished=not more)
        replayed = False

        async def replay():
            nonlocal replayed
            if replayed:
                return await receive()
            replayed = True
            return {"type": "http.request", "body": bytes(body), "more_body": False}

        await self.app(scope, replay, send_with_headers)
