"""Tests for recent_messages, get_flight and flight_messages against a mocked Airframes API."""

import pytest
import respx
from mcp.client.client import Client

from airframes_mcp.client import AirframesClient
from airframes_mcp.server import build_server

BASE = "https://api.test"

AIRFRAME = {"id": 15885, "tail": "C-FIUW", "icao": "C0173F", "icaoType": "B77W"}

MESSAGE = {
    "id": 9001,
    "timestamp": "2026-12-01T10:30:00Z",
    "tail": "C-FIUW",
    "flightNumber": "AC856",
    "label": "H1",
    "text": "POSN51234W001234,FL350" + "X" * 1000,
    "sourceType": "vdl2",
    "frequency": 136.975,
    "station": {"id": 77, "ident": "EGCC-IAN", "uuid": "abc", "ipAddress": "1.2.3.4"},
    "flight": {"id": 555, "flight": "AC856", "events": [1, 2, 3]},
    "airframe": AIRFRAME,
    "data": "raw bytes we don't want",
}

FLIGHT = {
    "id": 555,
    "flight": "AC856",
    "flightIcao": "ACA856",
    "status": "en-route",
    "phase": "cruise",
    "airframe": {**AIRFRAME, "flights": [{"id": 1}] * 50},
    "airline": {"id": 3, "name": "Air Canada", "icao": "ACA", "iata": "AC"},
    "departingAirport": {"id": 1, "icao": "EGLL", "iata": "LHR", "name": "Heathrow", "runways": [1, 2]},
    "destinationAirport": {"id": 2, "icao": "CYYZ", "iata": "YYZ", "name": "Toronto Pearson"},
    "latitude": 54.1,
    "longitude": -20.5,
    "altitude": 35000,
    "events": [{"id": str(i), "code": "POS", "title": "Position report", "eventAt": f"2026-12-01T09:{i:02d}:00Z"}
               for i in range(20)],
    "messages": [MESSAGE] * 40,
}


@pytest.fixture
def api():
    with respx.mock(base_url=BASE, assert_all_called=False) as mock:
        yield mock


async def call(tool, args):
    server = build_server(AirframesClient(api_key="af_test", base_url=BASE))
    async with Client(server) as client:
        result = await client.call_tool(tool, args)
    assert not result.is_error, result
    return result.structured_content


async def test_all_tools_registered_read_only():
    server = build_server(AirframesClient(api_key="x", base_url=BASE))
    async with Client(server) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert set(tools) == {"find_airframe", "recent_messages", "find_flight", "get_flight",
                          "flight_messages", "station_status", "station_messages", "station_aircraft",
                          "station_summary", "search_messages", "find_alerts",
                          "nearby_stations", "flight_track", "flights_in_area", "airport_flights",
                          "decode_message"}
    assert all(t.annotations.read_only_hint for t in tools.values())


async def test_recent_messages_resolves_airframe_and_trims(api):
    api.get("/v1/airframes/tail/C-FIUW").respond(json=AIRFRAME)
    route = api.get("/v1/messages").respond(json=[MESSAGE])
    out = await call("recent_messages", {"identifier": "c-fiuw", "hours": 6, "limit": 500, "labels": "H1"})

    q = route.calls.last.request.url.params
    assert q["airframe_ids"] == "15885" and q["limit"] == "100" and q["labels"] == "H1"
    assert "text" not in q and q["since"].endswith("Z")

    assert out["found"] and out["count"] == 1 and out["aircraft"]["tail"] == "C-FIUW"
    m = out["messages"][0]
    assert m["flightId"] == 555 and m["label"] == "H1"
    assert m["heardBy"] == ["EGCC-IAN"] and "station" not in m  # no IP/uuid leaked
    assert len(m["text"]) <= 601 and "data" not in m and "airframe" not in m


async def test_recent_messages_unknown_aircraft(api):
    api.get("/v1/airframes/tail/G-NONE").respond(json={})
    out = await call("recent_messages", {"identifier": "G-NONE"})
    assert out["found"] is False and "not in the Airframes database" in out["note"]


async def test_recent_messages_401_on_messages(api):
    api.get("/v1/airframes/tail/C-FIUW").respond(json=AIRFRAME)
    api.get("/v1/messages").respond(401)
    out = await call("recent_messages", {"identifier": "C-FIUW"})
    assert out["found"] is False and "401" in out["error"]


async def test_get_flight_trims_nested(api):
    api.get("/v1/flights/555").respond(json=FLIGHT)
    out = await call("get_flight", {"flight_id": 555})
    f = out["flight"]
    assert f["phase"] == "cruise" and f["altitude"] == 35000
    assert f["departingAirport"] == {"id": 1, "icao": "EGLL", "iata": "LHR", "name": "Heathrow"}
    assert f["airframe"] == {"id": 15885, "tail": "C-FIUW", "icao": "C0173F", "icaoType": "B77W"}
    assert len(f["events"]) == 15 and "messages" not in f
    assert f["events"][0] == {"eventAt": "2026-12-01T09:19:00Z", "code": "POS", "title": "Position report"}


async def test_get_flight_not_found(api):
    api.get("/v1/flights/1").respond(404)
    out = await call("get_flight", {"flight_id": 1})
    assert out == {"found": False, "flight_id": 1}


async def test_flight_messages_uses_messages_endpoint(api):
    route = api.get("/v1/messages").respond(json=[MESSAGE])
    out = await call("flight_messages", {"flight_id": 555, "limit": 10, "hours": 12})
    q = route.calls.last.request.url.params
    assert q["flight_id"] == "555" and q["limit"] == "100"
    assert out["count"] == 1


def _copy(station, ts, text="SAME"):
    return {**MESSAGE, "id": hash((station, ts)), "text": text, "timestamp": ts,
            "station": {"id": 1, "ident": station}}


async def test_duplicates_merged_into_heard_by(api):
    api.get("/v1/airframes/tail/C-FIUW").respond(json=AIRFRAME)
    api.get("/v1/messages").respond(json=[
        _copy("EGBB", "2026-12-01T10:58:03Z"),
        _copy("EGSG", "2026-12-01T10:58:02Z"),
        _copy("EGWU", "2026-12-01T10:57:45Z"),
        _copy("EGBB", "2026-12-01T10:57:09Z", text="OTHER"),
        _copy("EGBB", "2026-12-01T10:40:00Z"),  # same text, but 18 min later: a new message
    ])
    out = await call("recent_messages", {"identifier": "C-FIUW"})
    assert [m["heardBy"] for m in out["messages"]] == [["EGBB", "EGSG", "EGWU"], ["EGBB"], ["EGBB"]]
