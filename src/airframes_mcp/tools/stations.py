"""Feeder station tools.

Privacy: station records can include the feeder's IP address, exact coordinates and
owner details. These tools only ever output the fuzzed (public) location and never
the IP, exact position or user fields.
"""

from __future__ import annotations

import asyncio
import math
from typing import Any, Literal
from urllib.parse import quote

from mcp.server.mcpserver import MCPServer

from airframes_mcp.client import AirframesClient, AirframesError
from airframes_mcp.shaping import clamp, pick
from airframes_mcp.tools import READ_ONLY
from airframes_mcp.tools.messages import LINK_LABELS, fetch_messages, fetch_raw_messages

STATION_FIELDS = (
    "id", "ident", "type", "status", "description", "sourceApplication", "sourceType",
    "sourceProtocol", "equipmentSdr", "equipmentFilters", "equipmentAntenna", "systemPlatform",
    "systemOS", "nearestAirportIcao", "countryName", "flagEmoji", "messagesCount",
    "lastReportAt", "createdAt", "flagged", "flaggedReason",
)

FEED_FIELDS = (
    "mode", "label", "state", "decoder", "format", "sdrState", "lastMessageAt", "messages",
    "openedAt", "connectedAt", "reconnects", "rttMs", "clockSynced", "closedAt", "closeReason",
)

async def resolve_station(api: AirframesClient, station: str) -> dict[str, Any] | None:
    """Find a station by numeric id or by ident (e.g. CRANAGE01)."""
    s = station.strip()
    if s.isdigit():
        found = await api.get(f"/v1/stations/{s}")
        if found:
            return found
    return await api.get(f"/v1/stations/ident/{quote(s, safe='')}")


AIRCRAFT_SCAN_PAGES = 20   # 20 x 100 messages


def aggregate_aircraft(rows: list[dict[str, Any]], military_filter: str = "all") -> list[dict[str, Any]]:
    """Group raw messages into one row per aircraft, busiest first."""
    by: dict[str, dict[str, Any]] = {}
    for m in rows:
        if m.get("label") in LINK_LABELS:
            continue
        af = m.get("airframe") if isinstance(m.get("airframe"), dict) else {}
        tail = m.get("tail") or af.get("tail")
        icao = af.get("icao") or m.get("fromHex")
        key = str(af.get("id") or tail or icao or "")
        if not key:
            continue
        row = by.get(key)
        if row is None:
            row = by[key] = {
                "tail": tail, "icao": icao, "type": af.get("icaoType"),
                "operator": af.get("owner") or ((af.get("airline") or {}).get("name") if isinstance(af.get("airline"), dict) else None),
                "military": af.get("military") if "military" in af else (True if military_filter == "military" else None),
                "flights": [], "messages": 0, "firstHeard": m.get("timestamp"), "lastHeard": m.get("timestamp"),
                "_ids": set(),
            }
        # Count each message once even if the API returns repeated rows.
        mid = m.get("id")
        if mid in row["_ids"]:
            continue
        row["_ids"].add(mid)
        row["messages"] += 1
        fn = m.get("flightNumber")
        if fn and fn not in row["flights"]:
            row["flights"].append(fn)
        ts = m.get("timestamp")
        if ts:
            if not row["firstHeard"] or str(ts) < str(row["firstHeard"]):
                row["firstHeard"] = ts
            if not row["lastHeard"] or str(ts) > str(row["lastHeard"]):
                row["lastHeard"] = ts
    out = []
    for row in by.values():
        row.pop("_ids", None)
        out.append({k: v for k, v in row.items() if v not in (None, [], "")})
    out.sort(key=lambda r: (-r["messages"], str(r.get("tail") or "")))
    return out


def _points(geo: Any):
    """Yield (lon, lat) pairs from any GeoJSON object."""
    if isinstance(geo, dict):
        if "coordinates" in geo:
            yield from _points(geo["coordinates"])
        for key in ("features", "geometry", "geometries"):
            if key in geo:
                yield from _points(geo[key])
    elif isinstance(geo, list):
        if len(geo) >= 2 and all(isinstance(v, (int, float)) for v in geo[:2]):
            yield geo[0], geo[1]
        else:
            for item in geo:
                yield from _points(item)


def summarise_coverage(geo: Any) -> dict[str, Any] | None:
    """Reduce a coverage polygon to its extent: the furthest north/south/east/west
    positions heard, and the area's size. Independent of the station's own location,
    which Airframes hides."""
    pts = [(lon, lat) for lon, lat in _points(geo) if -180 <= lon <= 180 and -90 <= lat <= 90]
    if not pts:
        return None
    lons = [p[0] for p in pts]
    lats = [p[1] for p in pts]
    mid_lat = math.radians((max(lats) + min(lats)) / 2)
    ns_nm = (max(lats) - min(lats)) * 60
    ew_nm = (max(lons) - min(lons)) * 60 * math.cos(mid_lat)
    return {
        "northmostLat": round(max(lats), 3),
        "southmostLat": round(min(lats), 3),
        "eastmostLon": round(max(lons), 3),
        "westmostLon": round(min(lons), 3),
        "spanNorthSouthNm": round(ns_nm),
        "spanEastWestNm": round(ew_nm),
        "points": len(pts),
    }


def _feed(raw: dict[str, Any]) -> dict[str, Any]:
    out = pick(raw, FEED_FIELDS)
    hz = raw.get("frequenciesHz")
    if isinstance(hz, list) and hz:
        out["frequenciesMHz"] = [round(f / 1e6, 4) for f in hz if isinstance(f, (int, float))]
    up = raw.get("upMs")
    if isinstance(up, (int, float)):
        out["uptimeHours"] = round(up / 3_600_000, 1)
    return out


async def _optional(coro):
    """Run a secondary lookup; return (result, None) or (None, error message)."""
    try:
        return await coro, None
    except AirframesError as e:
        return None, str(e)


def register(mcp: MCPServer, api: AirframesClient) -> None:
    @mcp.tool(annotations=READ_ONLY)
    async def station_status(
        station: str, coverage_window: Literal["1hour", "24hours"] = "24hours"
    ) -> dict[str, Any]:
        """Status of an Airframes feeder station: details and equipment, last report,
        lifetime message count, live per-feed status (mode, frequencies, state, last
        message, reconnects; for feed-gateway stations) and coverage extent: the furthest
        north/south/east/west aircraft positions it heard.

        Args:
            station: Numeric station id (e.g. "237370317") or station ident (e.g. "CRANAGE01").
            coverage_window: "24hours" (default) or "1hour".

        Only the station's fuzzed public location is used; IP addresses, exact positions
        and owner details are never returned.
        """
        if not station.strip():
            return {"found": False, "error": "station is empty"}
        try:
            raw = await resolve_station(api, station)
        except AirframesError as e:
            return {"found": False, "error": str(e)}
        if not isinstance(raw, dict) or not raw.get("id"):
            return {"found": False, "station": station.strip()}

        sid = raw["id"]
        out: dict[str, Any] = {"found": True, "station": pick(raw, STATION_FIELDS)}
        lat, lon = raw.get("fuzzedLatitude"), raw.get("fuzzedLongitude")
        if lat is not None and lon is not None:
            out["station"]["publicLocation"] = {
                "lat": lat, "lon": lon,
                "note": "Fuzzed by Airframes for privacy; often a nearby city centre, not the real site.",
            }

        (feeds, feeds_err), (cov, cov_err) = await asyncio.gather(
            _optional(api.get(f"/v1/stations/{sid}/feeds")),
            _optional(api.get(f"/v1/stations/{sid}/coverage", {"timeFilter": coverage_window})),
        )

        feed_list = [_feed(f) for f in (feeds or {}).get("feeds") or [] if isinstance(f, dict)] \
            if isinstance(feeds, dict) else []
        if feed_list or (isinstance(feeds, dict) and feeds.get("connected")):
            out["feeds"] = {"connected": feeds.get("connected"), "at": feeds.get("at"), "feeds": feed_list}
        elif feeds_err:
            out["feeds"] = {"unavailable": feeds_err}
        else:
            out["feeds"] = {"note": "No feed-gateway status. This station sends data directly "
                                    "(e.g. acarsdec/dumpvdl2 over UDP), so per-feed status isn't reported; "
                                    "lastReportAt shows it is alive."}

        coverage = summarise_coverage(cov) or summarise_coverage(raw.get("coverage"))
        if coverage:
            out["coverage"] = {"window": coverage_window, **coverage}
        elif cov_err:
            out["coverage"] = {"unavailable": cov_err}
        return out

    @mcp.tool(annotations=READ_ONLY)
    async def station_messages(
        station: str,
        hours: int = 1,
        limit: int = 20,
        text: str | None = None,
        labels: str | None = None,
        military: Literal["all", "military", "civil"] = "all",
        include_link_messages: bool = False,
    ) -> dict[str, Any]:
        """Messages a feeder station has received recently, newest first.

        Args:
            station: Numeric station id or ident (e.g. "CRANAGE01").
            hours: How far back to look (1-168, default 1).
            limit: Maximum messages to return (1-100, default 20).
            text: Only messages whose text contains this (case-insensitive).
            labels: Comma-separated ACARS labels to include, e.g. "H1,5Z".
            military: "military" for aircraft Airframes flags as military only, "civil" to
                exclude them, "all" (default).
            include_link_messages: Include link-level housekeeping (_d, Q0, SQ). Default off.

        For "which aircraft did my station hear", use station_aircraft instead.
        """
        if not station.strip():
            return {"found": False, "error": "station is empty"}
        try:
            raw = await resolve_station(api, station)
            if not isinstance(raw, dict) or not raw.get("id"):
                return {"found": False, "station": station.strip()}
            msgs = await fetch_messages(
                api, {"station_ids": raw["id"], "text": text, "labels": labels,
                      "aircraft": None if military == "all" else military},
                limit=clamp(limit, 1, 100), hours=clamp(hours, 1, 168),
                include_link_messages=include_link_messages,
            )
        except AirframesError as e:
            return {"found": False, "error": str(e)}
        return {
            "found": True,
            "station": {"id": raw["id"], "ident": raw.get("ident")},
            "hours": clamp(hours, 1, 168),
            "military": military,
            "count": len(msgs),
            "messages": msgs,
        }

    @mcp.tool(annotations=READ_ONLY)
    async def station_aircraft(
        station: str,
        hours: int = 24,
        military: Literal["all", "military", "civil"] = "all",
        limit: int = 50,
    ) -> dict[str, Any]:
        """Every aircraft a feeder station heard in a time window, one row per aircraft:
        registration, ICAO hex, type, operator, military flag, flight numbers, message
        count and first/last heard. Busiest first.

        Args:
            station: Numeric station id or ident (e.g. "CRANAGE01").
            hours: How far back to look (1-168, default 24).
            military: "military" for aircraft Airframes flags as military only (uses the
                API's own flag, not callsign guessing), "civil" to exclude them, "all" (default).
            limit: Maximum aircraft to return (1-200, default 50).

        Busy stations hear thousands of messages a day; this scans up to the most recent
        2,000. If "truncated" is true, narrow the window or use military="military".
        """
        if not station.strip():
            return {"found": False, "error": "station is empty"}
        try:
            st = await resolve_station(api, station)
            if not isinstance(st, dict) or not st.get("id"):
                return {"found": False, "station": station.strip()}
            rows, truncated = await fetch_raw_messages(
                api, {"station_ids": st["id"], "aircraft": None if military == "all" else military},
                hours=clamp(hours, 1, 168), max_pages=AIRCRAFT_SCAN_PAGES,
            )
        except AirframesError as e:
            return {"found": False, "error": str(e)}

        aircraft = aggregate_aircraft(rows, military_filter=military)
        out_rows = aircraft[: clamp(limit, 1, 200)]
        result: dict[str, Any] = {
            "found": True,
            "station": {"id": st["id"], "ident": st.get("ident")},
            "hours": clamp(hours, 1, 168),
            "military": military,
            "messagesScanned": len(rows),
            "aircraftCount": len(aircraft),
            "aircraft": out_rows,
        }
        if truncated:
            result["truncated"] = True
            result["note"] = ("Only the most recent messages were scanned; older aircraft in "
                              "the window may be missing. Narrow 'hours' for a complete list.")
        return result
