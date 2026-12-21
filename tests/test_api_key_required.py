"""What people see now that Airframes rejects requests without a valid API key."""

import httpx
import pytest
from mcp.client.client import Client

from airframes_mcp.client import AirframesClient
from airframes_mcp.server import build_server

CALLS = {
    "find_airframe": {"identifier": "G-VNEW"},
    "find_flight": {"flight_number": "BA117"},
    "recent_messages": {"identifier": "G-VNEW"},
    "flight_track": {"flight_id": "5"},
    "flights_in_area": {"lat": 53.2, "lon": -2.37},
    "airport_flights": {"airport": "EGCC"},
    "get_flight": {"flight_id": "5"},
    "flight_messages": {"flight_id": "5"},
    "station_status": {"station": "CRANAGE01"},
    "nearby_stations": {"station": "CRANAGE01"},
    "station_messages": {"station": "CRANAGE01"},
    "station_summary": {"station": "CRANAGE01"},
    "station_aircraft": {"station": "CRANAGE01"},
    "search_messages": {"text": "POS"},
    "find_alerts": {},
}


@pytest.mark.parametrize("status", [401, 403])
@pytest.mark.parametrize("key,expected", [("", "requires an API key"), ("af_bad", "rejected this server's API key")])
@pytest.mark.parametrize("tool", CALLS)
async def test_every_lookup_explains_the_key_problem(tool, key, expected, status):
    transport = httpx.MockTransport(lambda r: httpx.Response(status, json={"message": "Authentication failed"}))
    async with Client(build_server(AirframesClient(api_key=key, transport=transport))) as client:
        out = (await client.call_tool(tool, CALLS[tool])).structured_content
    assert out["found"] is False
    assert expected in out["error"] and "AIRFRAMES_API_KEY" in out["error"]
    assert "note" not in out  # never "no flight matched" when nothing could be searched


async def test_key_is_sent_on_every_request_and_trimmed(monkeypatch):
    monkeypatch.setenv("AIRFRAMES_API_KEY", " af_test\n")
    seen = []

    def handler(request):
        seen.append(request.headers.get("Authorization"))
        return httpx.Response(200, json=[])

    async with Client(build_server(AirframesClient(transport=httpx.MockTransport(handler)))) as client:
        for tool, args in CALLS.items():
            await client.call_tool(tool, args)
    assert seen and set(seen) == {"Bearer af_test"}


def test_blank_key_counts_as_no_key(monkeypatch):
    monkeypatch.setenv("AIRFRAMES_API_KEY", "  ")
    assert AirframesClient().api_key is None
