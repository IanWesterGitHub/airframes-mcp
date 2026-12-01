"""Position decoding (#16): every sample is a real message seen on 1 Dec 2026."""

import pytest
import respx
from mcp.client.client import Client

from airframes_mcp.client import AirframesClient
from airframes_mcp.positions import decode_position, report_time
from airframes_mcp.server import build_server

BASE = "https://api.test"

CASES = [
    # (label, text, expected subset)
    ("H1", "POSN53015W002191,NUGRA,121132,340,TOBID,121949,SOPIT,M52,26257,266/TS121132,01122678F2",
     {"format": "arinc-pos", "lat": 53.025, "lon": -2.3183, "time": "12:11:32", "altitudeFt": 34000,
      "waypoint": "NUGRA", "nextWaypoint": "TOBID", "nextEta": "12:19:49", "thenWaypoint": "SOPIT",
      "temperatureC": -52, "wind": {"directionDeg": 262, "speedKt": 57}}),
    ("H1", "POSN54122W005191,KUGUR,120923,410,KELLY,121403,CASEL,M64,246083,1200B0F",
     {"lat": 54.2033, "lon": -5.3183, "altitudeFt": 41000, "wind": {"directionDeg": 246, "speedKt": 83}}),
    ("H1", "POSN52191W005389,BAK-03,185824,340,NEBIN,194700,N54300W020000,M52,23978,13642374",
     {"format": "arinc-pos", "lat": 52.3183, "lon": -5.6483, "time": "18:58:24", "altitudeFt": 34000,
      "waypoint": "BAK-03", "nextWaypoint": "NEBIN", "nextEta": "19:47:00",
      "thenWaypoint": "N54300W020000", "temperatureC": -52, "wind": {"directionDeg": 239, "speedKt": 78}}),
    ("16", "POSA1N51550E   116,COWLY  ,190130,328,KONAN  ,191529,,-48, 43, 644,826",
     {"format": "pos-a1", "lat": 51.9167, "lon": 0.1933, "time": "19:01:30", "altitudeFt": 32800,
      "waypoint": "COWLY", "nextWaypoint": "KONAN", "nextEta": "19:15:29", "temperatureC": -48}),
    ("H1", "(POS-KLM743  -5132N00031W/114544 F280\r\nRMK/FUEL 107.7 M0.83)",
     {"format": "pos-report", "lat": 51.5333, "lon": -0.5167, "time": "11:45:44", "altitudeFt": 28000,
      "fuel": 107.7, "mach": 0.83}),
    ("H1", "(POS-KLM760  -5145N00013E/112451 F390\r\nRMK/FUEL   6.6 M0.84)",
     {"lat": 51.75, "lon": 0.2167}),
    ("16", "POS02      WJA2/01011212CYYCEGLL\r\nN52534W002142,32198,121240,+165,-100,44,458,1249",
     {"format": "label16", "lat": 52.89, "lon": -2.2367, "altitudeFt": 32198, "time": "12:12:40"}),
    ("15", "FST01EGLLKJFKN521379W0033926318 516  52 M45C 5225128929345011600019091203",
     {"format": "fst", "lat": 52.1379, "lon": -3.3926, "altitudeFt": 31800, "from": "EGLL", "to": "KJFK"}),
    ("15", "FST01KATLEGLLN514351E0000142047  75 451  P8C 2922234535521211600011371132",
     {"lat": 51.4351, "lon": 0.0142, "altitudeFt": 4700}),
    ("B0", "/EGTT.AFN/FMHDAL51,.N855NW,ABBB2C,115521/FPON52015W000335,1/FCOADS,01/FCOATC,017B8D",
     {"format": "afn-logon", "lat": 52.025, "lon": -0.5583, "time": "11:55:21"}),
    ("83", "001PR01114313N5131.0W00108.0399378    ",
     {"format": "pr", "lat": 51.5167, "lon": -1.1333, "time": "11:43:13"}),
    ("1L", "000000660N52186W003285,120944360RESNO  ,,--- 62-,83919201",
     {"format": "label1L", "lat": 52.31, "lon": -3.475, "time": "12:09:44", "waypoint": "RESNO"}),
]


POS_WS2 = next(t for _, t, _ in CASES if t.startswith("POSN53015"))
L16_WS2 = next(t for _, t, _ in CASES if t.startswith("POS02"))


@pytest.mark.parametrize("label,text,expected", CASES)
def test_decodes_real_messages(label, text, expected):
    got = decode_position(text, label)
    assert got is not None
    for k, v in expected.items():
        assert got[k] == v, (k, got)


@pytest.mark.parametrize("label,text", [
    ("H1", "RTE 1 01DEC26 1145 BAG-VIIA BAW173A EGLL/KJFK"),
    ("H1", "PRG/DTLKPR,24O,455,132852,048/FNRRR2226/TS125246,011226E3E9"),
    ("15", "FST01EGLLKJFK"),                         # truncated
    ("H1", "POSN99999W002191,X,121132,340,Y,1219,Z"),  # latitude out of range
    ("16", "N52534W002142,32198,121240"),            # label-16 layout but wrong label
    (None, None),
])
def test_rejects_non_positions(label, text):
    assert decode_position(text, label if label != "16" else "H1") is None


def test_report_time_handles_midnight():
    assert report_time({"time": "23:59:50"}, "2026-12-02T00:00:10Z") == "2026-12-01T23:59:50Z"
    assert report_time({"time": "00:00:05"}, "2026-12-01T23:59:58Z") == "2026-12-02T00:00:05Z"
    assert report_time({"time": "12:11:32"}, "2026-12-01T12:11:41.044Z") == "2026-12-01T12:11:32Z"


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


async def test_messages_carry_decoded_position(api):
    api.get("/v1/airframes/tail/C-GUDH").respond(json={"id": 23292, "tail": "C-GUDH"})
    api.get("/v1/messages").respond(json=[{"id": 1, "label": "H1", "tail": "C-GUDH",
        "text": POS_WS2, "timestamp": "2026-12-01T12:11:41.044Z", "station": {"ident": "S"}}])
    m = (await call("recent_messages", {"identifier": "C-GUDH"}))["messages"][0]
    assert m["position"]["waypoint"] == "NUGRA" and m["position"]["reportedAt"] == "2026-12-01T12:11:32Z"


async def test_flight_track(api):
    rows = [  # newest first, as the API returns them; includes a duplicate copy and a non-position
        {"id": 5, "label": "16", "text": L16_WS2, "timestamp": "2026-12-01T12:12:41Z", "station": {"ident": "A"}},
        {"id": 4, "label": "16", "text": L16_WS2, "timestamp": "2026-12-01T12:12:41Z", "station": {"ident": "B"}},
        {"id": 3, "label": "H1", "text": POS_WS2, "timestamp": "2026-12-01T12:11:41Z"},
        {"id": 2, "label": "H1", "text": "RTE 1 EGLL/KJFK", "timestamp": "2026-12-01T12:05:00Z"},
        {"id": 1, "label": "5Z", "text": "x", "latitude": 51.47, "longitude": -0.45, "altitude": 0,
         "timestamp": "2026-12-01T04:30:00Z"},
    ]
    route = api.get("/v1/messages").respond(json=rows)
    out = await call("flight_track", {"flight_id": 5559554057})
    assert route.calls.last.request.url.params["flight_id"] == "5559554057"
    assert out["points"] == 3 and out["messagesScanned"] == 5
    assert [p["format"] for p in out["track"]] == ["api", "arinc-pos", "label16"]
    assert out["last"]["altitudeFt"] == 32198 and out["last"]["heardBy"] == 2
    assert out["first"]["at"] == "2026-12-01T04:30:00Z"
    assert out["byFormat"] == {"api": 1, "arinc-pos": 1, "label16": 1}


async def test_flight_track_needs_target(api):
    out = await call("flight_track", {})
    assert out["found"] is False
