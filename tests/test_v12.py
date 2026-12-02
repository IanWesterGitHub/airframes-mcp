"""Tests for v0.12: route from events/message text (#15), callsign variants and legacy prefixes (#32)."""

import pytest
import respx
from mcp.client.client import Client

from airframes_mcp.client import AirframesClient
from airframes_mcp.routes import route_from_events, route_from_texts
from airframes_mcp.server import build_server
from airframes_mcp.tools.flights import callsign_variants, with_legacy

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


# --- unit: message text (layouts seen live on 2 Dec 2026) ---------------------------------

def _m(text, ts="2026-12-02T10:00:00Z"):
    return {"text": text, "timestamp": ts}


def test_fpn_departure_and_arrival():
    r = route_from_texts([_m("FPN/RP:DA:KLAX:AA:KORD:CR:KLAXKORD(10C)..MYRRS:A:FYTTE7")])
    assert (r["departure"], r["arrival"], r["basis"]) == ("KLAX", "KORD", "flight plan")


def test_fpn_with_crc_glued_on():
    r = route_from_texts([_m("FPN/RP..NONTU,N41300W004101:DA:EHAM:AA:LEMDC4AD")])
    assert (r["departure"], r["arrival"]) == ("EHAM", "LEMD")


def test_flight_number_followed_by_pair():
    rows = [_m("TKO/43A03\r\nN894AT021226102952DL1555KORFKDTWDL0511000044000"),
            _m("PNU/36001\r\nN894AT021226105107DL1555KORFKDTW051153600", "2026-12-02T10:52:00Z")]
    r = route_from_texts(rows, ["DL1555"], ["N894AT"])
    assert (r["departure"], r["arrival"], r["basis"], r["seen"]) == ("KORF", "KDTW", "flight number", 2)


def test_registration_followed_by_pair():
    r = route_from_texts([_m("EB0032AA_ G-ZBLJ KSEAEGLL538\r\n 53851")], ["BA048Q"], ["G-ZBLJ"])
    assert (r["departure"], r["arrival"], r["basis"]) == ("KSEA", "EGLL", "registration")


def test_airbus_maintenance_report_and_header():
    cfdiu = _m("A320,110335,1,1,TB000000/REP019,01,01,4/CCN373NW,DEC02,111327,KDCA,KDTW,2869/C0TCF050")
    r = route_from_texts([cfdiu], ["NW2869"], ["N373NW"])
    assert (r["departure"], r["arrival"], r["basis"]) == ("KDCA", "KDTW", "maintenance report")
    r = route_from_texts([_m("021130 KDCA KDTW7\r\n/FN 2869\r\nD")])
    assert (r["departure"], r["arrival"], r["basis"]) == ("KDCA", "KDTW", "message header")
    assert route_from_texts([_m("TEXT 021130 KDCA KDTW")]) == {}   # header only at the start


def test_newest_wins_after_replan():
    rows = [_m(":DA:EGLL:AA:KJFK:F:..", "2026-12-02T08:00:00Z"),
            _m(":DA:EGLL:AA:CYQX:F:..", "2026-12-02T11:00:00Z")]
    assert route_from_texts(rows)["arrival"] == "CYQX"


def test_no_false_positives():
    rows = [_m("POSN41455W093197,CINOR,110037,350,CID,110828,RFD,M57"),
            _m("DL15550KORFKDTW"),             # different flight number (DL15550)
            _m("DL1555 XAAAKDTW"),             # X is not an ICAO region letter
            _m("DL1555 KDTWKDTW")]             # same airport twice
    assert route_from_texts(rows, ["DL1555"]) == {}


# --- unit: events -------------------------------------------------------------------------

def test_events_fill_and_detect_diversion():
    events = [
        {"eventAt": "2026-12-02T08:20:00Z", "code": "OFF",
         "details": {"departure_airport": "EGLL", "arrival_airport": "KJFK", "time": "0820"}},
        {"eventAt": "2026-12-02T09:00:00Z", "code": "ROUTE", "details": {"departure": "EGLL", "arrival": "KJFK"}},
        {"eventAt": "2026-12-02T11:00:00Z", "code": "PRG", "details": {"arrival_airport": "CYQX", "eta": "1243"}},
        {"eventAt": "2026-12-02T11:05:00Z", "code": "POS", "details": {"waypoint": "MOL"}},
    ]
    r = route_from_events(events)
    assert (r["departure"], r["arrival"]) == ("EGLL", "CYQX")
    assert r["arrivalChanges"] == [{"from": "KJFK", "to": "CYQX", "at": "2026-12-02T11:00:00Z", "event": "PRG"}]


def test_events_ignore_non_airport_values():
    assert route_from_events([{"eventAt": "x", "details": {"departure": "0820", "arrival": "16O"}}]) == {}


# --- unit: #32 ----------------------------------------------------------------------------

def test_callsign_variants_include_acars_padding():
    assert callsign_variants({"WS", "WJA"}, 2, "") == ["WS0002", "WJA2", "WS2"]
    assert callsign_variants({"BA"}, 1391, "") == ["BA1391"]


def test_delta_also_searches_northwest():
    assert with_legacy({"DL", "DAL"}) == {"DL", "DAL", "NW", "NWA"}
    assert with_legacy({"BA", "BAW"}) == {"BA", "BAW"}


# --- tools --------------------------------------------------------------------------------

async def test_get_flight_fills_origin_from_events(api):
    api.get("/v1/flights/5").respond(json={
        "id": 5, "flight": "BA69WL", "destinationAirport": "LOWW",
        "events": [{"eventAt": "2026-12-02T10:40:00Z", "code": "OFF",
                    "details": {"departure_airport": "EGLL", "arrival_airport": "LOWW"}}]})
    msgs = api.get("/v1/messages").respond(json=[])
    f = (await call("get_flight", {"flight_id": 5}))["flight"]
    assert (f["departingAirport"], f["destinationAirport"]) == ("EGLL", "LOWW")
    assert f["routeSource"] == {"departingAirport": "flight events"}
    assert not msgs.called      # both known: no extra API calls


async def test_get_flight_leaves_api_route_alone(api):
    api.get("/v1/flights/6").respond(json={"id": 6, "departingAirport": "PHNL", "destinationAirport": "KJFK"})
    msgs = api.get("/v1/messages").respond(json=[])
    f = (await call("get_flight", {"flight_id": 6}))["flight"]
    assert (f["departingAirport"], f["destinationAirport"]) == ("PHNL", "KJFK")
    assert "routeSource" not in f and not msgs.called


async def test_get_flight_falls_back_to_message_text(api):
    api.get("/v1/flights/7").respond(json={
        "id": 7, "flight": "DL1555", "flightIcao": "DAL1555", "createdAt": "2026-12-02T10:36:59Z",
        "airframe": {"id": 7381, "tail": "N894AT"}})
    api.get("/v1/messages", params={"flight_id": "7"}).respond(json=[
        {"id": 1, "flightNumber": "DL1555", "timestamp": "2026-12-02T10:52:53Z",
         "text": "PNU/36001\r\nN894AT021226105107DL1555KORFKDTW051153600"}])
    fpn = api.get("/v1/messages", params={"airframe_ids": "7381"}).respond(json=[])
    f = (await call("get_flight", {"flight_id": 7}))["flight"]
    assert (f["departingAirport"], f["destinationAirport"]) == ("KORF", "KDTW")
    assert f["routeSource"]["destinationAirport"].startswith("message text (flight number")
    assert fpn.called


async def test_find_flight_tries_northwest_prefix_for_delta(api):
    api.get("/v1/airlines/iata/DL").respond(json=[{"iata": "DL", "icao": "DAL", "active": True}])
    api.get("/v1/flights/live").respond(401)
    api.get("/v1/flights/active").respond(401)
    api.get("/v1/flights").respond(json=[])
    hit = {"id": 9, "text": "NW2312 POS ...", "flightNumber": "NW2312", "tail": "N123DN",
           "flight": {"id": 4242, "flight": "NW2312"}, "timestamp": "2026-12-02T10:00:00Z"}
    nw = api.get("/v1/messages", params={"text": "NW2312"}).respond(json=[hit])
    api.get("/v1/flights/4242").respond(json={"id": 4242, "flight": "NW2312",
                                              "departingAirport": "KATL", "destinationAirport": "KMSP"})
    api.get("/v1/messages").respond(json=[])
    out = await call("find_flight", {"flight_number": "DL2312", "messages": 0})
    assert nw.called and out["found"] and out["flight"]["flightId"] == 4242
    assert "NW" in out.get("flight", {}).get("flight", "")


# --- #33: alphanumeric callsigns and live route hints -------------------------------------

def test_alphanumeric_callsigns_parse():
    from airframes_mcp.shaping import flight_key, parse_flight_number
    assert parse_flight_number("U245WE") == ("U2", 45, "WE")
    assert parse_flight_number("EZY45WE") == ("EZY", 45, "WE")
    assert parse_flight_number("BA 69WL") == ("BA", 69, "WL")
    assert flight_key("U245WE") == flight_key("u2 45we")
    assert parse_flight_number("BA173A") == ("BA", 173, "A")      # unchanged
    assert callsign_variants({"U2", "EZY"}, 45, "WE") == ["EZY45WE", "U245WE"]   # no zero-padding


async def test_find_flight_alphanumeric_uses_live_route(api):
    api.get("/v1/airlines/iata/U2").respond(json=[{"iata": "U2", "icao": "EZY", "active": True}])
    api.get("/v1/airlines/icao/EZY").respond(json={"iata": "U2", "icao": "EZY", "active": True})
    api.get("/v1/flights/live").respond(json=[
        {"dbId": "77", "flightIata": "U245WE", "flightRaw": "U245WE", "tail": "G-UZHL",
         "departure": "EGGW", "arrival": "GMMX", "phase": "airborne"}])
    api.get("/v1/flights/77").respond(json={"id": 77, "flight": "U245WE", "createdAt": "2026-12-02T10:00:00Z",
                                            "airframe": {"id": 1, "tail": "G-UZHL"}})
    api.get("/v1/messages").respond(json=[])
    out = await call("find_flight", {"flight_number": "EZY45WE", "messages": 0})
    f = out["flight"]
    assert out["found"] and out["source"] == "live" and f["flightId"] == 77
    assert (f["departingAirport"], f["destinationAirport"]) == ("EGGW", "GMMX")
    assert f["routeSource"] == {"departingAirport": "live flight list", "destinationAirport": "live flight list"}
