"""Tests for find_airframe, run through a real MCP client against a mocked Airframes API."""

import httpx
import pytest
import respx
from mcp.client.client import Client

from airframes_mcp.client import AirframesClient
from airframes_mcp.server import build_server

BASE = "https://api.test"

SAMPLE = {
    "id": 4242,
    "tail": "G-EUUA",
    "icao": "400A0B",
    "icaoType": "A319",
    "description": "Airbus A319-131",
    "manufacturer": "Airbus",
    "owner": "British Airways",
    "military": False,
    "faaPia": False,
    "faaLadd": False,
    "messagesCount": 10523,
    "airline": {"name": "British Airways", "icao": "BAW", "iata": "BA", "id": 7},
    "messages": [{"id": i, "text": "x" * 200} for i in range(50)],
    "flights": [{"id": 1}],
}


@pytest.fixture
def api():
    with respx.mock(base_url=BASE, assert_all_called=False) as mock:
        yield mock


async def call(args, api_key="af_test"):
    server = build_server(AirframesClient(api_key=api_key, base_url=BASE))
    async with Client(server) as client:
        result = await client.call_tool("find_airframe", args)
    assert not result.is_error, result
    return result.structured_content


async def test_tool_is_listed_as_read_only():
    server = build_server(AirframesClient(api_key="x", base_url=BASE))
    async with Client(server) as client:
        tools = (await client.list_tools()).tools
    tool = next(t for t in tools if t.name == "find_airframe")
    assert tool.annotations.read_only_hint is True


async def test_tail_lookup_trims_large_fields_and_sends_key(api):
    route = api.get("/v1/airframes/tail/G-EUUA").respond(json=SAMPLE)
    out = await call({"identifier": "g-euua"})
    assert out["found"] is True and out["matched_by"] == "tail"
    af = out["airframe"]
    assert af["icaoType"] == "A319" and af["airline"] == {"name": "British Airways", "icao": "BAW", "iata": "BA"}
    assert "messages" not in af and "flights" not in af
    assert route.calls.last.request.headers["Authorization"] == "Bearer af_test"


async def test_auto_tries_icao_then_falls_back_to_tail(api):
    icao = api.get("/v1/airframes/icao/ABCDEF").respond(200, content=b"")
    tail = api.get("/v1/airframes/tail/ABCDEF").respond(json={**SAMPLE, "tail": "ABCDEF"})
    out = await call({"identifier": "abcdef"})
    assert icao.called and tail.called
    assert out["matched_by"] == "tail"


async def test_icao_hit(api):
    api.get("/v1/airframes/icao/400A0B").respond(json=SAMPLE)
    out = await call({"identifier": "400a0b"})
    assert out["matched_by"] == "icao" and out["airframe"]["tail"] == "G-EUUA"


async def test_not_found_on_empty_object(api):
    api.get("/v1/airframes/tail/G-NONE").respond(json={})
    out = await call({"identifier": "G-NONE"})
    assert out == {"found": False, "searched": ["tail"], "identifier": "G-NONE"}


async def test_401_gives_key_hint(api):
    api.get("/v1/airframes/tail/G-EUUA").respond(401, json={"message": "Unauthorized"})
    out = await call({"identifier": "G-EUUA"}, api_key="")
    assert out["found"] is False and "AIRFRAMES_API_KEY" in out["error"]


async def test_429_reports_retry_after(api):
    api.get("/v1/airframes/tail/G-EUUA").respond(429, headers={"Retry-After": "42"})
    out = await call({"identifier": "G-EUUA"})
    assert "rate limit" in out["error"] and "42" in out["error"]


async def test_network_failure_is_friendly(api):
    api.get("/v1/airframes/tail/G-EUUA").mock(side_effect=httpx.ConnectError("boom"))
    out = await call({"identifier": "G-EUUA"})
    assert out["found"] is False and "Could not reach" in out["error"]


async def test_identifier_is_url_encoded(api):
    route = api.get(url__regex=r".*/v1/airframes/tail/.*").respond(json={})
    await call({"identifier": "N1/../x"})
    assert "%2F" in str(route.calls.last.request.url)
