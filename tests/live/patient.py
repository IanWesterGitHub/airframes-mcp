"""Telling "Airframes is slow" apart from "the API has changed" in the daily live check."""

from __future__ import annotations

import asyncio

import httpx

from airframes_mcp.client import AirframesClient, AirframesError

RETRIES_PER_REQUEST = 2
RETRIES_PER_RUN = 6  # shared by the whole run, so a long outage can't outlast the job
RETRY_WAIT_S = 15.0


class Slowness:
    """Timeout bookkeeping for one test run."""

    def __init__(self) -> None:
        self.retries_left = RETRIES_PER_RUN
        self.recovered: list[str] = []  # requests that worked on a retry
        self.gave_up: list[str] = []    # requests that timed out every time
        self.failed_slow: list[str] = []
        self.failed_other: list[str] = []

    def record_failure(self, test: str, timed_out: bool) -> None:
        (self.failed_slow if timed_out else self.failed_other).append(test)

    @property
    def cause(self) -> str | None:
        """"slow" only if every failed test had a request time out for good."""
        if self.failed_other:
            return "check"
        return "slow" if self.failed_slow else None


run = Slowness()


class PatientClient(AirframesClient):
    """AirframesClient that waits and retries when a request times out."""

    slowness = run

    async def _send(self, path, params) -> httpx.Response:
        for attempt in range(RETRIES_PER_REQUEST + 1):
            try:
                resp = await super()._send(path, params)
            except AirframesError as e:
                if not isinstance(e.__cause__, httpx.TimeoutException):
                    raise
                if attempt == RETRIES_PER_REQUEST or self.slowness.retries_left <= 0:
                    self.slowness.gave_up.append(path)
                    raise
                self.slowness.retries_left -= 1
                await asyncio.sleep(RETRY_WAIT_S)
            else:
                if attempt:
                    self.slowness.recovered.append(path)
                return resp
        raise AssertionError("unreachable")
