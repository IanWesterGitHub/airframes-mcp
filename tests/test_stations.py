"""Tests for station_status and station_messages, including that private fields never leak."""

import json

import pytest
import respx
from mcp.client.client import Client

from airframes_mcp.client import AirframesClient
from airframes_mcp.server import build_server

BASE = "https://api.test"

STATION = {
    "id": 237370317,
    "ident": "CRANAGE01",
    "type": "airframes",
    "status": "active",
    "sourceApplication": "dumpvdl2",
    "sourceType": "vdl2",
    "equipmentSdr": "RTL-SDR Blog V4",
    "nearestAirportIcao": "EGCC",
    "messagesCount": 1234567,
    "lastReportAt": "2026-12-01T11:10:00Z",
    # private fields that must never be returned
    "ipAddress": "81.2.3.4",
    "latitude": 53.2001, "longitude": -2.3802,
    "userLatitude": 53.2001, "userLongitude": -2.3802,
    "geoipLatitude": 53.1, "geoipLongitude": -2.2,
    "user": {"id": 9, "username": "ian", "email": "ian@example.com"},
    "fuzzedLatitude": 53.2, "fuzzedLongitude": -2.4,
    # coverage: a point ~60nm due north and ~120nm due south-west-ish
    "coverage": {"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": {
        "type": "Polygon", "coordinates": [[[-2.4, 54.2], [-4.9, 51.8], [-1.0, 53.0], [-2.4, 54.2]]]}}]},
    "circles": {"huge": "x" * 5000},
}

FEEDS = {"stationId": 237370317, "connected": True, "at": "2026-12-01T11:10:05Z", "feeds": [
    {"mode": "vdl2", "label": "VDL2 136.975", "state": "live", "frequenciesHz": [136975000, 136725000],
     "lastMessageAt": "2026-12-01T11:09:58Z", "messages": 4821, "reconnects": 1, "upMs": 36_000_000}]}


@pytest.fixture
def api():
    with respx.mock(base_url=BASE, assert_all_called=False) as mock:
        mock.get("/v1/messages").respond(json=[])   # default: no messages in the last hour
        yield mock


async def call(tool, args):
    server = build_server(AirframesClient(api_key="af_test", base_url=BASE))
    async with Client(server) as client:
        result = await client.call_tool(tool, args)
    assert not result.is_error, result
    return result.structured_content


async def test_station_status_by_id(api):
    api.get("/v1/stations/237370317").respond(json=STATION)
    api.get("/v1/stations/237370317/feeds").respond(json=FEEDS)
    cov_route = api.get("/v1/stations/237370317/coverage").respond(json=STATION["coverage"])
    out = await call("station_status", {"station": "237370317"})

    assert out["found"] and out["station"]["ident"] == "CRANAGE01"
    assert cov_route.calls.last.request.url.params["timeFilter"] == "24hours"
    feed = out["feeds"]["feeds"][0]
    assert feed["frequenciesMHz"] == [136.975, 136.725] and feed["uptimeHours"] == 10.0
    cov = out["coverage"]
    assert cov["northmostLat"] == 54.2 and cov["southmostLat"] == 51.8
    assert cov["westmostLon"] == -4.9 and cov["spanNorthSouthNm"] == 144


async def test_udp_station_gets_helpful_feeds_note(api):
    api.get("/v1/stations/237370317").respond(json=STATION)
    api.get("/v1/stations/237370317/feeds").respond(json={"stationId": 237370317, "connected": False,
                                                           "at": None, "feeds": []})
    api.get("/v1/stations/237370317/coverage").respond(json={})
    out = await call("station_status", {"station": "237370317"})
    assert "sends data directly" in out["feeds"]["note"]


async def test_station_status_never_leaks_private_fields(api):
    api.get("/v1/stations/237370317").respond(json=STATION)
    api.get("/v1/stations/237370317/feeds").respond(json=FEEDS)
    api.get("/v1/stations/237370317/coverage").respond(json=STATION["coverage"])
    out = await call("station_status", {"station": "237370317"})
    text = json.dumps(out)
    for secret in ("81.2.3.4", "ian@example.com", "username", "geoip", "userLatitude", "huge", "53.1"):
        assert secret not in text, secret
    # Privacy off + owner-set: Airframes publishes the exact position, so we show it, labelled.
    pos = out["station"]["position"]
    assert pos["lat"] == 53.2001 and pos["kind"] == "owner-set" and pos["privacyOn"] is False


async def test_station_position_kinds(api):
    for extra, kind, lat in (
        ({"useFuzzedLocation": True, "latitude": 53.2, "longitude": -2.4}, "fuzzed", 53.2),
        ({"latitude": 53.1, "longitude": -2.2, "userLatitude": None, "userLongitude": None}, "geoip", 53.1),
    ):
        api.get("/v1/stations/237370317").respond(json={**STATION, **extra})
        api.get("/v1/stations/237370317/feeds").respond(json=FEEDS)
        api.get("/v1/stations/237370317/coverage").respond(json={})
        pos = (await call("station_status", {"station": "237370317"}))["station"]["position"]
        assert pos["kind"] == kind and pos["lat"] == lat


async def test_station_status_messages_last_hour(api):
    api.get("/v1/stations/237370317").respond(json=STATION)
    api.get("/v1/stations/237370317/feeds").respond(json=FEEDS)
    api.get("/v1/stations/237370317/coverage").respond(json={})
    route = api.get("/v1/messages").respond(json=[{"id": i, "label": "H1"} for i in range(37)])
    out = await call("station_status", {"station": "237370317"})
    assert out["messagesLastHour"] == 37
    assert route.calls.last.request.url.params["station_ids"] == "237370317"


async def test_station_status_by_ident_and_optional_failures(api):
    api.get("/v1/stations/ident/CRANAGE01").respond(json={**STATION, "coverage": None})
    api.get("/v1/stations/237370317/feeds").respond(401)
    api.get("/v1/stations/237370317/coverage").respond(500)
    out = await call("station_status", {"station": "CRANAGE01"})
    assert out["found"] and "401" in out["feeds"]["unavailable"]
    assert "500" in out["coverage"]["unavailable"]


async def test_station_not_found(api):
    api.get("/v1/stations/ident/NOPE").respond(200, content=b"null")
    out = await call("station_status", {"station": "NOPE"})
    assert out == {"found": False, "station": "NOPE"}


async def test_station_messages(api):
    api.get("/v1/stations/237370317").respond(json=STATION)
    route = api.get("/v1/messages").respond(json=[{"id": 1, "label": "H1", "text": "HELLO",
        "timestamp": "2026-12-01T11:00:00Z", "station": {"id": 237370317, "ident": "CRANAGE01"}}])
    out = await call("station_messages", {"station": "237370317", "hours": 2})
    assert route.calls.last.request.url.params["station_ids"] == "237370317"
    assert out["count"] == 1 and out["messages"][0]["heardBy"] == ["CRANAGE01"]
