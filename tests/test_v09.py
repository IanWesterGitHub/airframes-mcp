"""Tests for v0.9: nearby_stations (#2), PIA/LADD + military on summaries (#19), excludes (#25)."""

from datetime import datetime, timedelta, timezone

import pytest
import respx
from mcp.client.client import Client

from airframes_mcp.client import AirframesClient
from airframes_mcp.server import build_server
from airframes_mcp.tools import stations as stations_mod

BASE = "https://api.test"
RECENT = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat().replace("+00:00", "Z")
OLD = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat().replace("+00:00", "Z")


@pytest.fixture
def api():
    stations_mod._STATIONS_CACHE.update(at=0.0, rows=None)
    with respx.mock(base_url=BASE, assert_all_called=False) as mock:
        yield mock


async def call(tool, args):
    server = build_server(AirframesClient(api_key="af_test", base_url=BASE))
    async with Client(server) as client:
        result = await client.call_tool(tool, args)
    assert not result.is_error, result
    return result.structured_content


CRANAGE = {"id": 1, "ident": "CRANAGE01", "latitude": 53.2, "longitude": -2.38,
           "userLatitude": 53.2, "userLongitude": -2.38, "lastReportAt": RECENT}
LIST = [
    CRANAGE,
    {"id": 2, "ident": "RP-EGCC-VDL", "latitude": 53.35, "longitude": -2.27, "userLatitude": 53.35,
     "userLongitude": -2.27, "lastReportAt": RECENT, "type": "airframes", "messagesCount": 5,
     "ipAddress": "1.2.3.4"},
    {"id": 3, "ident": "GEO-STATION", "latitude": 53.41, "longitude": -2.15, "geoipLatitude": 53.41,
     "geoipLongitude": -2.15, "lastReportAt": RECENT},
    {"id": 4, "ident": "STALE", "latitude": 53.21, "longitude": -2.39, "lastReportAt": OLD},
    {"id": 5, "ident": "FAR-AWAY", "latitude": 51.47, "longitude": -0.45, "lastReportAt": RECENT},
    {"id": 6, "ident": "PRIVATE", "useFuzzedLocation": True, "fuzzedLatitude": 53.25,
     "fuzzedLongitude": -2.4, "lastReportAt": RECENT},
]


async def test_nearby_stations_from_station(api):
    api.get("/v1/stations/ident/CRANAGE01").respond(json=CRANAGE)
    api.get("/v1/stations").respond(json=LIST)
    out = await call("nearby_stations", {"station": "CRANAGE01", "radius": 25})
    idents = [s["ident"] for s in out["stations"]]
    assert idents == ["PRIVATE", "RP-EGCC-VDL", "GEO-STATION"]      # nearest first; no self/stale/far
    kinds = {s["ident"]: s["positionKind"] for s in out["stations"]}
    assert kinds == {"PRIVATE": "fuzzed", "RP-EGCC-VDL": "owner-set", "GEO-STATION": "geoip"}
    assert 10 < out["stations"][1]["distance"] < 12
    text = str(out)
    assert "1.2.3.4" not in text and "53.35" not in text            # no IPs or others' coordinates


async def test_nearby_stations_point_km_and_inactive(api):
    api.get("/v1/stations").respond(json=LIST)
    out = await call("nearby_stations", {"lat": 53.2, "lon": -2.38, "radius": 5, "units": "km",
                                         "active_only": False})
    assert [s["ident"] for s in out["stations"]] == ["CRANAGE01", "STALE"]


async def test_nearby_stations_needs_centre(api):
    out = await call("nearby_stations", {})
    assert out["found"] is False and "lat and lon" in out["error"]


def _row(i, tail, **af):
    return {"id": i, "tail": tail, "label": "H1", "text": str(i), "timestamp": f"2026-12-01T12:{i:02d}:00Z",
            "airframe": {"id": i, "tail": tail, **af}}


async def test_station_aircraft_privacy_filter(api):
    api.get("/v1/stations/1").respond(json=CRANAGE)
    api.get("/v1/messages").respond(json=[_row(1, "N1JX", faaLadd=True), _row(2, "N2PI", faaPia=True),
                                          _row(3, "G-EUUA")])
    out = await call("station_aircraft", {"station": "1", "privacy": "pia_or_ladd"})
    rows = {a["tail"]: a for a in out["aircraft"]}
    assert set(rows) == {"N1JX", "N2PI"} and rows["N1JX"]["ladd"] is True and rows["N2PI"]["pia"] is True


async def test_station_summary_military_and_privacy_list(api):
    api.get("/v1/stations/1").respond(json=CRANAGE)
    route = api.get("/v1/messages").respond(json=[_row(1, "ZZ336", military=True), _row(2, "N1JX", faaLadd=True)])
    out = await call("station_summary", {"station": "1", "military": "military"})
    assert route.calls.last.request.url.params["aircraft"] == "military"
    assert out["military"] == "military" and out["privacyAircraft"] == ["N1JX"]


async def test_search_exclude_labels_and_text(api):
    route = api.get("/v1/messages").respond(json=[
        {"id": 2, "label": "H1", "text": "PAX MEDICAL EMERGENCY", "timestamp": "2026-12-01T12:02:00Z"},
        {"id": 1, "label": "H1", "text": "UN2915 MEDICAL USE", "timestamp": "2026-12-01T12:01:00Z"},
    ])
    out = await call("search_messages", {"text": "medical", "exclude_labels": "C1, 4T",
                                         "exclude_text": "medical use"})
    q = route.calls.last.request.url.params
    assert q["exclude_labels"] == "4T,C1,Q0,SQ,_d"
    assert out["count"] == 1 and out["messages"][0]["text"] == "PAX MEDICAL EMERGENCY"
    assert out["query"]["excludeText"] == "medical use"


async def test_find_alerts_exclude_text(api):
    api.get("/v1/messages").respond(json=[
        {"id": 1, "label": "C1", "text": "UN2915 MEDICAL USE", "timestamp": "2026-12-01T12:01:00Z"},
    ])
    out = await call("find_alerts", {"categories": ["medical"], "exclude_text": "MEDICAL USE"})
    assert out["alertMessages"] == 0
