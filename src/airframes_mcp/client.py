"""Thin async client for the Airframes.io REST API."""

from __future__ import annotations

import asyncio
import os
import time
from collections import deque
from typing import Any
from urllib.parse import quote

import httpx

from airframes_mcp import __version__, notify

DEFAULT_BASE_URL = "https://api.airframes.io"
MAX_RETRY_WAIT_S = 20


def _retry_after(resp: httpx.Response) -> float | None:
    value = resp.headers.get("Retry-After")
    try:
        return max(0.0, float(value)) if value is not None else 1.0
    except ValueError:
        return None


class AirframesError(Exception):
    """An error worth showing to the user as-is."""


def _env_int(name: str) -> int | None:
    try:
        value = int(os.environ.get(name, "") or 0)
    except ValueError:
        return None
    return value if value > 0 else None


class AirframesClient:
    """Async Airframes API client.

    Optional request ceilings (AIRFRAMES_MAX_REQUESTS_PER_MINUTE / _PER_HOUR, or the
    max_per_minute / max_per_hour arguments) cap how many API requests this server makes,
    whatever its users ask for; used by the public demo (#38). Over a ceiling, a request
    fails with a friendly "busy" message instead of reaching Airframes.
    """

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        timeout: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
        max_per_minute: int | None = None,
        max_per_hour: int | None = None,
    ) -> None:
        self.api_key = api_key if api_key is not None else os.environ.get("AIRFRAMES_API_KEY", "")
        self.api_key = self.api_key.strip() or None  # a stray space or newline would be rejected
        self.base_url = (base_url or os.environ.get("AIRFRAMES_API_URL") or DEFAULT_BASE_URL).rstrip("/")
        headers = {
            "Accept": "application/json",
            "User-Agent": f"airframes-mcp/{__version__} (+https://github.com/IanWesterGitHub/airframes-mcp)",
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        self._http = httpx.AsyncClient(
            base_url=self.base_url, headers=headers, timeout=timeout, transport=transport
        )
        self.max_per_minute = max_per_minute or _env_int("AIRFRAMES_MAX_REQUESTS_PER_MINUTE")
        self.max_per_hour = max_per_hour or _env_int("AIRFRAMES_MAX_REQUESTS_PER_HOUR")
        self._sent: deque[float] = deque()

    def _take_budget(self) -> None:
        if not (self.max_per_minute or self.max_per_hour):
            return
        now = time.monotonic()
        while self._sent and self._sent[0] <= now - 3600:
            self._sent.popleft()
        last_minute = sum(1 for t in self._sent if t > now - 60)
        if (self.max_per_minute and last_minute >= self.max_per_minute) or \
                (self.max_per_hour and len(self._sent) >= self.max_per_hour):
            notify.busy("requests-cap", "it has reached its own cap on requests to Airframes "
                        f"({self.max_per_minute or '-'} a minute, {self.max_per_hour or '-'} an hour)")
            raise AirframesError(
                "This server is busy (it has reached its limit on requests to Airframes). "
                "Try again in a few minutes, or ask for less data at once.")
        self._sent.append(now)

    async def aclose(self) -> None:
        await self._http.aclose()

    async def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        """GET a path; returns parsed JSON, or None when the API returns an empty result.

        On 429 (rate limited) it waits for Retry-After (up to MAX_RETRY_WAIT_S) and
        retries once.
        """
        if params:
            params = {k: v for k, v in params.items() if v is not None and v != ""}
        resp = await self._send(path, params)
        if resp.status_code == 429:
            wait = _retry_after(resp)
            if wait is not None and wait <= MAX_RETRY_WAIT_S:
                await asyncio.sleep(wait)
                resp = await self._send(path, params)
        return self._handle(resp)

    async def _send(self, path: str, params: dict[str, Any] | None) -> httpx.Response:
        self._take_budget()
        try:
            return await self._http.get(path, params=params or None)
        except httpx.TimeoutException as e:
            raise AirframesError("The Airframes API did not respond in time. Try again shortly.") from e
        except httpx.HTTPError as e:
            raise AirframesError(f"Could not reach the Airframes API: {e.__class__.__name__}") from e

    def _handle(self, resp: httpx.Response) -> Any:
        if resp.status_code in (401, 403):
            if self.api_key:
                raise AirframesError(
                    f"Airframes rejected this server's API key (HTTP {resp.status_code}). Check that "
                    "AIRFRAMES_API_KEY is correct and the key is still active in your Airframes.io account.")
            raise AirframesError(
                f"Airframes requires an API key (HTTP {resp.status_code}) and this server doesn't have one. "
                "Set AIRFRAMES_API_KEY; you can create a free key in your account on the Airframes.io website.")
        if resp.status_code == 429:
            notify.busy("airframes-429", "the Airframes API rate-limited it (HTTP 429)")
            wait = resp.headers.get("Retry-After")
            raise AirframesError(
                "Airframes API rate limit reached." + (f" Retry after {wait} seconds." if wait else "")
            )
        if resp.status_code == 404:
            return None
        if resp.status_code >= 400:
            raise AirframesError(f"Airframes API error {resp.status_code}.")

        if not resp.content or not resp.content.strip():
            return None
        data = resp.json()
        if data in ({}, [], None):
            return None
        return data

    async def airframe_by(self, kind: str, value: str) -> dict | None:
        if kind not in ("tail", "icao", "iata"):
            raise ValueError(f"unknown lookup kind: {kind}")
        return await self.get(f"/v1/airframes/{kind}/{quote(value, safe='')}")
