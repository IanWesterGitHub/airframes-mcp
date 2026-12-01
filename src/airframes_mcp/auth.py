"""Optional shared-secret protection for the HTTP transport.

When MCP_AUTH_TOKEN is set, every HTTP request must carry the token in one of:
`Authorization: Bearer <token>`, `X-API-Key: <token>`, `X-Auth-Token: <token>`, or a
`token=<token>` query parameter on the URL. Intended for instances exposed to the internet
(e.g. behind a Cloudflare Tunnel). Claude custom connectors can send a fixed request
header; ChatGPT can't, so it uses the URL form (`https://host/mcp?token=...`) with
"No Authentication". Leave it unset for LAN-only instances.
"""

from __future__ import annotations

import hmac
import json
from urllib.parse import parse_qs
from typing import Any, Awaitable, Callable

Scope = dict[str, Any]
Receive = Callable[[], Awaitable[dict[str, Any]]]
Send = Callable[[dict[str, Any]], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


class BearerTokenMiddleware:
    """Pure ASGI middleware: rejects HTTP requests without the expected bearer token.

    /.well-known/* (OAuth discovery) always returns 404, so clients don't try an OAuth
    sign-in flow this server doesn't offer.
    """

    def __init__(self, app: ASGIApp, token: str) -> None:
        if len(token) < 24:
            raise ValueError("MCP_AUTH_TOKEN must be at least 24 characters")
        self.app = app
        self._token = token.encode()

    def _authorised(self, headers: dict[bytes, bytes], query: bytes = b"") -> bool:
        auth = headers.get(b"authorization", b"")
        if auth[:7].lower() == b"bearer " and hmac.compare_digest(auth[7:].strip(), self._token):
            return True
        for name in (b"x-api-key", b"x-auth-token"):
            value = headers.get(name)
            if value is not None and hmac.compare_digest(value.strip(), self._token):
                return True
        if query:
            for value in parse_qs(query.decode("latin-1")).get("token", []):
                if hmac.compare_digest(value.strip().encode("latin-1"), self._token):
                    return True
        return False

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":  # lifespan etc. pass straight through
            await self.app(scope, receive, send)
            return
        if scope.get("path", "").startswith("/.well-known/"):
            await _respond(send, 404, {"error": "not_found"})
            return
        if not self._authorised(dict(scope.get("headers") or []), scope.get("query_string", b"")):
            await _respond(send, 401, {"error": "unauthorized"},
                           extra=[(b"www-authenticate", b'Bearer realm="airframes-mcp"')])
            return
        await self.app(scope, receive, send)


async def _respond(send: Send, status: int, body: dict[str, Any],
                   extra: list[tuple[bytes, bytes]] | None = None) -> None:
    payload = json.dumps(body).encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"),
                            (b"content-length", str(len(payload)).encode()), *(extra or [])]})
    await send({"type": "http.response.body", "body": payload})
