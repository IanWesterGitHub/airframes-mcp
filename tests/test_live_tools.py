"""flights_in_area and airport_flights (#4)."""

import pytest
import respx
from mcp.client.client import Client

from airframes_mcp.client import AirframesClient
from airframes_mcp.server import build_server
from airframes_mcp.tools.live import bearing_deg, compass, distance_nm

BASE = "https://api.test"


@pytest.fixture
def api():
    with respx.mock(base_url=BASE, assert_all_called=False) as mock:
        yield mock


async def call(tool, args, key="af_test"):
    server = build_server(AirframesClient(api_key=key, base_url=BASE))
    async with Client(server) as client:
        result = await client.call_tool(tool, args)
    assert not result.is_error, result
    return result.structured_content


def _live(dbid, flight, lat, lon, mil=False):
    return {"dbId": str(dbid), "flightIata": flight, "tail": "G-TEST", "hex": "400000", "aircraftType": "A320",
            "airline": "Test Air", "departure": "EGLL", "arrival": "EGCC", "phase": "airborne",
            "military": mil, "messagesCount": 10,
            "position": {"lat": lat, "lon": lon, "alt": 30000, "speed": 420, "track": 330,
                         "timestamp": 1796223561000, "confidence": "low"}}


def test_geometry():
    assert round(distance_nm(53.0, -2.0, 54.0, -2.0)) == 60          # 1° latitude = 60 nm
    assert compass(bearing_deg(53.0, -2.0, 54.0, -2.0)) == "N"
    assert compass(bearing_deg(53.0, -2.0, 53.0, -1.0)) == "E"


async def test_flights_in_area_sorted_with_distance_and_bearing(api):
    route = api.get("/v1/flights/live").respond(json=[
        _live(2, "BA2", 53.5, -2.37), _live(1, "BA1", 53.25, -2.37), _live(3, "RRR1", 53.3, -2.37, mil=True)])
    out = await call("flights_in_area", {"lat": 53.2, "lon": -2.37, "radius": 50, "units": "miles"})
    q = dict(route.calls[0].request.url.params)
    assert q["lat"] == "53.2" and float(q["radiusNm"]) == pytest.approx(43.4, abs=0.1)
    assert [f["flight"] for f in out["flights"]] == ["BA1", "RRR1", "BA2"]
    f = out["flights"][0]
    assert f["flightId"] == 1 and f["bearing"].endswith("N") and f["from"] == "EGLL" and f["to"] == "EGCC"
    assert f["position"]["altitudeFt"] == 30000 and f["distance"] == pytest.approx(3.5, abs=0.1)
    mil = await call("flights_in_area", {"lat": 53.2, "lon": -2.37, "military": "military"})
    assert [f["flight"] for f in mil["flights"]] == ["RRR1"]


async def test_flights_in_area_station_centre_and_fuzz_note(api):
    api.get("/v1/stations/ident/CRANAGE01").respond(json={
        "id": 9, "ident": "CRANAGE01", "useFuzzedLocation": True, "fuzzedLatitude": 51.5, "fuzzedLongitude": -0.12})
    api.get("/v1/flights/live").respond(json=[])
    out = await call("flights_in_area", {"station": "CRANAGE01"})
    assert out["centre"]["station"] == "CRANAGE01" and out["found"] is False
    assert "approximate" in out["note"]


async def test_flights_in_area_needs_key(api):
    api.get("/v1/flights/live").respond(401, json={"message": "Unauthorized"})
    out = await call("flights_in_area", {"lat": 53.2, "lon": -2.37}, key="")
    assert out["found"] is False and "API key" in out["error"]


async def test_airport_flights_both_directions(api):
    arr = [{"id": 1, "flightIata": "LS1", "phase": "airborne", "airframe": {"tail": "G-A", "icaoType": "B738"},
            "airline": {"name": "Jet2.com"}, "departingAirport": "LEPA", "destinationAirport": "EGCC",
            "arrivalTimeEstimated": "2026-12-02T16:00:00Z", "latitude": 52.0, "longitude": -2.0},
           {"id": 2, "flightIata": "LS2", "phase": "landed", "airframe": {"tail": "G-B"},
            "departingAirport": "EFKT", "destinationAirport": "EGCC", "arrivalTimeActual": "2026-12-02T15:00:00Z"}]
    dep = [{"id": 3, "flightIata": "VS127", "departingAirport": "EGCC", "destinationAirport": "KJFK",
            "departureTimeActual": "2026-12-02T15:03:00Z", "airframe": {"tail": "G-V"}},
           {"id": 4, "flightIata": "FR1", "departingAirport": "EGCC", "destinationAirport": "EIDW",
            "departureTimeActual": "2026-12-02T14:07:00Z", "airframe": {"tail": "EI-X"}}]
    a = api.get("/v1/flights/active", params={"arr_airport": "EGCC"}).respond(json=arr)
    d = api.get("/v1/flights/active", params={"dep_airport": "EGCC"}).respond(json=dep)
    out = await call("airport_flights", {"airport": "egcc"})
    assert a.called and d.called and out["found"]
    assert [f["flight"] for f in out["arrivals"]["flights"]] == ["LS2", "LS1"]       # soonest/landed first
    assert [f["flight"] for f in out["departures"]["flights"]] == ["VS127", "FR1"]   # most recent first
    assert out["arrivals"]["flights"][1]["type"] == "B738" and out["arrivals"]["flights"][1]["from"] == "LEPA"


async def test_airport_flights_validates_code():
    out = await call("airport_flights", {"airport": "MAN"})
    assert out["found"] is False and "ICAO" in out["error"]
