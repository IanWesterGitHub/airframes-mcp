"""Feeder station tools.

Privacy: station records can include the feeder's IP address, exact coordinates and
owner details. These tools only ever output the fuzzed (public) location and never
the IP, exact position or user fields.
"""

from __future__ import annotations

import asyncio
import math
import re
from collections import Counter
from typing import Any, Literal
from urllib.parse import quote

from mcp.server.mcpserver import MCPServer

from airframes_mcp.client import AirframesClient, AirframesError
from airframes_mcp.shaping import clamp, flight_key, norm_tail, pick, real_flight_number
from airframes_mcp.tools import READ_ONLY
from airframes_mcp.tools.messages import (
    LINK_LABELS, WindowError, fetch_messages, fetch_raw_messages, link_filter, resolve_window,
    window_out,
)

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


SCAN_PAGES = 50   # 50 x 100 messages


def aggregate_aircraft(rows: list[dict[str, Any]], military_filter: str = "all") -> list[dict[str, Any]]:
    """Group raw messages into one row per aircraft, busiest first.

    Rows are matched on the registration (normalised: 'G-IPDP' == 'GIPDP'), so a copy
    with no ICAO hex merges into the full one. Junk and placeholder flight numbers
    (ZD0000, GS0001...) are left out of 'flights'.
    """
    by: dict[str, dict[str, Any]] = {}
    for m in rows:
        if m.get("label") in LINK_LABELS:
            continue
        af = m.get("airframe") if isinstance(m.get("airframe"), dict) else {}
        tail = m.get("tail") or af.get("tail")
        icao = af.get("icao") or m.get("fromHex")
        key = norm_tail(tail) or str(af.get("id") or "") or (str(icao).upper() if icao else "")
        if not key:
            continue
        row = by.get(key)
        if row is None:
            row = by[key] = {"tail": tail, "flights": [], "messages": 0, "firstHeard": None,
                             "lastHeard": None, "_ids": set()}
        # Fill in details from whichever copy has them.
        if not row.get("icao") and icao:
            row["icao"] = icao
        if not row.get("type") and af.get("icaoType"):
            row["type"] = af["icaoType"]
        operator = af.get("owner") or ((af.get("airline") or {}).get("name")
                                       if isinstance(af.get("airline"), dict) else None)
        if not row.get("operator") and operator:
            row["operator"] = operator
        if "military" in af and af.get("military") is not None:
            row["military"] = row.get("military") or af["military"]
        elif military_filter == "military":
            row["military"] = True
        mid = m.get("id")
        if mid in row["_ids"]:
            continue
        row["_ids"].add(mid)
        row["messages"] += 1
        fn = real_flight_number(m.get("flightNumber"))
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
        ordered = {k: row.get(k) for k in ("tail", "icao", "type", "operator", "military", "flights",
                                           "messages", "firstHeard", "lastHeard")}
        out.append({k: v for k, v in ordered.items() if v not in (None, [], "")})
    out.sort(key=lambda r: (-r["messages"], str(r.get("tail") or "")))
    return out


_AIRLINE = re.compile(r"^([A-Z]{3}|[A-Z0-9]{2})\d")
NO_AIRLINE = "(no airline: placeholder or missing flight number)"


def _coverage_note(result: dict[str, Any], rows: list[dict[str, Any]], truncated: bool) -> None:
    if not truncated:
        return
    oldest = min((str(m.get("timestamp")) for m in rows if m.get("timestamp")), default=None)
    result["truncated"] = True
    result["coveredFrom"] = oldest
    result["note"] = ("The scan budget ran out before the start of the window, so results cover "
                      f"{oldest} onwards only. For the earlier part, call again with until={oldest}.")


def summarise_station_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Compact statistics for a set of raw station messages."""
    by_hour: Counter = Counter()
    by_freq: Counter = Counter()
    by_label: Counter = Counter()
    by_type: Counter = Counter()
    airlines: Counter = Counter()
    flights: set[str] = set()
    levels: list[float] = []
    extremes: dict[str, dict[str, Any]] = {}
    seen: set[Any] = set()
    count = 0
    for m in rows:
        if m.get("label") in LINK_LABELS or m.get("id") in seen:
            continue
        seen.add(m.get("id"))
        count += 1
        ts = str(m.get("timestamp") or "")
        if len(ts) >= 13:
            by_hour[ts[:13] + ":00Z"] += 1
        if m.get("frequency") is not None:
            by_freq[str(m["frequency"])] += 1
        if m.get("label"):
            by_label[m["label"]] += 1
        if m.get("sourceType"):
            by_type[m["sourceType"]] += 1
        fn = real_flight_number(m.get("flightNumber"))
        if fn:
            flights.add(flight_key(fn))
            am = _AIRLINE.match(fn)
            if am:
                airlines[am.group(1)] += 1
        else:
            airlines[NO_AIRLINE] += 1
        if isinstance(m.get("level"), (int, float)):
            levels.append(float(m["level"]))
        lat, lon = m.get("latitude"), m.get("longitude")
        if isinstance(lat, (int, float)) and isinstance(lon, (int, float)) and (lat or lon):
            who = {"tail": m.get("tail"), "flight": fn or None, "lat": round(lat, 3), "lon": round(lon, 3),
                   "at": m.get("timestamp")}
            for key, better in (("northmost", lambda a, b: a["lat"] > b["lat"]),
                                ("southmost", lambda a, b: a["lat"] < b["lat"]),
                                ("eastmost", lambda a, b: a["lon"] > b["lon"]),
                                ("westmost", lambda a, b: a["lon"] < b["lon"])):
                if key not in extremes or better(who, extremes[key]):
                    extremes[key] = who

    aircraft = aggregate_aircraft(rows)
    levels.sort()
    out: dict[str, Any] = {
        "messages": count,
        "uniqueAircraft": len(aircraft),
        "uniqueFlights": len(flights),
        "militaryAircraft": [a.get("tail") for a in aircraft if a.get("military")],
        "messagesPerHour": dict(sorted(by_hour.items())),
        "byFrequencyMHz": dict(by_freq.most_common()),
        "byLinkType": dict(by_type.most_common()),
        "topLabels": dict(by_label.most_common(10)),
        "topAirlines": dict(airlines.most_common(10)),
        "busiestAircraft": [
            {k: a.get(k) for k in ("tail", "type", "flights", "messages") if a.get(k)}
            for a in aircraft[:10]
        ],
    }
    if levels:
        out["signalLevel"] = {"min": levels[0], "median": levels[len(levels) // 2], "max": levels[-1]}
    if extremes:
        out["furthestPositions"] = extremes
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
        minutes: int | None = None,
        since: str | None = None,
        until: str | None = None,
    ) -> dict[str, Any]:
        """Messages a feeder station has received, newest first.

        Args:
            station: Numeric station id or ident (e.g. "CRANAGE01").
            hours: How far back to look (default 1, up to 168).
            limit: Maximum messages to return (1-100, default 20).
            text: Only messages whose text contains this (case-insensitive).
            labels: Comma-separated ACARS labels to include, e.g. "H1,5Z".
            military: "military" for aircraft Airframes flags as military only, "civil" to
                exclude them, "all" (default).
            include_link_messages: Include link-level housekeeping (_d, Q0, SQ). Default off.
            minutes: Look back this many minutes instead of hours (e.g. 15).
            since / until: Explicit UTC window, e.g. "2026-12-01T06:00" or "06:00" (today).
                Overrides hours/minutes.

        For "which aircraft did my station hear" use station_aircraft; for an overview of
        a period use station_summary.
        """
        if not station.strip():
            return {"found": False, "error": "station is empty"}
        try:
            start, end = resolve_window(hours, minutes, since, until, default_hours=1)
            raw = await resolve_station(api, station)
            if not isinstance(raw, dict) or not raw.get("id"):
                return {"found": False, "station": station.strip()}
            msgs = await fetch_messages(
                api, {"station_ids": raw["id"], "text": text, "labels": labels,
                      "aircraft": None if military == "all" else military},
                limit=clamp(limit, 1, 100), include_link_messages=include_link_messages,
                since=start, until=end,
            )
        except (AirframesError, WindowError) as e:
            return {"found": False, "error": str(e)}
        return {
            "found": True,
            "station": {"id": raw["id"], "ident": raw.get("ident")},
            "window": window_out(start, end),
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
        minutes: int | None = None,
        since: str | None = None,
        until: str | None = None,
    ) -> dict[str, Any]:
        """Every aircraft a feeder station heard in a time window, one row per aircraft:
        registration, ICAO hex, type, operator, military flag, flight numbers, message
        count and first/last heard. Busiest first.

        Args:
            station: Numeric station id or ident (e.g. "CRANAGE01").
            hours: How far back to look (default 24, up to 168).
            military: "military" for aircraft Airframes flags as military only (uses the
                API's own flag, not callsign guessing), "civil" to exclude them, "all" (default).
            limit: Maximum aircraft to return (1-200, default 50).
            minutes: Look back this many minutes instead (e.g. 15).
            since / until: Explicit UTC window, e.g. "06:00" to "12:00" today, or full
                ISO times. Use these to cover a busy day in slices.

        Scans up to 5,000 messages. If "truncated" is true, the earliest part of the window
        wasn't reached: "coveredFrom" shows how far back it got. Query the earlier part
        with until=<coveredFrom>.
        """
        if not station.strip():
            return {"found": False, "error": "station is empty"}
        try:
            start, end = resolve_window(hours, minutes, since, until)
            st = await resolve_station(api, station)
            if not isinstance(st, dict) or not st.get("id"):
                return {"found": False, "station": station.strip()}
            rows, truncated = await fetch_raw_messages(
                api, link_filter({"station_ids": st["id"],
                                  "aircraft": None if military == "all" else military}, False),
                max_pages=SCAN_PAGES, since=start, until=end,
            )
        except (AirframesError, WindowError) as e:
            return {"found": False, "error": str(e)}

        aircraft = aggregate_aircraft(rows, military_filter=military)
        result: dict[str, Any] = {
            "found": True,
            "station": {"id": st["id"], "ident": st.get("ident")},
            "window": window_out(start, end),
            "military": military,
            "messagesScanned": len(rows),
            "aircraftCount": len(aircraft),
            "aircraft": aircraft[: clamp(limit, 1, 200)],
        }
        _coverage_note(result, rows, truncated)
        return result

    @mcp.tool(annotations=READ_ONLY)
    async def station_summary(
        station: str,
        hours: int = 24,
        minutes: int | None = None,
        since: str | None = None,
        until: str | None = None,
        max_messages: int = 5000,
    ) -> dict[str, Any]:
        """Overview of a feeder station's activity over a period, in one compact answer:
        message totals, unique aircraft and flights, messages per hour, by frequency, label
        and link type, top airlines, busiest aircraft, military aircraft, signal levels and
        the furthest positions heard. Ideal for "how was my station today?".

        Args:
            station: Numeric station id or ident (e.g. "CRANAGE01").
            hours: Period to summarise (default 24, up to 168).
            minutes: Use minutes instead (e.g. 30).
            since / until: Explicit UTC window, e.g. since="00:00" for today so far.
            max_messages: Scan budget (500-10,000, default 5,000). Larger takes longer and
                uses more of the API rate limit.

        Busy stations hear thousands of messages a day. If "truncated" is true, the summary
        covers coveredFrom..to only; summarise the earlier part with until=<coveredFrom>.
        Link-level housekeeping (_d, Q0, SQ) is excluded.
        """
        if not station.strip():
            return {"found": False, "error": "station is empty"}
        try:
            start, end = resolve_window(hours, minutes, since, until)
            st = await resolve_station(api, station)
            if not isinstance(st, dict) or not st.get("id"):
                return {"found": False, "station": station.strip()}
            rows, truncated = await fetch_raw_messages(
                api, link_filter({"station_ids": st["id"]}, False),
                max_pages=clamp(max_messages, 500, 10000) // 100, since=start, until=end,
            )
        except (AirframesError, WindowError) as e:
            return {"found": False, "error": str(e)}

        result: dict[str, Any] = {
            "found": True,
            "station": {"id": st["id"], "ident": st.get("ident")},
            "window": window_out(start, end),
            **summarise_station_rows(rows),
        }
        _coverage_note(result, rows, truncated)
        return result
