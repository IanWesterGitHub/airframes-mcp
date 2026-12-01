"""Tests for the optional bearer-token protection on the HTTP transport."""

import httpx
import pytest

from airframes_mcp.auth import BearerTokenMiddleware
from airframes_mcp.client import AirframesClient
from airframes_mcp.server import build_server

TOKEN = "t0ken-for-tests-0123456789abcdef"


def make_app():
    server = build_server(AirframesClient(api_key="x", base_url="https://api.test"))
    return BearerTokenMiddleware(server.streamable_http_app(host="0.0.0.0"), TOKEN)


INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                   "clientInfo": {"name": "t", "version": "1"}}}
HDRS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


async def _post(app, headers):
    # Run the app's lifespan (starts the MCP session manager) around the request.
    from asgi_lifespan import LifespanManager  # type: ignore
    async with LifespanManager(app) as mgr:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=mgr.app), base_url="http://t") as c:
            return await c.post("/mcp", json=INIT, headers={**HDRS, **headers})


async def test_rejects_missing_and_wrong_token():
    app = make_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r1 = await c.post("/mcp", json=INIT, headers=HDRS)
        r2 = await c.post("/mcp", json=INIT, headers={**HDRS, "Authorization": "Bearer wrong"})
    assert r1.status_code == 401 and r2.status_code == 401
    assert r1.headers["www-authenticate"].startswith("Bearer")


async def test_well_known_is_404_even_without_token():
    app = make_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.get("/.well-known/oauth-protected-resource/mcp")
    assert r.status_code == 404


async def test_accepts_correct_token():
    pytest.importorskip("asgi_lifespan")
    r = await _post(make_app(), {"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200, r.text
    assert "airframes" in r.text


def test_short_token_refused():
    with pytest.raises(ValueError):
        BearerTokenMiddleware(lambda *a: None, "short")


@pytest.mark.parametrize("header", [
    {"X-API-Key": TOKEN}, {"x-auth-token": TOKEN}, {"Authorization": f"bearer {TOKEN}"},
])
async def test_accepts_alternative_headers(header):
    pytest.importorskip("asgi_lifespan")
    r = await _post(make_app(), header)
    assert r.status_code == 200, r.text


async def test_rejects_wrong_x_api_key():
    app = make_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.post("/mcp", json=INIT, headers={**HDRS, "X-API-Key": "nope"})
    assert r.status_code == 401


async def test_accepts_token_query_parameter():
    """ChatGPT can't send custom headers, so the token can ride on the URL."""
    pytest.importorskip("asgi_lifespan")
    from asgi_lifespan import LifespanManager  # type: ignore
    app = make_app()
    async with LifespanManager(app) as mgr:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=mgr.app), base_url="http://t") as c:
            r = await c.post(f"/mcp?token={TOKEN}", json=INIT, headers=HDRS)
    assert r.status_code == 200, r.text


async def test_rejects_wrong_token_query_parameter():
    app = make_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r1 = await c.post("/mcp?token=wrong", json=INIT, headers=HDRS)
        r2 = await c.post("/mcp?other=" + TOKEN, json=INIT, headers=HDRS)
    assert r1.status_code == 401 and r2.status_code == 401
