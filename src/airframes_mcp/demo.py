"""Public demo mode (#38): self-expiring signed tokens and usage quotas.

A demo token looks like ``afd1.<payload>.<signature>``:

- payload: base64url (no padding) of compact JSON ``{"v":1,"iat":..,"exp":..,"jti":".."}``
  (``iat``/``exp`` in Unix seconds, ``jti`` a random id used for per-token quotas);
- signature: base64url (no padding) of HMAC-SHA256(secret, "afd1." + payload).

The token page (a Cloudflare Worker) mints tokens with the same secret, so the server needs
no database: it checks the signature and the expiry. Rotating MCP_DEMO_SECRET revokes every
token; DEMO_DENY_JTI revokes single ones.

When MCP_DEMO_SECRET is set the server accepts only demo tokens, counts tool calls per
token and in total (per hour and per UTC day), and answers over-limit calls with a friendly
JSON-RPC error. Counters are in memory, so a restart resets them (fine for a demo).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs

from airframes_mcp import notify
from airframes_mcp.auth import ASGIApp, Receive, Scope, Send, _respond

PREFIX = "afd1"
DEMO_PAGE_URL = "https://airframes.trybyte.dev"
SELF_HOST_URL = "https://github.com/IanWesterGitHub/airframes-mcp"
MAX_BODY = 1_000_000


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _sign(secret: str, signed_part: str) -> str:
    return _b64e(hmac.new(secret.encode(), signed_part.encode(), hashlib.sha256).digest())


def mint_token(secret: str, lifetime_s: int = 86400, now: float | None = None,
               jti: str | None = None) -> str:
    """Create a demo token valid for lifetime_s seconds."""
    t = int(now if now is not None else time.time())
    payload = {"v": 1, "iat": t, "exp": t + int(lifetime_s), "jti": jti or secrets.token_hex(8)}
    body = _b64e(json.dumps(payload, separators=(",", ":")).encode())
    signed = f"{PREFIX}.{body}"
    return f"{signed}.{_sign(secret, signed)}"


@dataclass
class TokenInfo:
    jti: str
    exp: int


def verify_token(secret: str, token: str, now: float | None = None) -> TokenInfo | None:
    """Return the token's details if it is well-formed, correctly signed and unexpired."""
    try:
        prefix, body, sig = token.strip().split(".")
    except ValueError:
        return None
    if prefix != PREFIX or not body or not sig:
        return None
    if not hmac.compare_digest(_sign(secret, f"{prefix}.{body}"), sig):
        return None
    try:
        payload = json.loads(_b64d(body))
        exp, jti = int(payload["exp"]), str(payload["jti"])
    except (ValueError, KeyError, TypeError):
        return None
    if payload.get("v") != 1 or not jti or exp <= int(now if now is not None else time.time()):
        return None
    return TokenInfo(jti=jti, exp=exp)


def _token_from(headers: dict[bytes, bytes], query: bytes) -> str | None:
    auth = headers.get(b"authorization", b"")
    if auth[:7].lower() == b"bearer ":
        return auth[7:].strip().decode("latin-1")
    for name in (b"x-api-key", b"x-auth-token"):
        if headers.get(name):
            return headers[name].strip().decode("latin-1")
    if query:
        values = parse_qs(query.decode("latin-1")).get("token")
        if values:
            return values[0].strip()
    return None


@dataclass
class DemoLimits:
    per_token: int = 100
    per_hour: int = 300
    per_day: int = 2000
    deny: frozenset[str] = field(default_factory=frozenset)

    @classmethod
    def from_env(cls) -> "DemoLimits":
        def num(name: str, default: int) -> int:
            try:
                return max(1, int(os.environ.get(name, default)))
            except ValueError:
                return default
        deny = frozenset(j.strip() for j in os.environ.get("DEMO_DENY_JTI", "").split(",") if j.strip())
        return cls(num("DEMO_CALLS_PER_TOKEN", 100), num("DEMO_CALLS_PER_HOUR", 300),
                   num("DEMO_CALLS_PER_DAY", 2000), deny)


class DemoUsage:
    """In-memory counters: per token (until it expires) and global per hour / UTC day."""

    def __init__(self) -> None:
        self.per_token: dict[str, list[int]] = {}   # jti -> [calls, exp]
        self.hour: deque[float] = deque()
        self.day_key = ""
        self.day_calls = 0

    def _tidy(self, now: float) -> None:
        while self.hour and self.hour[0] <= now - 3600:
            self.hour.popleft()
        today = time.strftime("%Y-%m-%d", time.gmtime(now))
        if today != self.day_key:
            self.day_key, self.day_calls = today, 0
        if len(self.per_token) > 5000:
            for jti in [j for j, (_, exp) in self.per_token.items() if exp <= now]:
                del self.per_token[jti]

    def check_and_count(self, tok: TokenInfo, calls: int, limits: DemoLimits,
                        now: float | None = None) -> str | None:
        """Count `calls` tool calls for this token; return an explanation if over a limit."""
        now = now if now is not None else time.time()
        self._tidy(now)
        used = self.per_token.get(tok.jti, [0, tok.exp])[0]
        if used + calls > limits.per_token:
            return (f"This demo token has used all {limits.per_token} of its tool calls. "
                    f"Get a fresh demo URL at {DEMO_PAGE_URL}, or self-host airframes-mcp for "
                    f"unlimited use: {SELF_HOST_URL}")
        if len(self.hour) + calls > limits.per_hour or self.day_calls + calls > limits.per_day:
            if len(self.hour) + calls > limits.per_hour:
                notify.busy("demo-hour", f"the demo's shared hourly limit ({limits.per_hour} tool calls) "
                            "has been reached, so new questions are being turned away")
            else:
                notify.busy("demo-day", f"the demo's shared daily limit ({limits.per_day} tool calls) "
                            "has been reached, so new questions are being turned away")
            return ("The airframes-mcp demo is busy right now (its shared hourly/daily limit is "
                    f"reached). Please try again later, or self-host for unlimited use: {SELF_HOST_URL}")
        self.per_token[tok.jti] = [used + calls, tok.exp]
        self.hour.extend([now] * calls)
        self.day_calls += calls
        return None

    def remaining(self, tok: TokenInfo, limits: DemoLimits) -> int:
        return max(0, limits.per_token - self.per_token.get(tok.jti, [0])[0])


_TOOL_NAME = re.compile(r"^[a-z_]{1,40}$")


def _tool_calls(body: Any) -> list[tuple[Any, str]]:
    """(id, tool name) of each tools/call request in a JSON-RPC message or batch."""
    msgs = body if isinstance(body, list) else [body]
    out = []
    for m in msgs:
        if isinstance(m, dict) and m.get("method") == "tools/call":
            params = m.get("params") if isinstance(m.get("params"), dict) else {}
            name = params.get("name")
            out.append((m.get("id"), name if isinstance(name, str) and _TOOL_NAME.match(name) else "other"))
    return out


def _usage_log(event: str) -> None:
    """One line per demo event, for the daily usage report. Never includes the token or any
    identifier for it: only what happened (a new link's first call, a tool name, a refusal)."""
    print(f"DEMO {event}", flush=True)


class DemoTokenMiddleware:
    """Pure ASGI middleware for demo mode: demo tokens only, plus quotas on tool calls."""

    def __init__(self, app: ASGIApp, secret: str, limits: DemoLimits | None = None,
                 usage: DemoUsage | None = None) -> None:
        if len(secret) < 32:
            raise ValueError("MCP_DEMO_SECRET must be at least 32 characters")
        self.app = app
        self.secret = secret
        self.limits = limits or DemoLimits.from_env()
        self.usage = usage or DemoUsage()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if scope.get("path", "").startswith("/.well-known/"):
            await _respond(send, 404, {"error": "not_found"})
            return
        raw = _token_from(dict(scope.get("headers") or []), scope.get("query_string", b""))
        tok = verify_token(self.secret, raw) if raw else None
        if tok is None or tok.jti in self.limits.deny:
            await _respond(send, 401, {"error": "unauthorized",
                                       "message": "This demo URL is missing, invalid or has expired "
                                                  "(demo URLs last 24 hours). Get a new one, or "
                                                  f"self-host: {SELF_HOST_URL}"},
                           extra=[(b"www-authenticate", b'Bearer realm="airframes-mcp-demo"')])
            return
        if scope.get("method") != "POST":
            await self.app(scope, receive, send)
            return

        # Read the JSON-RPC body (to count tool calls), then replay it to the app.
        chunks, size, more = [], 0, True
        while more:
            msg = await receive()
            if msg["type"] != "http.request":
                break
            chunks.append(msg.get("body", b""))
            size += len(chunks[-1])
            more = msg.get("more_body", False)
            if size > MAX_BODY:
                await _respond(send, 413, {"error": "request too large"})
                return
        body = b"".join(chunks)
        try:
            calls = _tool_calls(json.loads(body)) if body else []
        except ValueError:
            calls = []
        ids = [i for i, _ in calls]
        if ids:
            first_use = tok.jti not in self.usage.per_token
            refusal = self.usage.check_and_count(tok, len(ids), self.limits)
            if refusal:
                reason = "token-limit" if refusal.startswith("This demo token") else "busy"
                for _ in ids:
                    _usage_log(f"refused reason={reason}")
                # A tool result flagged isError (not a protocol error), so the AI app relays
                # the message to the user instead of treating it as a crash.
                # The 2026-07-28 protocol requires resultType on results; older ones don't
                # define it, so only add it when the client negotiated that version or later.
                result: dict[str, Any] = {"content": [{"type": "text", "text": refusal}], "isError": True}
                version = dict(scope.get("headers") or []).get(b"mcp-protocol-version", b"").decode("latin-1")
                if version >= "2026-07-28":
                    result["resultType"] = "complete"
                errors = [{"jsonrpc": "2.0", "id": i, "result": result} for i in ids]
                await _respond(send, 200, errors if len(errors) > 1 else errors[0])
                return
            if first_use:
                _usage_log("new-link")
            for _, name in calls:
                _usage_log(f"call tool={name}")

        replayed = False

        async def replay() -> dict[str, Any]:
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        remaining = str(self.usage.remaining(tok, self.limits)).encode()

        async def send_with_headers(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                message = {**message, "headers": [*message.get("headers", []),
                                                  (b"x-demo-calls-remaining", remaining),
                                                  (b"x-demo-expires", str(tok.exp).encode())]}
            await send(message)

        await self.app(scope, replay, send_with_headers)


_TOKEN_IN_TEXT = re.compile(r"(token=)[^&\s\"']+", re.IGNORECASE)


class RedactTokenFilter(logging.Filter):
    """Removes ?token=... values from uvicorn access-log lines."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(_TOKEN_IN_TEXT.sub(r"\1[redacted]", a) if isinstance(a, str) else a
                                for a in record.args)
        if isinstance(record.msg, str):
            record.msg = _TOKEN_IN_TEXT.sub(r"\1[redacted]", record.msg)
        return True


def uvicorn_log_config() -> dict[str, Any]:
    """uvicorn's default logging config with the token-redacting filter on the access log."""
    import copy

    from uvicorn.config import LOGGING_CONFIG

    cfg = copy.deepcopy(LOGGING_CONFIG)
    cfg.setdefault("filters", {})["redact_token"] = {"()": "airframes_mcp.demo.RedactTokenFilter"}
    cfg["handlers"]["access"]["filters"] = ["redact_token"]
    return cfg
