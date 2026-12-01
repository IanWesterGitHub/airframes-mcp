"""Feeder station tools.

Privacy: station records can include the feeder's IP address, exact coordinates and
owner details. These tools only ever output the fuzzed (public) location and never
the IP, exact position or user fields.
"""

from __future__ import annotations

import asyncio
import math
from typing import Any
from urllib.parse import quote

from mcp.server.mcpserver import MCPServer

from airframes_mcp.client import AirframesClient, AirframesError
from airframes_mcp.shaping import clamp, pick
from airframes_mcp.tools import READ_ONLY
from airframes_mcp.tools.messages import fetch_messages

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

EARTH_RADIUS_NM = 3440.065


async def resolve_station(api: AirframesClient, station: str) -> dict[str, Any] | None:
    """Find a station by numeric id or by ident (e.g. CRANAGE01)."""
    s = station.strip()
    if s.isdigit():
        found = await api.get(f"/v1/stations/{s}")
        if found:
            return found
    return await api.get(f"/v1/stations/ident/{quote(s, safe='')}")


def _distance_bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> tuple[float, float]:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    dist = 2 * EARTH_RADIUS_NM * math.asin(min(1.0, math.sqrt(a)))
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return dist, (math.degrees(math.atan2(y, x)) + 360) % 360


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


_COMPASS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]


def summarise_coverage(geo: Any, lat: float | None, lon: float | None) -> dict[str, Any] | None:
    """Reduce a coverage polygon to max range overall and per compass sector (approximate:
    measured from the station's fuzzed location)."""
    if lat is None or lon is None:
        return None
    best: dict[str, float] = {}
    overall = (0.0, 0.0)
    n = 0
    for plon, plat in _points(geo):
        n += 1
        dist, brg = _distance_bearing(lat, lon, plat, plon)
        sector = _COMPASS[int(((brg + 22.5) % 360) // 45)]
        best[sector] = max(best.get(sector, 0.0), dist)
        if dist > overall[0]:
            overall = (dist, brg)
    if n == 0:
        return None
    return {
        "maxRangeNm": round(overall[0]),
        "maxRangeBearing": round(overall[1]),
        "maxRangeNmBySector": {s: round(best[s]) for s in _COMPASS if s in best},
        "note": "Approximate: measured from the station's fuzzed (public) location.",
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
    async def station_status(station: str) -> dict[str, Any]:
        """Status of an Airframes feeder station: details and equipment, last report,
        lifetime and 24-hour message counts, live per-feed status (mode, frequencies,
        state, last message, reconnects) and approximate coverage range.

        Args:
            station: Numeric station id (e.g. "237370317") or station ident (e.g. "CRANAGE01").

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
        lat, lon = raw.get("fuzzedLatitude"), raw.get("fuzzedLongitude")
        out: dict[str, Any] = {"found": True, "station": pick(raw, STATION_FIELDS)}
        if lat is not None and lon is not None:
            out["station"]["fuzzedLocation"] = {"lat": lat, "lon": lon}

        (feeds, feeds_err), (counts, counts_err) = await asyncio.gather(
            _optional(api.get(f"/v1/stations/{sid}/feeds")),
            _optional(api.get("/v1/stations/counts_24_hours")),
        )

        if isinstance(counts, list):
            row = next((c for c in counts if isinstance(c, dict) and c.get("station_id") == sid), None)
            out["messagesLast24h"] = row.get("messages_count") if row else 0
        elif counts_err:
            out["messagesLast24h"] = {"unavailable": counts_err}

        if isinstance(feeds, dict):
            out["feeds"] = {
                "connected": feeds.get("connected"),
                "at": feeds.get("at"),
                "feeds": [_feed(f) for f in feeds.get("feeds") or [] if isinstance(f, dict)],
            }
        elif feeds_err:
            out["feeds"] = {"unavailable": feeds_err}
        else:
            out["feeds"] = {"note": "No feed-gateway status (station may feed via UDP/TCP instead)."}

        coverage = summarise_coverage(raw.get("coverage"), lat, lon)
        if coverage:
            out["coverage"] = coverage
        return out

    @mcp.tool(annotations=READ_ONLY)
    async def station_messages(
        station: str,
        hours: int = 1,
        limit: int = 20,
        text: str | None = None,
        labels: str | None = None,
    ) -> dict[str, Any]:
        """Messages a feeder station has received recently, newest first.

        Args:
            station: Numeric station id or ident (e.g. "CRANAGE01").
            hours: How far back to look (1-168, default 1).
            limit: Maximum messages to return (1-100, default 20).
            text: Only messages whose text contains this (case-insensitive).
            labels: Comma-separated ACARS labels to include, e.g. "H1,5Z".
        """
        if not station.strip():
            return {"found": False, "error": "station is empty"}
        try:
            raw = await resolve_station(api, station)
            if not isinstance(raw, dict) or not raw.get("id"):
                return {"found": False, "station": station.strip()}
            msgs = await fetch_messages(
                api, {"station_ids": raw["id"], "text": text, "labels": labels},
                limit=clamp(limit, 1, 100), hours=clamp(hours, 1, 168),
            )
        except AirframesError as e:
            return {"found": False, "error": str(e)}
        return {
            "found": True,
            "station": {"id": raw["id"], "ident": raw.get("ident")},
            "hours": clamp(hours, 1, 168),
            "count": len(msgs),
            "messages": msgs,
        }
