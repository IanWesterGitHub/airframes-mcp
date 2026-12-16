"""Live checks against the real Airframes API (run daily by .github/workflows/live.yml).

These guard against API changes breaking airframes-mcp. They are skipped unless
AIRFRAMES_LIVE=1, and use AIRFRAMES_API_KEY if it's set (keyless otherwise).

Run locally:  AIRFRAMES_LIVE=1 pytest -m live tests/live -v

They check shapes and behaviour, not exact values, since live data changes all the time.
Requests that time out are retried, and the run reports whether failures were down to
timeouts (Airframes is slow) or something else (see patient.py).
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import pytest
from mcp.client.client import Client

from airframes_mcp.positions import decode_position
from airframes_mcp.server import build_server
from airframes_mcp.shaping import real_flight_number

from .patient import PatientClient

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(os.environ.get("AIRFRAMES_LIVE") != "1", reason="set AIRFRAMES_LIVE=1"),
]

KNOWN_TAIL = "C-FIUW"        # Air Canada B77W, long-lived in the Airframes database
KNOWN_STATION = "CRANAGE01"  # the maintainer's station


def iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds").replace("+00:00", "Z")


@pytest.fixture
async def api():
    client = PatientClient()
    yield client
    await client.aclose()


async def call(tool: str, args: dict) -> dict:
    server = build_server(PatientClient())
    async with Client(server) as client:
        result = await client.call_tool(tool, args)
    assert not result.is_error, result
    return result.structured_content


# ---- raw API contract ------------------------------------------------------------

async def test_airframe_lookup_shape(api):
    af = await api.get(f"/v1/airframes/tail/{KNOWN_TAIL}")
    assert isinstance(af, dict), af
    for field in ("id", "tail", "icao", "icaoType"):
        assert field in af, f"airframe missing '{field}'"
    assert af["tail"] == KNOWN_TAIL


async def test_airline_lookup_shape(api):
    rows = await api.get("/v1/airlines/iata/BA")
    assert isinstance(rows, list) and rows
    assert any(r.get("icao") == "BAW" for r in rows), "BA should map to BAW"


async def test_station_lookup_and_list_shape(api):
    st = await api.get(f"/v1/stations/ident/{KNOWN_STATION}")
    assert isinstance(st, dict) and st.get("ident") == KNOWN_STATION
    for field in ("id", "lastReportAt", "messagesCount"):
        assert field in st, f"station missing '{field}'"
    rows = await api.get("/v1/stations")
    assert isinstance(rows, list) and len(rows) > 100
    assert all("ident" in r for r in rows[:50])
    assert any("latitude" in r for r in rows[:50]), "stations list lost latitude/longitude"


@pytest.fixture
async def recent(api):
    """Messages from the last hour, link-level labels excluded."""
    until = datetime.now(timezone.utc) - timedelta(minutes=2)
    rows = await api.get("/v1/messages", {"since": iso(until - timedelta(hours=1)), "until": iso(until),
                                          "limit": 100, "exclude_labels": "_d,Q0,SQ"})
    assert isinstance(rows, list) and rows, "no messages in the last hour, or the shape changed"
    return until, rows


async def test_messages_shape_and_filters(recent):
    until, rows = recent
    for field in ("id", "timestamp", "label"):
        assert all(field in m for m in rows), f"message missing '{field}'"
    assert all(isinstance(m["id"], int) for m in rows), "message ids are no longer integers"
    assert not any(m["label"] in ("_d", "Q0", "SQ") for m in rows), "exclude_labels was ignored"
    # Timestamps come from feeders, some with fast clocks, while `until` most likely applies
    # to when Airframes received the message. So allow a few stragglers, but fail if
    # `until` is really being ignored (then most of a busy minute's traffic is newer).
    stamps = [datetime.fromisoformat(m["timestamp"].replace("Z", "+00:00")) for m in rows]
    newer = [t for t in stamps if t > until + timedelta(seconds=5)]
    assert len(newer) <= max(3, len(rows) // 10), (
        f"until looks ignored: {len(newer)}/{len(rows)} messages are newer than until={iso(until)} "
        f"(newest +{(max(stamps) - until).total_seconds():.0f}s)")


async def test_paging_with_before_id(api, recent):
    _, rows = recent
    oldest = min(m["id"] for m in rows)
    page = await api.get("/v1/messages", {"before_id": oldest, "limit": 20})
    assert isinstance(page, list) and page
    assert all(m["id"] < oldest for m in page), "before_id was ignored"


async def test_text_search_and_position_decoders_still_match(api):
    since = iso(datetime.now(timezone.utc) - timedelta(hours=3))
    rows = await api.get("/v1/messages", {"text": "POS", "since": since, "limit": 100})
    assert isinstance(rows, list) and rows, "network-wide text search returned nothing"
    assert all("POS" in (m.get("text") or "").upper() for m in rows), "text filter was ignored"
    decoded = [p for m in rows if (p := decode_position(m.get("text"), m.get("label")))]
    assert decoded, "no position reports decoded: message formats may have changed"


# ---- end to end through the MCP tools ---------------------------------------------

async def test_tools_find_flight_end_to_end(recent):
    _, rows = recent
    candidates = [m for m in rows if real_flight_number(m.get("flightNumber"))
                  and isinstance(m.get("flight"), dict) and m["flight"].get("id")]
    if not os.environ.get("AIRFRAMES_API_KEY"):
        # Keyless, find_flight finds flights by spotting the callsign in message text
        # (see #32), so test with a flight whose messages do carry it.
        def callsign_in_text(m):
            cs = m["flight"].get("flightIcao") or m["flight"].get("flight")
            return bool(cs) and str(cs).upper() in str(m.get("text") or "").upper()
        candidates = [m for m in candidates if callsign_in_text(m)]
    if not candidates:
        pytest.skip("no suitable linked airline flights in the sample")
    target = real_flight_number(candidates[0]["flightNumber"])
    out = await call("find_flight", {"flight_number": target, "messages": 1})
    assert out["found"], f"find_flight couldn't find {target}: {out.get('sourcesTried')}"
    assert out["flight"].get("flightId")


async def test_tools_station_status_and_summary():
    st = await call("station_status", {"station": KNOWN_STATION})
    assert st["found"] and st["station"]["ident"] == KNOWN_STATION
    assert "position" in st["station"], "station position missing"
    summary = await call("station_summary", {"station": KNOWN_STATION, "minutes": 30,
                                             "max_messages": 500})
    assert summary["found"] and "messagesPerHour" in summary


async def test_tools_live_traffic_with_key():
    """flights_in_area / airport_flights: real data with a key, a clear message without."""
    server = build_server(PatientClient())
    async with Client(server) as client:
        area = (await client.call_tool("flights_in_area", {"lat": 51.47, "lon": -0.45, "radius": 60})).structured_content
        apt = (await client.call_tool("airport_flights", {"airport": "EGLL", "limit": 5})).structured_content
    if not os.environ.get("AIRFRAMES_API_KEY"):
        assert area["found"] is False and "API key" in area["error"]
        assert apt["found"] is False and "API key" in apt["error"]
        return
    # Heathrow area always has traffic.
    assert area["found"] and area["count"] > 0, area
    f = area["flights"][0]
    assert f.get("distance") is not None and f["distance"] <= 60 and f.get("position", {}).get("lat") is not None
    assert apt["found"], apt
    assert {"arrivals", "departures"} <= set(apt)


DECODE_ATTEMPTS = 5  # real POSN reports to try before calling the decoder broken


async def test_tools_decode_real_position_report():
    """The bundled decoder still understands a real ARINC position report from the API.

    Live traffic includes the odd malformed or unusual report the decoder can't read,
    so try a few: one decoding is enough to show the decoder still works, while a real
    format change would make them all fail.
    """
    from airframes_mcp import decoder
    if not decoder.available()[0]:
        pytest.skip("decoder not installed")
    server = build_server(PatientClient())
    tried = []
    async with Client(server) as client:
        found = (await client.call_tool("search_messages", {"text": "POSN", "labels": "H1", "hours": 2,
                                                             "limit": 10})).structured_content
        msgs = [m for m in found.get("messages", []) if str(m.get("text", "")).startswith("POSN")]
        if not msgs:
            pytest.skip("no POSN reports in the last 2 hours")
        for m in msgs[:DECODE_ATTEMPTS]:
            out = (await client.call_tool("decode_message", {"message_id": m["id"]})).structured_content
            if out.get("decoded") and out.get("description") == "Position Report":
                return
            tried.append({"id": m["id"], "decoded": out.get("decoded"),
                          "description": out.get("description"), "decodeLevel": out.get("decodeLevel")})
    pytest.fail(f"none of {len(tried)} real POSN reports decoded as a Position Report: {tried}")
