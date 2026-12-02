"""Tests for the v0.7 sweep: #21, #22, #23, #24, #26."""

from datetime import datetime, timedelta, timezone

import pytest
import respx
from mcp.client.client import Client

from airframes_mcp.client import AirframesClient
from airframes_mcp.server import build_server
from airframes_mcp.tools.messages import group_by_flight_fn
from airframes_mcp.tools.stations import NO_AIRLINE, aggregate_aircraft, summarise_station_rows

BASE = "https://api.test"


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


def test_22_same_aircraft_with_and_without_hex_merges():
    rows = [
        {"id": 2, "tail": "GIPDP", "label": "4A", "flightNumber": "ZD0000",
         "timestamp": "2026-12-01T17:05:29Z"},
        {"id": 1, "tail": "G-IPDP", "label": "4A", "flightNumber": "ZD0000",
         "timestamp": "2026-12-01T16:28:00Z", "airframe": {"id": 9, "tail": "G-IPDP", "icao": "408323"}},
    ]
    out = aggregate_aircraft(rows)
    assert len(out) == 1
    assert out[0]["icao"] == "408323" and out[0]["messages"] == 2
    assert out[0]["lastHeard"] == "2026-12-01T17:05:29Z"
    assert "flights" not in out[0]   # ZD0000 is a placeholder


def test_23_24_junk_and_placeholder_flights_excluded():
    rows = [
        {"id": 1, "tail": "N815NW", "label": "H1", "flightNumber": "NW0031", "timestamp": "2026-12-01T10:00:00Z"},
        {"id": 2, "tail": "N815NW", "label": "H1", "flightNumber": "NW00\x1c\x1d0", "timestamp": "2026-12-01T10:01:00Z"},
        {"id": 3, "tail": "GIPDP", "label": "4A", "flightNumber": "ZD0000", "timestamp": "2026-12-01T10:02:00Z"},
        {"id": 4, "tail": "X", "label": "H1", "flightNumber": "GS0001", "timestamp": "2026-12-01T10:03:00Z"},
        {"id": 5, "tail": "G-EUUA", "label": "H1", "flightNumber": "BA0001", "timestamp": "2026-12-01T10:04:00Z"},
    ]
    nw = next(a for a in aggregate_aircraft(rows) if a["tail"] == "N815NW")
    assert nw["flights"] == ["NW0031"]
    summary = summarise_station_rows(rows)
    assert summary["uniqueFlights"] == 2               # NW31 and BA1 only
    assert summary["topAirlines"] == {NO_AIRLINE: 3, "NW": 1, "BA": 1}


async def test_23_message_flight_numbers_are_cleaned(api):
    api.get("/v1/airframes/tail/N815NW").respond(json={"id": 5, "tail": "N815NW"})
    api.get("/v1/messages").respond(json=[
        {"id": 1, "tail": "N815NW", "label": "H1", "text": "A", "flightNumber": "nw0031\x00",
         "timestamp": "2026-12-01T10:00:00Z"},
        {"id": 2, "tail": "N815NW", "label": "H1", "text": "B", "flightNumber": "\x1c\x1d",
         "timestamp": "2026-12-01T09:00:00Z"},
    ])
    out = await call("recent_messages", {"identifier": "N815NW"})
    assert out["messages"][0]["flightNumber"] == "NW0031"
    assert "flightNumber" not in out["messages"][1]


def test_26_grouping_merges_split_flight_ids():
    msgs = [
        {"id": 4, "tail": "N211UA", "flightNumber": "UA1158", "flightId": 5559575488, "timestamp": "t4"},
        {"id": 3, "tail": "N211UA", "flightNumber": "UAL1158", "flightId": 5559575104, "timestamp": "t3"},
        {"id": 2, "tail": "N33132", "flightNumber": "UA1074", "timestamp": "t2"},
        {"id": 1, "tail": "N33132", "flightNumber": "UA1074", "flightId": 77, "timestamp": "t1"},
        {"id": 0, "tail": "N99999", "flightNumber": "UA1158", "flightId": 1, "timestamp": "t0"},  # other aircraft
    ]
    groups = group_by_flight_fn(msgs)
    assert len(groups) == 3
    ua1158 = groups[0]
    assert ua1158["matches"] == 2 and ua1158["flightIds"] == [5559575488, 5559575104]
    assert groups[1]["matches"] == 2 and groups[1]["flightId"] == 77
    assert groups[2]["tail"] == "N99999"


async def test_21_position_and_speed_age(api):
    now = datetime.now(timezone.utc)
    iso = lambda dt: dt.isoformat().replace("+00:00", "Z")
    api.get("/v1/flights/1").respond(json={
        "id": 1, "flight": "RRR2224", "latitude": "50.05", "longitude": "-29.48", "groundSpeed": 374,
        "groundSpeedAt": int((now - timedelta(minutes=105)).timestamp() * 1000),
        "positions": [{"latitude": 49, "longitude": -25, "createdAt": iso(now - timedelta(minutes=40))},
                      {"latitude": 50.05, "longitude": -29.48, "createdAt": iso(now - timedelta(minutes=3))}],
    })
    api.get("/v1/messages").respond(json=[])
    f = (await call("get_flight", {"flight_id": 1}))["flight"]
    assert f["positionAgeMinutes"] == 3 and "positionStale" not in f and f["positionsRecorded"] == 2
    assert f["groundSpeedAgeMinutes"] == 105 and f["groundSpeedStale"] is True
    assert f["groundSpeedAt"].endswith("Z") and "positionNote" not in f


async def test_21_position_without_time_gets_a_note(api):
    api.get("/v1/flights/2").respond(json={"id": 2, "latitude": "51.4", "longitude": "-0.4"})
    api.get("/v1/messages").respond(json=[])
    f = (await call("get_flight", {"flight_id": 2}))["flight"]
    assert "no time" in f["positionNote"]
