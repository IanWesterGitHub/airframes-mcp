"""Tests for v0.4: find_flight, military filter, station_aircraft, paging and merging fixes."""

import pytest
import respx
from mcp.client.client import Client

from airframes_mcp.client import AirframesClient
from airframes_mcp.server import build_server
from airframes_mcp.tools.messages import dedupe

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


LIVE = [
    {"cacheId": "a", "transport": "aircraft", "flightIata": "BA2", "flightIcao": "BAW2", "tail": "G-XXXX"},
    {"cacheId": "b", "transport": "aircraft", "flightIata": "WS2", "flightIcao": "WJA2", "tail": "C-GUDH",
     "hex": "c079ce", "departure": "CYYC", "arrival": "EGLL", "status": "active", "dbId": "5559554057",
     "position": {"lat": 52.89, "lon": -2.23, "alt": 32175, "speed": 458, "track": 160}},
    {"cacheId": "c", "transport": "aircraft", "flightIata": "WS20", "flightIcao": "WJA20", "tail": "C-OTHR"},
]


def _airline_routes(api):
    api.get("/v1/airlines/iata/WS").respond(json=[{"icao": "WJA", "iata": "WS", "name": "WestJet"}])
    api.get("/v1/airlines/icao/WJA").respond(json={"icao": "WJA", "iata": "WS", "name": "WestJet"})


@pytest.mark.parametrize("query", ["WS2", "WJA2", "WS0002", "ws 2"])
async def test_find_flight_any_form_from_live_cache(api, query):
    _airline_routes(api)
    api.get("/v1/flights/live").respond(json=LIVE)
    api.get("/v1/flights/5559554057").respond(json={"id": 5559554057, "flight": "WS2", "phase": "airborne",
                                                    "destinationAirport": "EGLL"})
    msgs = api.get("/v1/messages").respond(json=[{"id": 1, "label": "H1", "text": "POS", "tail": "C-GUDH",
                                                 "timestamp": "2026-12-01T12:11:41Z",
                                                 "station": {"ident": "EGBB"}}])
    out = await call("find_flight", {"flight_number": query})
    assert out["found"] and out["source"] == "live"
    f = out["flight"]
    assert f["tail"] == "C-GUDH" and f["flightId"] == 5559554057 and f["phase"] == "airborne"
    assert f["position"]["alt"] == 32175
    assert "otherMatches" not in out  # WS20 must not match WS2
    assert msgs.calls.last.request.url.params["flight_id"] == "5559554057"
    assert out["latestMessages"][0]["text"] == "POS"


async def test_find_flight_falls_back_when_live_needs_key(api):
    _airline_routes(api)
    api.get("/v1/flights/live").respond(401)
    api.get("/v1/flights/active").respond(401)
    api.get("/v1/flights").respond(json=[{"id": 77, "flight": "WS2", "flightIcao": "WJA2",
                                          "airframe": {"tail": "C-GUDH"}}])
    api.get("/v1/flights/77").respond(json={"id": 77, "flight": "WS2"})
    api.get("/v1/messages").respond(json=[])
    out = await call("find_flight", {"flight_number": "WS2"})
    assert out["found"] and out["source"] == "recent" and out["flight"]["flightId"] == 77


async def test_find_flight_not_found_reports_sources(api):
    _airline_routes(api)
    api.get("/v1/flights/live").respond(json=LIVE)
    api.get("/v1/flights/active").respond(401)
    api.get("/v1/flights").respond(json=[])
    api.get("/v1/messages").respond(json=[])
    out = await call("find_flight", {"flight_number": "WS999"})
    assert out["found"] is False and out["airlineCodes"] == ["WJA", "WS"]
    assert [t["source"] for t in out["sourcesTried"]] == ["live", "active", "recent",
                                                          "messages:WJA999", "messages:WS0999",
                                                          "messages:WS999"]


async def test_find_flight_keyless_message_text_fallback(api):
    _airline_routes(api)
    api.get("/v1/flights/live").respond(401)
    api.get("/v1/flights/active").respond(401)
    api.get("/v1/flights").respond(json=[])
    near_miss = {"id": 3, "label": "H1", "text": "POS02 WJA20/...", "flightNumber": "WS0020",
                 "flight": {"id": 888, "flight": "WS20"}, "timestamp": "2026-12-01T12:12:00Z"}
    hit = {"id": 2, "label": "16", "text": "POS02      WJA2/01011212CYYCEGLL", "flightNumber": "WS0002",
           "tail": "C-GUDH", "airframe": {"tail": "C-GUDH", "icao": "C079CE"},
           "flight": {"id": 5559554057, "flight": "WS2"}, "timestamp": "2026-12-01T12:12:40Z"}
    search = api.get("/v1/messages", params={"text": "WJA2"}).respond(json=[near_miss, hit])
    api.get("/v1/messages", params={"flight_id": "5559554057"}).respond(json=[hit])
    api.get("/v1/flights/5559554057").respond(json={"id": 5559554057, "flight": "WS2", "phase": "airborne"})
    api.get("/v1/messages").respond(json=[])
    out = await call("find_flight", {"flight_number": "WS2", "messages": 2})
    assert search.called
    assert out["found"] and out["source"] == "messages"
    assert out["flight"]["flightId"] == 5559554057 and out["flight"]["tail"] == "C-GUDH"
    assert out["flight"]["phase"] == "airborne" and "otherMatches" not in out


async def test_find_flight_rejects_garbage(api):
    out = await call("find_flight", {"flight_number": "hello world"})
    assert out["found"] is False and "doesn't look like" in out["error"]


def _msg(i, tail, **kw):
    return {"id": i, "tail": tail, "label": "H1", "text": f"T{i}", "flightNumber": kw.pop("fn", "XX1"),
            "timestamp": f"2026-12-01T12:{i % 60:02d}:00Z", "station": STATION, **kw}


async def test_station_messages_military_filter_passed_to_api(api):
    api.get("/v1/stations/237370317").respond(json=STATION)
    route = api.get("/v1/messages").respond(json=[_msg(1, "ZZ336")])
    out = await call("station_messages", {"station": "237370317", "military": "military"})
    assert route.calls.last.request.url.params["aircraft"] == "military"
    assert out["military"] == "military" and out["count"] == 1


async def test_station_messages_all_sends_no_aircraft_param(api):
    api.get("/v1/stations/237370317").respond(json=STATION)
    route = api.get("/v1/messages").respond(json=[])
    await call("station_messages", {"station": "237370317"})
    assert "aircraft" not in route.calls.last.request.url.params


async def test_station_aircraft_groups_and_sorts(api):
    api.get("/v1/stations/237370317").respond(json=STATION)
    rows = [
        _msg(5, "ZZ336", fn="RRR6620", airframe={"id": 1, "tail": "ZZ336", "icao": "43C6F8",
                                                 "icaoType": "A332", "military": True, "owner": "RAF"}),
        _msg(4, "ZZ336", fn="RRR6620", airframe={"id": 1, "tail": "ZZ336", "military": True}),
        _msg(3, "ZZ336", fn="RRR6621", airframe={"id": 1, "tail": "ZZ336", "military": True}),
        _msg(2, "G-VIIA", fn="BA173A", airframe={"id": 2, "tail": "G-VIIA", "military": False}),
        {**_msg(1, "G-VIIA"), "label": "_d", "airframe": {"id": 2}},  # link noise: ignored
    ]
    route = api.get("/v1/messages").respond(json=rows)
    out = await call("station_aircraft", {"station": "237370317", "hours": 6})
    assert route.calls.last.request.url.params["station_ids"] == "237370317"
    first, second = out["aircraft"]
    assert first["tail"] == "ZZ336" and first["messages"] == 3 and first["military"] is True
    assert first["flights"] == ["RRR6620", "RRR6621"] and first["type"] == "A332"
    assert first["firstHeard"] == "2026-12-01T12:03:00Z" and first["lastHeard"] == "2026-12-01T12:05:00Z"
    assert second["tail"] == "G-VIIA" and second["messages"] == 1
    assert out["aircraftCount"] == 2 and "truncated" not in out


async def test_paging_fills_limit_after_merging(api):
    """#17: 5 copies of each message per page must still yield `limit` merged messages."""
    def page(start):
        out = []
        for n in range(20):  # 20 distinct messages x 5 stations = 100 rows
            for s in range(5):
                out.append({"id": start - (n * 5 + s), "label": "H1", "text": f"M{start}-{n}",
                            "tail": "G-VIIG", "timestamp": "2026-12-01T12:00:00Z",
                            "station": {"ident": f"S{s}"}})
        return out
    api.get("/v1/airframes/tail/G-VIIG").respond(json={"id": 9, "tail": "G-VIIG"})
    route = api.get("/v1/messages").mock(side_effect=[
        respx.MockResponse(json=page(10_000)), respx.MockResponse(json=page(9_000)),
    ])
    out = await call("recent_messages", {"identifier": "G-VIIG", "limit": 30})
    assert out["count"] == 30 and route.call_count == 2
    assert out["messages"][0]["heardBy"] == ["S0", "S1", "S2", "S3", "S4"]
    assert route.calls[1].request.url.params["before_id"] == str(10_000 - 99)


def test_merge_textless_acks_and_block_prefixes():
    """#14: text-less acks merge across stations; #DFB-style prefixes are ignored."""
    rows = [
        {"label": "Q0", "tail": "FR63ZD", "frequency": 131.725, "timestamp": f"2026-12-01T13:42:16.{i:03d}Z",
         "station": {"ident": f"S{i}"}} for i in range(9)
    ] + [
        {"label": "H1", "text": "004071000101011489127", "timestamp": "2026-12-01T13:00:00Z",
         "station": {"ident": "A"}},
        {"label": "H1", "text": "#DFB004071000101011489127", "timestamp": "2026-12-01T13:00:01Z",
         "station": {"ident": "C0-EGBK-ACARS"}},
    ]
    merged = dedupe(rows)
    assert len(merged) == 2
    assert len(merged[0]["heardBy"]) == 9
    assert merged[1]["heardBy"] == ["A", "C0-EGBK-ACARS"]


async def test_link_messages_hidden_by_default(api):
    api.get("/v1/stations/237370317").respond(json=STATION)
    api.get("/v1/messages").respond(json=[_msg(2, "X", label="_d", text=None), _msg(1, "X")])
    hidden = await call("station_messages", {"station": "237370317"})
    shown = await call("station_messages", {"station": "237370317", "include_link_messages": True})
    assert hidden["count"] == 1 and shown["count"] == 2
