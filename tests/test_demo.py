"""Demo mode (#38): signed tokens, quotas, redaction, request ceilings."""

import logging
import time

import httpx
import pytest
import respx

from airframes_mcp.client import AirframesClient, AirframesError
from airframes_mcp.demo import (DemoLimits, DemoTokenMiddleware, DemoUsage, RedactTokenFilter,
                                mint_token, verify_token)
from airframes_mcp.server import DEMO_NOTE, build_server

SECRET = "s" * 40
NOW = 1_800_000_000


# --- tokens ------------------------------------------------------------------------------

def test_token_roundtrip_and_expiry():
    t = mint_token(SECRET, 3600, now=NOW, jti="abc123")
    assert t.startswith("afd1.") and t.count(".") == 2
    info = verify_token(SECRET, t, now=NOW + 10)
    assert info.jti == "abc123" and info.exp == NOW + 3600
    assert verify_token(SECRET, t, now=NOW + 3600) is None            # expired


def test_token_rejects_tampering_and_wrong_secret():
    t = mint_token(SECRET, 3600, now=NOW)
    prefix, body, sig = t.split(".")
    forged_body = body[:-2] + ("AA" if body[-2:] != "AA" else "BB")
    assert verify_token(SECRET, f"{prefix}.{forged_body}.{sig}", now=NOW) is None
    assert verify_token("x" * 40, t, now=NOW) is None
    assert verify_token(SECRET, "afd1.only-two", now=NOW) is None
    assert verify_token(SECRET, "a-private-instance-token-that-is-not-a-demo-token", now=NOW) is None


def test_known_vector_matches_worker_format():
    # Fixed vector, shared with the token page Worker's tests so both sides agree.
    t = mint_token("0123456789abcdef0123456789abcdef", 86400, now=1_800_000_000, jti="00112233aabbccdd")
    assert t.split(".")[1] == ("eyJ2IjoxLCJpYXQiOjE4MDAwMDAwMDAsImV4cCI6MTgwMDA4NjQwMCwianRpIjoi"
                               "MDAxMTIyMzNhYWJiY2NkZCJ9")
    assert verify_token("0123456789abcdef0123456789abcdef", t, now=1_800_000_001)


# --- quotas ------------------------------------------------------------------------------

def test_per_token_and_global_limits():
    lim = DemoLimits(per_token=3, per_hour=5, per_day=100)
    use = DemoUsage()
    a = verify_token(SECRET, mint_token(SECRET, 3600, now=NOW, jti="a"), now=NOW)
    b = verify_token(SECRET, mint_token(SECRET, 3600, now=NOW, jti="b"), now=NOW)
    assert all(use.check_and_count(a, 1, lim, now=NOW) is None for _ in range(3))
    assert "used all 3" in use.check_and_count(a, 1, lim, now=NOW)
    assert use.check_and_count(b, 1, lim, now=NOW) is None
    assert use.check_and_count(b, 1, lim, now=NOW) is None
    assert "busy" in use.check_and_count(b, 1, lim, now=NOW)       # global hour cap (5)
    assert use.check_and_count(b, 1, lim, now=NOW + 3601) is None  # hour rolled on


# --- middleware ----------------------------------------------------------------------------

async def _echo_app(scope, receive, send):
    body = b""
    while True:
        m = await receive()
        body += m.get("body", b"")
        if not m.get("more_body"):
            break
    await send({"type": "http.response.start", "status": 200,
                "headers": [(b"content-type", b"application/json")]})
    await send({"type": "http.response.body", "body": body or b"{}"})


def _client(limits=None):
    mw = DemoTokenMiddleware(_echo_app, SECRET, limits or DemoLimits(per_token=2, per_hour=50, per_day=50))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=mw), base_url="http://t")


CALL = {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "find_airframe"}}


async def test_middleware_requires_valid_demo_token():
    async with _client() as c:
        assert (await c.post("/mcp", json=CALL)).status_code == 401
        assert (await c.post("/mcp?token=nonsense", json=CALL)).status_code == 401
        expired = mint_token(SECRET, 10, now=time.time() - 100)
        r = await c.post(f"/mcp?token={expired}", json=CALL)
        assert r.status_code == 401 and "expired" in r.json()["message"]
        assert (await c.get("/.well-known/oauth-authorization-server")).status_code == 404


async def test_middleware_counts_only_tool_calls_and_replays_body():
    t = mint_token(SECRET, 3600)
    async with _client() as c:
        for _ in range(3):   # tools/list is free
            r = await c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                             headers={"x-api-key": t})
            assert r.status_code == 200 and r.json()["method"] == "tools/list"
        r1 = await c.post(f"/mcp?token={t}", json=CALL)
        assert r1.json() == CALL and r1.headers["x-demo-calls-remaining"] == "1"
        r2 = await c.post("/mcp", json=CALL, headers={"authorization": f"Bearer {t}"})
        assert r2.json() == CALL
        r3 = await c.post(f"/mcp?token={t}", json=CALL)
        err = r3.json()
        assert r3.status_code == 200 and err["id"] == 7 and err["result"]["isError"] is True
        assert "used all 2" in err["result"]["content"][0]["text"] and "resultType" not in err["result"]
        r4 = await c.post(f"/mcp?token={t}", json=CALL, headers={"mcp-protocol-version": "2026-07-28"})
        assert r4.json()["result"]["resultType"] == "complete"


async def test_usage_log_lines_never_contain_the_token(capsys):
    t = mint_token(SECRET, 3600, jti="secretjti")
    async with _client() as c:
        await c.post(f"/mcp?token={t}", json=CALL)
        await c.post(f"/mcp?token={t}", json={**CALL, "params": {"name": "Robert'); DROP"}})
        r = await c.post(f"/mcp?token={t}", json=CALL)
    out = capsys.readouterr().out
    assert out.splitlines() == ["DEMO new-link", "DEMO call tool=find_airframe",
                                "DEMO call tool=other", "DEMO refused reason=token-limit"]
    assert t not in out and "secretjti" not in out
    text = r.json()["result"]["content"][0]["text"]
    assert "airframes.trybyte.dev" in text and "tomorrow" not in text


async def test_middleware_denylist():
    t = mint_token(SECRET, 3600, jti="badbad")
    async with _client(DemoLimits(deny=frozenset({"badbad"}))) as c:
        assert (await c.post(f"/mcp?token={t}", json=CALL)).status_code == 401


def test_short_secret_refused():
    with pytest.raises(ValueError):
        DemoTokenMiddleware(_echo_app, "short")


# --- logs, server, client ceilings -----------------------------------------------------------

def test_access_log_redacts_token():
    rec = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                            ("1.2.3.4:5", "POST", "/mcp?token=afd1.abc.def&x=1", "1.1", 200), None)
    RedactTokenFilter().filter(rec)
    assert "afd1" not in rec.getMessage() and "token=[redacted]&x=1" in rec.getMessage()


def test_demo_server_instructions():
    assert DEMO_NOTE.strip() in build_server(demo=True).instructions
    assert "public, time-limited demo" not in build_server().instructions


async def test_client_request_ceiling():
    with respx.mock(base_url="https://api.test") as api:
        api.get("/v1/x").respond(json={"ok": True})
        c = AirframesClient(api_key="k", base_url="https://api.test", max_per_minute=2)
        await c.get("/v1/x")
        await c.get("/v1/x")
        with pytest.raises(AirframesError, match="busy"):
            await c.get("/v1/x")


async def test_page_cap(monkeypatch):
    from airframes_mcp.tools.messages import fetch_raw_messages
    monkeypatch.setenv("AIRFRAMES_MAX_PAGES", "2")
    with respx.mock(base_url="https://api.test") as api:
        route = api.get("/v1/messages").respond(json=[{"id": i} for i in range(100, 0, -1)])
        rows, truncated = await fetch_raw_messages(
            AirframesClient(api_key="k", base_url="https://api.test"), {}, hours=1, max_pages=10)
    assert route.call_count == 2 and truncated
