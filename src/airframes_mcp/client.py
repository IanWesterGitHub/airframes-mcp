"""Thin async client for the Airframes.io REST API."""

from __future__ import annotations

import asyncio
import os
from typing import Any
from urllib.parse import quote

import httpx

from airframes_mcp import __version__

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


class AirframesClient:
    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        timeout: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.api_key = api_key if api_key is not None else os.environ.get("AIRFRAMES_API_KEY") or None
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
        try:
            return await self._http.get(path, params=params or None)
        except httpx.TimeoutException as e:
            raise AirframesError("The Airframes API did not respond in time. Try again shortly.") from e
        except httpx.HTTPError as e:
            raise AirframesError(f"Could not reach the Airframes API: {e.__class__.__name__}") from e

    def _handle(self, resp: httpx.Response) -> Any:
        if resp.status_code == 401:
            hint = "Check AIRFRAMES_API_KEY." if self.api_key else "Set AIRFRAMES_API_KEY (get one from your account on the Airframes.io website)."
            raise AirframesError(f"Airframes API rejected the request (401). {hint}")
        if resp.status_code == 429:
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
