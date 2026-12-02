"""decode_message and the decode option (#5). Uses the real bundled decoder (Node)."""

import pytest
import respx
from mcp.client.client import Client

from airframes_mcp import decoder
from airframes_mcp.client import AirframesClient
from airframes_mcp.server import build_server

BASE = "https://api.test"
POS = "POSN41455W093197,CINOR,110037,350,CID,110828,RFD,M57,277101,214/TS110037,021226F5C2"
needs_node = pytest.mark.skipif(not decoder.available()[0], reason="decoder (Node) not installed")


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


@needs_node
async def test_decode_many_batch_order():
    out = await decoder.decode_many([{"label": "H1", "text": POS}, {"label": "10", "text": "HELLO"}])
    assert out[0]["decoded"] and out[0]["description"] == "Position Report"
    assert out[1]["decoded"] is False


@needs_node
async def test_decode_message_from_text():
    out = await call("decode_message", {"label": "H1", "text": POS})
    assert out["decoded"] and out["decodeLevel"] == "full" and out["description"] == "Position Report"
    fields = {f["label"]: f["value"] for f in out["fields"]}
    assert fields["Altitude"] == "35000 feet" and "277 degrees" in fields["Wind"]


@needs_node
async def test_decode_message_by_id_hides_station_details(api):
    api.get("/v1/messages/42").respond(json={
        "id": 42, "label": "H1", "text": POS, "tail": "N967JT", "flightNumber": "B62120",
        "timestamp": "2026-12-02T11:00:38Z", "station": {"ident": "X", "ipAddress": "1.2.3.4"}})
    out = await call("decode_message", {"message_id": 42})
    assert out["decoded"] and out["message"]["tail"] == "N967JT" and out["message"]["flightNumber"] == "B62120"
    assert "station" not in out["message"] and "1.2.3.4" not in str(out)


@needs_node
async def test_decode_message_unknown_type():
    out = await call("decode_message", {"label": "10", "text": "KCLT PDC\r\nPDC LXJ503"})
    assert out["decoded"] is False and "raw text" in out["note"]


@needs_node
async def test_flight_messages_decode_option(api):
    api.get("/v1/messages").respond(json=[
        {"id": 1, "label": "H1", "text": POS, "timestamp": "2026-12-02T11:00:38Z", "flight": {"id": 7}},
        {"id": 2, "label": "10", "text": "FREE TEXT", "timestamp": "2026-12-02T11:00:00Z", "flight": {"id": 7}}])
    out = await call("flight_messages", {"flight_id": 7, "decode": True})
    by_id = {m["id"]: m for m in out["messages"]}
    assert by_id[1]["decoded"]["description"] == "Position Report"
    assert "decoded" not in by_id[2]


async def test_decoder_unavailable_is_explained(monkeypatch):
    monkeypatch.setattr(decoder.shutil, "which", lambda _: None)
    out = await call("decode_message", {"label": "H1", "text": POS})
    assert out["decoded"] is False and "Node" in out["error"]
