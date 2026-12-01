"""Tests for find_alerts (#11) and the #DFB-with-newline merge (#14)."""

import pytest
import respx
from mcp.client.client import Client

from airframes_mcp.client import AirframesClient
from airframes_mcp.server import build_server
from airframes_mcp.tools.alerts import CATEGORIES, _pattern
from airframes_mcp.tools.messages import dedupe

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


def test_whole_word_matching():
    assert _pattern("PAN PAN").search("PAN PAN PAN ENG FAIL")
    assert not _pattern("PAN PAN").search("COMPANY PANEL")
    assert _pattern("FIRE").search("ENG 2 FIRE WARN")
    assert not _pattern("FIRE").search("FIRED UP")
    assert _pattern("DIVERT").search("REQ DIVERT EGPH")
    assert not _pattern("DIVERT").search("DIVERTING")      # its own keyword


def _msg(i, text, tail="G-AAAA", fn="BA0001", fid=1, station="S1", ts=None):
    return {"id": i, "label": "H1", "text": text, "tail": tail, "flightNumber": fn,
            "flight": {"id": fid}, "timestamp": ts or f"2026-12-01T12:{i % 60:02d}:00Z",
            "station": {"ident": station}}


async def test_find_alerts_network_wide(api):
    def responder(request):
        text = request.url.params.get("text")
        rows = {
            "MEDICAL": [_msg(10, "MEDICAL EMERGENCY ROW 23 PAX UNWELL", fid=7, fn="BA0117", tail="G-XWBA"),
                        _msg(9, "MEDICALKIT CHECK", fid=8)],                   # not a whole word
            "EMERGENCY": [_msg(10, "MEDICAL EMERGENCY ROW 23 PAX UNWELL", fid=7, fn="BA0117", tail="G-XWBA")],
            "DIVERT": [_msg(5, "REQ DIVERT EIDW", fid=9, fn="EI0123", tail="EI-ABC")],
        }.get(text, [])
        return respx.MockResponse(json=rows)

    route = api.get("/v1/messages").mock(side_effect=responder)
    out = await call("find_alerts", {"hours": 6})
    searched = {c.request.url.params["text"] for c in route.calls}
    assert searched == {w for ws in CATEGORIES.values() for w in ws}
    assert all("station_ids" not in c.request.url.params for c in route.calls)
    assert out["scope"] == {"network": "all of Airframes"}
    assert out["alertMessages"] == 2
    assert out["byCategory"] == {"medical": 1, "emergency": 1, "diversion": 1}
    first = out["flights"][0]
    assert first["tail"] == "G-XWBA" and set(first["categories"]) == {"emergency", "medical"}
    assert set(first["messages"][0]["matched"]) == {"MEDICAL", "EMERGENCY"}


async def test_find_alerts_custom_keywords_for_station(api):
    api.get("/v1/stations/ident/CRANAGE01").respond(json={"id": 237370317, "ident": "CRANAGE01"})
    route = api.get("/v1/messages").respond(json=[_msg(1, "LOW OXYGEN BOTTLE PRESS")])
    out = await call("find_alerts", {"station": "CRANAGE01", "keywords": "oxygen, pax disturbance",
                                     "group_by_flight": False})
    params = [c.request.url.params for c in route.calls]
    assert {p["text"] for p in params} == {"OXYGEN", "PAX DISTURBANCE"}
    assert all(p["station_ids"] == "237370317" for p in params)
    assert out["messages"][0]["matched"] == ["OXYGEN"] and out["byCategory"] == {"custom": 1}


async def test_find_alerts_category_subset(api):
    route = api.get("/v1/messages").respond(json=[])
    out = await call("find_alerts", {"categories": ["medical"]})
    assert {c.request.url.params["text"] for c in route.calls} == set(CATEGORIES["medical"])
    assert out["found"] is False and out["alertMessages"] == 0


def test_14_block_prefix_followed_by_newline_merges():
    rows = [
        {"label": "H1", "text": "\r\nN4,1.485,1.485", "timestamp": "2026-12-01T11:59:39.514Z",
         "station": {"ident": "A"}},
        {"label": "H1", "text": "#DFB\r\nN4,1.485,1.485", "timestamp": "2026-12-01T11:59:39.512Z",
         "station": {"ident": "C0-EGBK-ACARS"}},
    ]
    merged = dedupe(rows)
    assert len(merged) == 1 and merged[0]["heardBy"] == ["A", "C0-EGBK-ACARS"]
