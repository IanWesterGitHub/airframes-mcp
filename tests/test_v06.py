"""Tests for v0.6: time windows, search_messages (#12), station_summary (#1), 429 retry."""

from datetime import datetime, timedelta, timezone

import httpx
import pytest
import respx
from mcp.client.client import Client

from airframes_mcp.client import AirframesClient
from airframes_mcp.server import build_server
from airframes_mcp.tools.messages import WindowError, resolve_window

BASE = "https://api.test"
STATION = {"id": 237370317, "ident": "CRANAGE01"}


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


# ---- time windows ---------------------------------------------------------------

def test_resolve_window_forms():
    start, end = resolve_window(minutes=15)
    assert end is None and timedelta(minutes=14) < datetime.now(timezone.utc) - start < timedelta(minutes=16)
    start, end = resolve_window(since="06:00", until="12:00")
    assert (start.hour, end.hour) == (6, 12) and start.date() == datetime.now(timezone.utc).date()
    day = (datetime.now(timezone.utc) - timedelta(days=1)).date()
    start, end = resolve_window(since=f"{day}T08:30Z")
    assert start == datetime(day.year, day.month, day.day, 8, 30, tzinfo=timezone.utc)
    with pytest.raises(WindowError):
        resolve_window(since="12:00", until="06:00")
    with pytest.raises(WindowError):
        resolve_window(hours=200)
    with pytest.raises(WindowError):
        resolve_window(since="yesterday-ish")


async def test_station_messages_until_and_exclude_labels(api):
    api.get("/v1/stations/237370317").respond(json=STATION)
    route = api.get("/v1/messages").respond(json=[])
    out = await call("station_messages", {"station": "237370317", "since": "2026-12-01T06:00",
                                          "until": "2026-12-01T07:00"})
    q = route.calls.last.request.url.params
    assert q["since"] == "2026-12-01T06:00:00Z" and q["until"] == "2026-12-01T07:00:00Z"
    assert q["exclude_labels"] == "Q0,SQ,_d"
    assert out["window"] == {"from": "2026-12-01T06:00:00Z", "to": "2026-12-01T07:00:00Z"}


async def test_bad_window_is_friendly(api):
    api.get("/v1/stations/237370317").respond(json=STATION)
    out = await call("station_messages", {"station": "237370317", "since": "12:00", "until": "06:00"})
    assert out["found"] is False and "until" in out["error"]


async def test_station_aircraft_truncation_points_to_earlier_slice(api):
    api.get("/v1/stations/237370317").respond(json=STATION)
    page = [{"id": 100_000 - i, "tail": f"G-{i % 7}", "label": "H1", "text": str(i),
             "timestamp": f"2026-12-01T12:{i % 60:02d}:00Z"} for i in range(100)]
    api.get("/v1/messages").respond(json=page)   # every page full => budget runs out
    out = await call("station_aircraft", {"station": "237370317", "hours": 17})
    assert out["truncated"] is True and out["coveredFrom"] == "2026-12-01T12:00:00Z"
    assert "until=2026-12-01T12:00:00Z" in out["note"]


# ---- search_messages (#12) --------------------------------------------------------

def _m(i, text, fn, tail, station="S1", fid=None, label="H1", ts=None):
    return {"id": i, "text": text, "flightNumber": fn, "tail": tail, "label": label,
            "timestamp": ts or f"2026-12-01T12:{i:02d}:00Z", "station": {"ident": station},
            **({"flight": {"id": fid}} if fid else {})}


async def test_search_requires_text_or_labels(api):
    out = await call("search_messages", {})
    assert out["found"] is False and "text" in out["error"]


async def test_search_network_wide_with_text(api):
    route = api.get("/v1/messages").respond(json=[
        _m(3, "PAX 182 MEDICAL", "AF0084", "F-GSQA", fid=11),
        _m(2, "PAX 182 MEDICAL", "AF0084", "F-GSQA", station="S2", fid=11, ts="2026-12-01T12:03:20Z"),
        _m(1, "PAXINFO 211", "BA0117", "G-XWBA", fid=22),
    ])
    out = await call("search_messages", {"text": "pax", "hours": 6})
    q = route.calls.last.request.url.params
    assert q["text"] == "pax" and "station_ids" not in q and q["exclude_labels"] == "Q0,SQ,_d"
    assert out["found"] and out["count"] == 2
    assert out["messages"][0]["heardBy"] == ["S1", "S2"]
    assert out["query"] == {"text": "pax"}


async def test_search_airline_filter_and_grouping(api):
    api.get("/v1/airlines/iata/BA").respond(json=[{"icao": "BAW", "iata": "BA"}])
    api.get("/v1/messages").respond(json=[
        _m(5, "DIVERT", "BA0117", "G-XWBA", fid=22),
        _m(4, "DIVERT", "AF0084", "F-GSQA", fid=11),
        _m(3, "DIVERT AGAIN", "BAW117", "G-XWBA", fid=22),
        _m(2, "DIVERT", "BA0009", "G-VIIA", fid=33),
    ])
    out = await call("search_messages", {"text": "divert", "airline": "BA", "group_by_flight": True})
    assert out["query"]["airline"] == ["BA", "BAW"]
    flights = {f["flightId"]: f for f in out["flights"]}
    assert set(flights) == {22, 33} and flights[22]["matches"] == 2 and len(flights[22]["messages"]) == 2


async def test_search_by_station_and_labels_keeps_link_filter_off(api):
    api.get("/v1/stations/ident/CRANAGE01").respond(json=STATION)
    route = api.get("/v1/messages").respond(json=[])
    out = await call("search_messages", {"labels": "5Z", "station": "CRANAGE01"})
    q = route.calls.last.request.url.params
    assert q["station_ids"] == "237370317" and q["labels"] == "5Z" and "exclude_labels" not in q
    assert out["found"] is False and out["query"]["station"] == "CRANAGE01"


# ---- station_summary (#1) ---------------------------------------------------------

async def test_station_summary_stats(api):
    D = str((datetime.now(timezone.utc) - timedelta(days=1)).date())  # dates must be within the 7-day window
    api.get("/v1/stations/237370317").respond(json=STATION)
    rows = [
        {"id": 6, "tail": "ZZ336", "flightNumber": "RRR6620", "label": "H1", "frequency": 131.725,
         "sourceType": "acars", "level": -10, "timestamp": f"{D}T11:55:00Z",
         "latitude": 53.9, "longitude": -2.5, "airframe": {"id": 1, "tail": "ZZ336", "military": True}},
        {"id": 5, "tail": "ZZ336", "flightNumber": "RRR6620", "label": "SA", "frequency": 131.725,
         "sourceType": "acars", "level": -4, "timestamp": f"{D}T11:50:00Z",
         "airframe": {"id": 1, "tail": "ZZ336", "military": True}},
        {"id": 4, "tail": "G-VIIA", "flightNumber": "BA0173", "label": "H1", "frequency": 131.825,
         "sourceType": "acars", "level": -2, "timestamp": f"{D}T10:10:00Z",
         "latitude": 51.0, "longitude": -4.0, "airframe": {"id": 2, "tail": "G-VIIA"}},
        {"id": 3, "tail": "G-VIIA", "flightNumber": "BA0173", "label": "5Z", "frequency": 131.825,
         "sourceType": "acars", "level": -20, "timestamp": f"{D}T10:05:00Z",
         "airframe": {"id": 2, "tail": "G-VIIA"}},
        {"id": 2, "tail": "C-GUDH", "flightNumber": "WS0002", "label": "H1", "frequency": 136.975,
         "sourceType": "vdl", "level": -15, "timestamp": f"{D}T10:01:00Z",
         "latitude": 52.9, "longitude": -2.2, "airframe": {"id": 3, "tail": "C-GUDH"}},
        {"id": 1, "tail": "X", "label": "_d", "timestamp": f"{D}T10:00:00Z"},  # ignored
    ]
    route = api.get("/v1/messages").respond(json=rows)
    out = await call("station_summary", {"station": "237370317", "since": f"{D}T00:00"})
    assert route.calls.last.request.url.params["exclude_labels"] == "Q0,SQ,_d"
    assert out["messages"] == 5 and out["uniqueAircraft"] == 3 and out["uniqueFlights"] == 3
    assert out["militaryAircraft"] == ["ZZ336"]
    assert out["messagesPerHour"] == {f"{D}T10:00Z": 3, f"{D}T11:00Z": 2}
    assert out["byFrequencyMHz"] == {"131.725": 2, "131.825": 2, "136.975": 1}
    assert out["byLinkType"] == {"acars": 4, "vdl": 1}
    assert out["topAirlines"] == {"RRR": 2, "BA": 2, "WS": 1}
    assert out["signalLevel"] == {"min": -20.0, "median": -10.0, "max": -2.0}
    fp = out["furthestPositions"]
    assert fp["northmost"]["tail"] == "ZZ336" and fp["westmost"]["tail"] == "G-VIIA"
    assert out["busiestAircraft"][0]["tail"] in ("ZZ336", "G-VIIA")
    assert "truncated" not in out


async def test_station_summary_budget(api):
    api.get("/v1/stations/237370317").respond(json=STATION)
    page = [{"id": 10_000 - i, "label": "H1", "timestamp": "2026-12-01T16:00:00Z"} for i in range(100)]
    route = api.get("/v1/messages").respond(json=page)
    out = await call("station_summary", {"station": "237370317", "max_messages": 500})
    assert route.call_count == 5 and out["truncated"] is True


# ---- client 429 retry --------------------------------------------------------------

async def test_client_retries_once_on_429(api, monkeypatch):
    slept = []

    async def fake_sleep(s):
        slept.append(s)

    monkeypatch.setattr("airframes_mcp.client.asyncio.sleep", fake_sleep)
    api.get("/v1/airframes/tail/G-EUUA").mock(side_effect=[
        httpx.Response(429, headers={"Retry-After": "3"}), httpx.Response(200, json={"id": 1, "tail": "G-EUUA"}),
    ])
    out = await call("find_airframe", {"identifier": "G-EUUA"})
    assert out["found"] and slept == [3.0]
