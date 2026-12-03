"""Flights in the air now: around a point or station, and at an airport (#4).

Both tools use Airframes' live/active flight lists, which need an API key.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer

from airframes_mcp.client import AirframesClient, AirframesError
from airframes_mcp.shaping import clamp, ref
from airframes_mcp.tools import READ_ONLY
from airframes_mcp.tools.stations import public_position, resolve_station

MAX_RADIUS_NM = 250
NM_PER = {"nm": 1.0, "miles": 1.150779, "km": 1.852}
_COMPASS = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
            "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]
NEEDS_KEY = ("This needs an Airframes API key (live flight data isn't available keyless). "
             "Set AIRFRAMES_API_KEY; you can get one from your account on the Airframes.io website.")


def distance_nm(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 2 * 3440.065 * math.asin(min(1.0, math.sqrt(a)))


def bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2, dl = math.radians(lat1), math.radians(lat2), math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360) % 360


def compass(deg: float) -> str:
    return _COMPASS[int((deg + 11.25) // 22.5) % 16]


def _iso_ms(ms: Any) -> str | None:
    if isinstance(ms, (int, float)) and ms > 0:
        return datetime.fromtimestamp(ms / (1000 if ms > 1e11 else 1), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return None


def _age_min(ms: Any, now: datetime) -> int | None:
    if isinstance(ms, (int, float)) and ms > 0:
        t = datetime.fromtimestamp(ms / (1000 if ms > 1e11 else 1), timezone.utc)
        return max(0, int((now - t).total_seconds() // 60))
    return None


def _airport(value: Any) -> str | None:
    v = ref(value)
    if isinstance(v, dict):
        v = v.get("icao") or v.get("ident") or v.get("code")
    return v.upper() if isinstance(v, str) and v.strip() else None


def summarise_live(f: dict[str, Any], lat: float, lon: float, factor: float, now: datetime) -> dict[str, Any]:
    pos = f.get("position") or {}
    out: dict[str, Any] = {
        "flightId": int(f["dbId"]) if str(f.get("dbId") or "").isdigit() else f.get("dbId"),
        "flight": f.get("flightIata") or f.get("flightRaw") or f.get("flightIcao"),
        "callsign": f.get("flightIcao"),
        "tail": f.get("tail"), "icao": f.get("hex"), "type": f.get("aircraftType"),
        "airline": f.get("airline"), "from": _airport(f.get("departure")), "to": _airport(f.get("arrival")),
        "phase": f.get("phase"), "military": bool(f.get("military")),
        "messagesCount": f.get("messagesCount"),
    }
    plat, plon = pos.get("lat"), pos.get("lon")
    if isinstance(plat, (int, float)) and isinstance(plon, (int, float)):
        d = distance_nm(lat, lon, plat, plon)
        b = bearing_deg(lat, lon, plat, plon)
        out["distance"] = round(d * factor, 1)
        out["bearing"] = f"{round(b):03d}° {compass(b)}"
        out["position"] = {k: v for k, v in {
            "lat": round(plat, 4), "lon": round(plon, 4), "altitudeFt": pos.get("alt"),
            "groundSpeedKt": pos.get("speed"), "track": pos.get("track"),
            "at": _iso_ms(pos.get("timestamp")), "ageMinutes": _age_min(pos.get("timestamp"), now),
            "confidence": pos.get("confidence"),
        }.items() if v is not None}
    return {k: v for k, v in out.items() if v not in (None, "")}


_TIME_FIELDS = ("departureTimeScheduled", "departureTimeEstimated", "departureTimeActual",
                "arrivalTimeScheduled", "arrivalTimeEstimated", "arrivalTimeActual",
                "departureGateScheduled", "departureGateActual", "arrivalGateScheduled", "arrivalGateActual")


def summarise_active(f: dict[str, Any]) -> dict[str, Any]:
    af = f.get("airframe") if isinstance(f.get("airframe"), dict) else {}
    al = f.get("airline") if isinstance(f.get("airline"), dict) else {}
    out: dict[str, Any] = {
        "flightId": f.get("id"), "flight": f.get("flightIata") or f.get("flight") or f.get("flightIcao"),
        "callsign": f.get("flightIcao"), "tail": af.get("tail"), "type": af.get("icaoType"),
        "airline": al.get("name"), "from": _airport(f.get("departingAirport")),
        "to": _airport(f.get("destinationAirport")), "phase": f.get("phase"), "status": f.get("status"),
        "military": bool(af.get("military")),
    }
    for k in _TIME_FIELDS:
        if f.get(k):
            out[k] = f[k]
    if isinstance(f.get("latitude"), (int, float)) and isinstance(f.get("longitude"), (int, float)):
        out["position"] = {k: v for k, v in {
            "lat": round(f["latitude"], 4), "lon": round(f["longitude"], 4),
            "altitudeFt": f.get("altitude"), "groundSpeedKt": f.get("groundSpeed"), "track": f.get("track"),
        }.items() if v is not None}
    out["updatedAt"] = f.get("updatedAt")
    return {k: v for k, v in out.items() if v not in (None, "")}


def _sort_time(f: dict[str, Any], kind: str) -> str:
    keys = (("arrivalTimeActual", "arrivalTimeEstimated", "arrivalTimeScheduled") if kind == "arrivals"
            else ("departureTimeActual", "departureTimeEstimated", "departureTimeScheduled"))
    for k in keys:
        if f.get(k):
            return str(f[k])
    return "0000" if kind == "departures" else "9999"


def _military_ok(is_mil: bool, military: str) -> bool:
    return military == "all" or (military == "military") == is_mil


def register(mcp: MCPServer, api: AirframesClient) -> None:
    @mcp.tool(annotations=READ_ONLY)
    async def flights_in_area(
        lat: float | None = None,
        lon: float | None = None,
        station: str | None = None,
        radius: float = 50,
        units: Literal["nm", "miles", "km"] = "nm",
        military: Literal["all", "military", "civil"] = "all",
        limit: int = 50,
    ) -> dict[str, Any]:
        """Show the flights Airframes is tracking right now around a point or a feeder station,
        nearest first, e.g. "what's flying within 30 miles of Manchester?".

        Args:
            lat / lon: Centre point in decimal degrees (for a town or airport, use its
                coordinates).
            station: Or centre on a feeder station (id or ident, e.g. "CRANAGE01"), using its
                published position.
            radius: Search radius (default 50; at most 250 nm).
            units: "nm" (default), "miles" or "km", for radius and distances.
            military: "all" (default), "military" or "civil".
            limit: Maximum flights to return (1-200, default 50).

        Each flight has flight number, tail, type, airline, from/to airports where known,
        phase, distance and compass bearing from the centre, and its latest position with
        altitude, speed and age. Positions come from ACARS reports, so they can be several
        minutes old and some flights in the area may not appear. Needs an API key.
        """
        factor = NM_PER[units]
        centre: dict[str, Any] = {}
        try:
            if station:
                st = await resolve_station(api, station)
                if not isinstance(st, dict) or not st.get("id"):
                    return {"found": False, "error": f"Station '{station}' not found."}
                pos = public_position(st)
                if not pos:
                    return {"found": False, "error": f"{st.get('ident')} has no published position."}
                lat, lon = pos["lat"], pos["lon"]
                centre = {"station": st.get("ident"), "positionKind": pos["kind"]}
            elif lat is None or lon is None:
                return {"found": False, "error": "Give lat and lon, or a station."}
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                return {"found": False, "error": "lat must be -90..90 and lon -180..180."}
            radius_nm = min(max(radius / factor, 1.0), MAX_RADIUS_NM)
            rows = await api.get("/v1/flights/live", {"lat": lat, "lon": lon,
                                                      "radiusNm": round(radius_nm, 1), "withPosition": "true"})
        except AirframesError as e:
            if "401" in str(e) or "403" in str(e):
                return {"found": False, "error": NEEDS_KEY}
            return {"found": False, "error": str(e)}
        now = datetime.now(timezone.utc)
        flights = [summarise_live(f, lat, lon, factor, now) for f in (rows or []) if isinstance(f, dict)]
        flights = [f for f in flights if _military_ok(f.get("military", False), military)]
        flights.sort(key=lambda f: f.get("distance", 1e9))
        n = clamp(limit, 1, 200)
        out = {
            "found": bool(flights),
            "centre": {"lat": round(lat, 4), "lon": round(lon, 4), **centre},
            "radius": round(radius_nm * factor, 1), "units": units,
            "count": len(flights), "flights": flights[:n],
        }
        if len(flights) > n:
            out["truncated"] = True
        if centre.get("positionKind") in ("fuzzed", "geoip"):
            out["note"] = (f"{centre['station']}'s published position is {centre['positionKind']}, "
                           "so distances are approximate.")
        return out

    @mcp.tool(annotations=READ_ONLY)
    async def airport_flights(
        airport: str,
        direction: Literal["both", "arrivals", "departures"] = "both",
        military: Literal["all", "military", "civil"] = "all",
        limit: int = 40,
    ) -> dict[str, Any]:
        """Show current arrivals and departures at an airport that Airframes is tracking,
        e.g. "what's inbound to Manchester?" or "departures from EGLL".

        Args:
            airport: ICAO airport code, e.g. "EGCC" (Manchester), "EGLL" (Heathrow),
                "KJFK". Convert IATA codes (MAN, LHR) to ICAO first.
            direction: "both" (default), "arrivals" or "departures".
            military: "all" (default), "military" or "civil".
            limit: Maximum flights per direction (1-100, default 40).

        Each flight has flight number, tail, type, airline, origin/destination, phase,
        scheduled/estimated/actual times and gates where Airframes has them, and its
        latest position. Arrivals are sorted soonest first (landed ones first), departures
        most recent first. Only flights Airframes has heard via ACARS appear, so this is not a complete
        timetable. Needs an API key.
        """
        code = airport.strip().upper()
        if len(code) != 4 or not code.isalnum():
            return {"found": False, "error": "Give a 4-letter ICAO airport code, e.g. EGCC for Manchester."}
        wanted = ["arrivals", "departures"] if direction == "both" else [direction]
        n = clamp(limit, 1, 100)
        out: dict[str, Any] = {"airport": code}
        total = 0
        for kind in wanted:
            param = "arr_airport" if kind == "arrivals" else "dep_airport"
            try:
                rows = await api.get("/v1/flights/active", {param: code})
            except AirframesError as e:
                if "401" in str(e) or "403" in str(e):
                    return {"found": False, "airport": code, "error": NEEDS_KEY}
                out[kind] = {"error": str(e)}
                continue
            flights = [summarise_active(f) for f in (rows or []) if isinstance(f, dict)]
            flights = [f for f in flights if _military_ok(f.get("military", False), military)]
            flights.sort(key=lambda f: _sort_time(f, kind), reverse=(kind == "departures"))
            total += len(flights)
            out[kind] = {"count": len(flights), "flights": flights[:n]}
            if len(flights) > n:
                out[kind]["truncated"] = True
        out["found"] = total > 0
        return out
