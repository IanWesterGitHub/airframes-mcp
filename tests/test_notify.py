import asyncio

import httpx
import pytest
import respx

from airframes_mcp import notify
from airframes_mcp.client import AirframesClient, AirframesError

HOOK = "https://discord.com/api/webhooks/123/placeholder"


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    notify._last_sent.clear()
    monkeypatch.setenv("BUSY_ALERT_WEBHOOK", HOOK)
    monkeypatch.setenv("BUSY_ALERT_NAME", "airframes demo")
    yield
    notify._last_sent.clear()


async def _drain():
    while notify._tasks:
        await asyncio.gather(*list(notify._tasks))


@respx.mock
async def test_busy_alert_posts_once_per_cooldown():
    route = respx.post(HOOK).mock(return_value=httpx.Response(204))
    notify.busy("demo-hour", "hourly limit reached")
    notify.busy("demo-hour", "hourly limit reached")   # within cooldown: dropped
    notify.busy("demo-day", "daily limit reached")     # different kind: sent
    await _drain()
    assert route.call_count == 2
    sent = route.calls[0].request.content.decode()
    assert "airframes demo is busy: hourly limit reached" in sent and '"content"' in sent


@respx.mock
async def test_no_webhook_means_no_alert(monkeypatch):
    monkeypatch.delenv("BUSY_ALERT_WEBHOOK")
    route = respx.post(HOOK).mock(return_value=httpx.Response(204))
    notify.busy("demo-hour", "x")
    await _drain()
    assert route.call_count == 0


@respx.mock
async def test_webhook_failure_is_harmless():
    respx.post(HOOK).mock(side_effect=httpx.ConnectError("down"))
    notify.busy("demo-hour", "x")
    await _drain()   # must not raise


@respx.mock
async def test_requests_cap_triggers_alert():
    route = respx.post(HOOK).mock(return_value=httpx.Response(204))
    respx.get(url__regex=r"https://api\.airframes\.io/.*").mock(return_value=httpx.Response(200, json={}))
    api = AirframesClient(api_key="placeholder-key", max_per_minute=1)
    await api.get("/v1/airframes/tail/G-VNEW")
    with pytest.raises(AirframesError):
        await api.get("/v1/airframes/tail/G-VNEW")
    await _drain()
    await api.aclose()
    assert route.call_count == 1
    assert "cap on requests to Airframes" in route.calls[0].request.content.decode()
