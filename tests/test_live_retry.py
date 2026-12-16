"""The daily live check's retry-on-timeout and slow/changed verdict (tests/live/patient.py)."""

import httpx
import pytest

from airframes_mcp.client import AirframesError
from live import patient


@pytest.fixture
def make(monkeypatch):
    monkeypatch.setattr(patient, "RETRY_WAIT_S", 0)

    def build(*outcomes):
        """A client whose requests give these outcomes in turn, repeating the last."""
        calls = []

        def handler(request):
            calls.append(request)
            outcome = outcomes[min(len(calls), len(outcomes)) - 1]
            if isinstance(outcome, Exception):
                raise outcome
            return httpx.Response(outcome, json={"ok": True})

        client = patient.PatientClient(api_key="k", transport=httpx.MockTransport(handler))
        client.slowness = patient.Slowness()
        return client, calls
    return build


async def test_timeout_is_retried(make):
    client, calls = make(httpx.ReadTimeout("slow"), 200)
    assert await client.get("/x") == {"ok": True}
    assert len(calls) == 2
    assert client.slowness.recovered == ["/x"] and not client.slowness.gave_up


async def test_gives_up_after_repeated_timeouts(make):
    client, calls = make(httpx.ReadTimeout("slow"))
    with pytest.raises(AirframesError, match="did not respond in time"):
        await client.get("/x")
    assert len(calls) == 1 + patient.RETRIES_PER_REQUEST
    assert client.slowness.gave_up == ["/x"]


async def test_retries_are_capped_for_the_run(make):
    client, calls = make(httpx.ReadTimeout("slow"))
    for _ in range(10):
        with pytest.raises(AirframesError):
            await client.get("/x")
    assert len(calls) == 10 + patient.RETRIES_PER_RUN


@pytest.mark.parametrize("outcome", [500, httpx.ConnectError("down")])
async def test_other_errors_are_not_retried(make, outcome):
    client, calls = make(outcome)
    with pytest.raises(AirframesError):
        await client.get("/x")
    assert len(calls) == 1 and not client.slowness.gave_up


def test_cause():
    s = patient.Slowness()
    assert s.cause is None
    s.record_failure("a", timed_out=True)
    assert s.cause == "slow"
    s.record_failure("b", timed_out=False)
    assert s.cause == "check"
