"""Flight tools."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from mcp.server.mcpserver import MCPServer

from airframes_mcp.client import AirframesClient, AirframesError
from airframes_mcp.decoder import attach_decoded
from airframes_mcp.shaping import clamp, parse_flight_number, pick
from airframes_mcp.tools import READ_ONLY
from airframes_mcp.positions import decode_position, report_time
from airframes_mcp.routes import ICAO_RE, route_from_events, route_from_texts
from airframes_mcp.tools.airframes import resolve_airframe
from airframes_mcp.tools.messages import fetch_messages, fetch_raw_messages, link_filter

FLIGHT_FIELDS = (
    "id", "flight", "flightIcao", "flightIata", "status", "phase", "phaseAt",
    "departureTimeScheduled", "departureTimeEstimated", "departureTimeActual",
    "departureGateScheduled", "departureGateActual",
    "arrivalTimeScheduled", "arrivalTimeEstimated", "arrivalTimeActual",
    "arrivalGateScheduled", "arrivalGateActual",
    "latitude", "longitude", "altitude", "track", "groundSpeed",
    "messagesCount", "lastSource", "createdAt", "updatedAt",
)

MAX_EVENTS = 15


STALE_MINUTES = 15


def _when(value: Any) -> datetime | None:
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / (1000 if value > 1e11 else 1), timezone.utc)
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def _age(out: dict[str, Any], name: str, at: datetime | None, now: datetime) -> None:
    """Add <name>At (ISO), <name>AgeMinutes and, when old, <name>Stale."""
    if at is None:
        return
    mins = max(0, round((now - at).total_seconds() / 60))
    out[f"{name}At"] = at.isoformat(timespec="seconds").replace("+00:00", "Z")
    out[f"{name}AgeMinutes"] = mins
    if mins > STALE_MINUTES:
        out[f"{name}Stale"] = True


def summarise_flight(raw: dict[str, Any]) -> dict[str, Any]:
    out = pick(raw, FLIGHT_FIELDS, nested=("airframe", "airline", "departingAirport", "destinationAirport"))
    now = datetime.now(timezone.utc)
    # Position time: the newest recorded position (the flight record itself has none).
    positions = [p for p in raw.get("positions") or [] if isinstance(p, dict) and _when(p.get("createdAt"))]
    if positions:
        newest = max(positions, key=lambda p: _when(p["createdAt"]))
        _age(out, "position", _when(newest["createdAt"]), now)
        out["positionsRecorded"] = len(positions)
    elif out.get("latitude") is not None:
        out["positionNote"] = ("The API gives no time for this position; it may be older than "
                               "updatedAt suggests.")
    if out.get("groundSpeed") is not None:
        _age(out, "groundSpeed", _when(raw.get("groundSpeedAt")), now)
    events = [e for e in (raw.get("events") or []) if isinstance(e, dict)]
    if events:
        events.sort(key=lambda e: str(e.get("eventAt") or e.get("createdAt") or ""), reverse=True)
        out["events"] = [
            pick(e, ("eventAt", "code", "title", "summary", "category", "details"))
            for e in events[:MAX_EVENTS]
        ]
    return out




def _norm(value: Any) -> tuple[str, int, str] | None:
    return parse_flight_number(str(value)) if value else None


async def airline_codes(api: AirframesClient, code: str) -> set[str]:
    """Return the airline's IATA and ICAO codes (best effort; falls back to the code given)."""
    codes = {code}
    try:
        if len(code) == 3 and code.isalpha():
            found = await api.get(f"/v1/airlines/icao/{code}")
            if isinstance(found, dict) and found.get("iata"):
                codes.add(found["iata"].upper())
        elif len(code) == 2:
            found = await api.get(f"/v1/airlines/iata/{code}")
            for a in found if isinstance(found, list) else []:
                if isinstance(a, dict) and a.get("icao") and a.get("active", True) is not False:
                    codes.add(a["icao"].upper())
    except AirframesError:
        pass
    return codes


# ACARS flight numbers that still use a merged airline's old prefix (#32): Delta flights
# often appear as NW (Northwest). Searching DL2312 also tries NW2312, and vice versa.
LEGACY_PREFIXES: dict[str, set[str]] = {"DL": {"NW"}, "DAL": {"NWA"}, "NW": {"DL"}, "NWA": {"DAL"}}


def with_legacy(codes: set[str]) -> set[str]:
    out = set(codes)
    for c in codes:
        out |= LEGACY_PREFIXES.get(c, set())
    return out


def callsign_variants(codes: set[str], number: int, suffix: str) -> list[str]:
    """Text forms to search for: WJA2, WS2, and ACARS-style zero-padded WS0002."""
    forms = {f"{c}{number}{suffix}" for c in codes}
    forms |= {f"{c}{number:04d}{suffix}" for c in codes if len(c) == 2 and number < 1000 and len(suffix) < 2}
    return sorted(forms, key=lambda f: (-len(f), f))


def flight_matches(candidate_fields: list[Any], codes: set[str], number: int, suffix: str) -> bool:
    for f in candidate_fields:
        p = _norm(f)
        if p and p[0] in codes and p[1] == number and (not suffix or p[2] == suffix):
            return True
    return False


async def fill_route(api: AirframesClient, raw: dict[str, Any], out: dict[str, Any],
                     hints: dict[str, Any] | None = None) -> None:
    """Fill departingAirport / destinationAirport when the flight record lacks them (#15):
    first from the flight's events, then from the live flight list (hints, #33), then from
    its message text. Notes the source, and any change of arrival airport seen in the
    events (a diversion or re-plan)."""
    have_dep, have_arr = bool(out.get("departingAirport")), bool(out.get("destinationAirport"))
    ev = route_from_events(raw.get("events"))
    if ev.get("arrivalChanges"):
        out["arrivalChanges"] = ev["arrivalChanges"]
    sources: dict[str, str] = {}
    if not have_dep and ev.get("departure"):
        out["departingAirport"] = ev["departure"]
        sources["departingAirport"] = "flight events"
    if not have_arr and ev.get("arrival"):
        out["destinationAirport"] = ev["arrival"]
        sources["destinationAirport"] = "flight events"
    for key, hint in (("departingAirport", "departure"), ("destinationAirport", "arrival")):
        value = (hints or {}).get(hint)
        if not out.get(key) and isinstance(value, str) and ICAO_RE.match(value.strip().upper()):
            out[key] = value.strip().upper()
            sources[key] = "live flight list"
    if not (out.get("departingAirport") and out.get("destinationAirport")) and raw.get("id"):
        created = _when(raw.get("createdAt")) or datetime.now(timezone.utc) - timedelta(hours=12)
        af = raw.get("airframe") if isinstance(raw.get("airframe"), dict) else {}
        rows: list[dict[str, Any]] = []
        try:
            got, _ = await fetch_raw_messages(api, {"flight_id": raw["id"]},
                                              since=created - timedelta(hours=1), max_pages=3)
            rows += got
            if af.get("id"):   # flight-plan uplinks are often not linked to the flight
                got, _ = await fetch_raw_messages(api, {"airframe_ids": af["id"], "text": ":AA:"},
                                                  since=created - timedelta(hours=2), max_pages=1)
                rows += got
        except AirframesError:
            pass
        numbers = [raw.get("flight"), raw.get("flightIata"), raw.get("flightIcao"),
                   *{m.get("flightNumber") for m in rows if m.get("flightNumber")}]
        txt = route_from_texts(rows, numbers, [af.get("tail")])
        basis = f"message text ({txt.get('basis')}, {txt.get('seen')} message(s))"
        if not out.get("departingAirport") and txt.get("departure"):
            out["departingAirport"] = txt["departure"]
            sources["departingAirport"] = basis
        if not out.get("destinationAirport") and txt.get("arrival"):
            out["destinationAirport"] = txt["arrival"]
            sources["destinationAirport"] = basis
    if sources:
        out["routeSource"] = sources


MAX_TRACK_POINTS = 150


def build_track(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Positions decoded from messages (or given by the API), oldest first, one per report."""
    points: dict[tuple, dict[str, Any]] = {}
    for m in rows:
        pos = decode_position(m.get("text"), m.get("label"))
        if pos:
            at = report_time(pos, m.get("timestamp")) or m.get("timestamp")
        elif isinstance(m.get("latitude"), (int, float)) and isinstance(m.get("longitude"), (int, float)) \
                and (m["latitude"] or m["longitude"]):
            pos = {"format": "api", "lat": round(m["latitude"], 4), "lon": round(m["longitude"], 4)}
            if isinstance(m.get("altitude"), (int, float)):
                pos["altitudeFt"] = int(m["altitude"])
            at = m.get("timestamp")
        else:
            continue
        key = (round(pos["lat"], 2), round(pos["lon"], 2), str(at)[:16])
        point = points.get(key)
        if point is None:
            point = points[key] = {"at": at, **{k: v for k, v in pos.items() if k != "time"},
                                   "label": m.get("label"), "heardBy": 0}
        point["heardBy"] += 1
    track = sorted(points.values(), key=lambda p: str(p["at"]))
    if len(track) > MAX_TRACK_POINTS:   # thin evenly, keeping first and last
        step = (len(track) - 1) / (MAX_TRACK_POINTS - 1)
        track = [track[round(i * step)] for i in range(MAX_TRACK_POINTS)]
    return track


def _flight_id(flight_id: int | str) -> str | None:
    s = str(flight_id).strip()
    return s if s.isdigit() else None


def register(mcp: MCPServer, api: AirframesClient) -> None:
    @mcp.tool(annotations=READ_ONLY)
    async def find_flight(flight_number: str, messages: int = 5) -> dict[str, Any]:
        """Find a flight by its flight number, as seen on Flightradar24 or a departures
        board, and return the aircraft, route, status, latest position and latest messages
        in one step.

        Args:
            flight_number: Any common form: IATA ("WS2", "BA173"), ICAO callsign ("WJA2",
                "BAW173A"), ACARS style ("WS0002") or alphanumeric ATC callsigns ("U245WE",
                "EZY45WE"). Spaces are ignored.
            messages: How many of the flight's latest messages to include (0-20, default 5).

        Matches current and recent flights only. It checks Airframes' live, active and
        recent flight lists, then searches the last 12 hours of messages for the callsign
        (including ACARS forms such as WS0002, and old prefixes such as NW for Delta).
        For older flights, use the aircraft's registration with recent_messages.
        """
        parsed = parse_flight_number(flight_number)
        if not parsed:
            return {"found": False, "error": f"'{flight_number}' doesn't look like a flight number "
                                             "(expected e.g. WS2, WJA2 or WS0002)"}
        code, number, suffix = parsed
        codes = with_legacy(await airline_codes(api, code))
        tried: list[dict[str, Any]] = []
        candidates: list[dict[str, Any]] = []

        # 1. Live entity cache: every live flight with callsign, tail and position.
        try:
            live = await api.get("/v1/flights/live", {"limit": 15000})
            hits = [f for f in (live or []) if isinstance(f, dict) and flight_matches(
                [f.get("flightIata"), f.get("flightIcao"), f.get("flightRaw")], codes, number, suffix)]
            tried.append({"source": "live", "ok": True, "matches": len(hits)})
            for f in hits:
                pos = f.get("position") or {}
                candidates.append({k: v for k, v in {
                    "flightId": int(f["dbId"]) if str(f.get("dbId") or "").isdigit() else None,
                    "callsign": f.get("flightIcao") or f.get("flightRaw"), "flightIata": f.get("flightIata"),
                    "tail": f.get("tail"), "icao": f.get("hex"), "from": f.get("departure"),
                    "to": f.get("arrival"), "status": f.get("status"), "lastSource": f.get("source"),
                    "lastSeen": f.get("lastSeenAt"), "type": f.get("aircraftType"),
                    "airline": f.get("airline") or f.get("airlineIcao"), "phase": f.get("phase"),
                    "military": f.get("military"), "messagesCount": f.get("messagesCount"),
                    "position": {k: pos.get(k) for k in ("lat", "lon", "alt", "speed", "track")
                                 if pos.get(k) is not None} or None,
                }.items() if v is not None})
        except AirframesError as e:
            tried.append({"source": "live", "ok": False, "error": str(e)})

        # 2. Active flights, then 3. recent flights from the database.
        if not candidates:
            for source, path, params in (("active", "/v1/flights/active", None),
                                         ("recent", "/v1/flights", {"limit": 500})):
                try:
                    rows = await api.get(path, params)
                except AirframesError as e:
                    tried.append({"source": source, "ok": False, "error": str(e)})
                    continue
                hits = [f for f in (rows or []) if isinstance(f, dict) and flight_matches(
                    [f.get("flight"), f.get("flightIata"), f.get("flightIcao")], codes, number, suffix)]
                tried.append({"source": source, "ok": True, "matches": len(hits)})
                candidates += [{"flightId": f.get("id"), **summarise_flight(f)} for f in hits]
                if candidates:
                    break

        # 4. Fallback: many messages carry the callsign in their text (e.g. "POS02 WJA2/...").
        #    Search recent messages for it, then confirm on the structured flight number.
        if not candidates:
            seen_ids: set[int] = set()
            for callsign in callsign_variants(codes, number, suffix):
                try:
                    rows, _ = await fetch_raw_messages(api, {"text": callsign}, hours=12, max_pages=2)
                except AirframesError as e:
                    tried.append({"source": f"messages:{callsign}", "ok": False, "error": str(e)})
                    continue
                hits = 0
                for m in rows:
                    flight = m.get("flight") if isinstance(m.get("flight"), dict) else {}
                    fields = [m.get("flightNumber"), flight.get("flight"), flight.get("flightIcao"),
                              flight.get("flightIata")]
                    fid = flight.get("id")
                    if not fid or fid in seen_ids or not flight_matches(fields, codes, number, suffix):
                        continue
                    seen_ids.add(fid)
                    hits += 1
                    af = m.get("airframe") if isinstance(m.get("airframe"), dict) else {}
                    candidates.append({"flightId": fid, "callsign": flight.get("flightIcao") or flight.get("flight"),
                                       "tail": m.get("tail") or af.get("tail"), "icao": af.get("icao"),
                                       "lastMessageAt": m.get("timestamp")})
                tried.append({"source": f"messages:{callsign}", "ok": True, "matches": hits})
                if candidates:
                    break

        if not candidates and not any(t["ok"] for t in tried):
            # Every lookup failed (e.g. no API key), so we can't say the flight wasn't there.
            return {"found": False, "flight_number": flight_number, "error": tried[0]["error"]}
        if not candidates:
            return {"found": False, "flight_number": flight_number, "airlineCodes": sorted(codes),
                    "sourcesTried": tried,
                    "note": "No current or recent flight matched. If you know the aircraft "
                            "registration, recent_messages finds it directly."}

        # Enrich the best match with full flight detail and its latest messages.
        best = candidates[0]
        fid = best.get("flightId")
        detail = None
        if fid:
            try:
                raw = await api.get(f"/v1/flights/{fid}")
                if isinstance(raw, dict):
                    detail = summarise_flight(raw)
                    await fill_route(api, raw, detail,
                                     {"departure": best.get("from"), "arrival": best.get("to")})
            except AirframesError:
                pass
        latest: list[dict[str, Any]] = []
        n = clamp(messages, 0, 20)
        if fid and n:
            try:
                latest = await fetch_messages(api, {"flight_id": fid}, limit=n, hours=24)
            except AirframesError:
                pass
        result: dict[str, Any] = {
            "found": True,
            "flight_number": flight_number,
            "source": next(t["source"].split(":")[0] for t in tried if t.get("matches")),
            "flight": {**best, **(detail or {})},
            "latestMessages": latest,
        }
        if len(candidates) > 1:
            result["otherMatches"] = candidates[1:6]
        return result

    @mcp.tool(annotations=READ_ONLY)
    async def flight_track(
        flight_id: int | None = None,
        aircraft: str | None = None,
        hours: int = 12,
    ) -> dict[str, Any]:
        """Trace where a flight or aircraft has been, from the position reports in its messages:
        ARINC POS reports, KLM-style POS, label 16, FST flight status, CPDLC/ADS-C logons,
        label 83 and label 1L. Each point has time, lat/lon, altitude where reported,
        waypoints, and the decoded format. Oldest first. Use this for "where has it been?"
        or "show its route so far".

        Args:
            flight_id: Airframes flight id (from find_flight, recent_messages...).
            aircraft: Or a registration / ICAO hex, for all its flights in the window.
            hours: How far back to look (1-48, default 12).

        Only formats with confirmed layouts are decoded, so aircraft that report positions
        in other formats (or only via ADS-B) may have few or no points.
        """
        if not flight_id and not (aircraft and aircraft.strip()):
            return {"found": False, "error": "Give a flight_id or an aircraft."}
        params: dict[str, Any] = {}
        scope: dict[str, Any] = {}
        try:
            if flight_id:
                fid = _flight_id(flight_id)
                if fid is None:
                    return {"found": False, "error": "flight_id must be a number"}
                params["flight_id"] = fid
                scope["flightId"] = int(fid)
            else:
                af, _, _ = await resolve_airframe(api, aircraft)
                if not af:
                    return {"found": False, "error": f"Aircraft '{aircraft}' not in the Airframes database."}
                params["airframe_ids"] = af.get("id")
                scope.update(tail=af.get("tail"), icao=af.get("icao"), type=af.get("icaoType"))
            rows, truncated = await fetch_raw_messages(
                api, link_filter(params, False), hours=clamp(hours, 1, 48), max_pages=20)
        except AirframesError as e:
            return {"found": False, "error": str(e)}
        track = build_track(rows)
        result: dict[str, Any] = {
            "found": bool(track), **scope, "hours": clamp(hours, 1, 48),
            "messagesScanned": len(rows), "points": len(track),
        }
        if track:
            result["first"] = track[0]
            result["last"] = track[-1]
            result["track"] = track
            formats: dict[str, int] = {}
            for p in track:
                formats[p["format"]] = formats.get(p["format"], 0) + 1
            result["byFormat"] = formats
        else:
            result["note"] = ("No decodable position reports in these messages. The aircraft may "
                              "report positions in a format not yet supported, or only via ADS-B.")
        if truncated:
            result["note"] = "Only the most recent 2,000 messages were scanned; older points may be missing."
        return result

    @mcp.tool(annotations=READ_ONLY)
    async def get_flight(flight_id: int) -> dict[str, Any]:
        """Get the details of one flight on Airframes.io: callsign, aircraft, airline, route,
        scheduled/estimated/actual times, gates, phase, last known position and recent events.

        When the flight record has no origin or destination, they are filled from the
        flight's events or message text, and routeSource says where each came from (message
        text is a best guess). arrivalChanges lists any change of destination seen during
        the flight, e.g. a diversion.

        positionAt / groundSpeedAt say when the position and speed were reported, with
        their age in minutes; "...Stale": true means older than 15 minutes (common over
        oceans), so don't base arrival estimates on them.

        Args:
            flight_id: Numeric Airframes flight id (shown as flightId in recent_messages results).
        """
        fid = _flight_id(flight_id)
        if fid is None:
            return {"found": False, "error": "flight_id must be a number"}
        try:
            raw = await api.get(f"/v1/flights/{fid}")
        except AirframesError as e:
            return {"found": False, "error": str(e)}
        if not isinstance(raw, dict):
            return {"found": False, "flight_id": int(fid)}
        out = summarise_flight(raw)
        await fill_route(api, raw, out)
        return {"found": True, "flight": out}

    @mcp.tool(annotations=READ_ONLY)
    async def flight_messages(
        flight_id: int, limit: int = 30, hours: int = 24, text: str | None = None,
        labels: str | None = None, include_link_messages: bool = False, decode: bool = False,
    ) -> dict[str, Any]:
        """Read the ACARS/VDL/HFDL messages Airframes received for one flight, newest first.
        Copies heard by several stations are merged, with heardBy listing the stations.

        Args:
            flight_id: Numeric Airframes flight id (from recent_messages or get_flight).
            limit: Maximum messages to return (1-100, default 30).
            hours: How far back to look (1-168, default 24).
            text: Only messages whose text contains this (case-insensitive).
            labels: Comma-separated ACARS labels to include, e.g. "H1,5Z".
            include_link_messages: Include link-level housekeeping (_d, Q0, SQ). Default off.
            decode: Add a "decoded" block (description and labelled fields) to each message
                the ACARS decoder understands, e.g. position, progress and flight-plan
                reports. Default off.
        """
        fid = _flight_id(flight_id)
        if fid is None:
            return {"found": False, "error": "flight_id must be a number"}
        try:
            msgs = await fetch_messages(
                api, {"flight_id": fid, "text": text, "labels": labels},
                limit=clamp(limit, 1, 100), hours=clamp(hours, 1, 168),
                include_link_messages=include_link_messages,
            )
        except AirframesError as e:
            return {"found": False, "error": str(e)}
        out = {"found": True, "flight_id": int(fid), "count": len(msgs), "messages": msgs}
        if decode:
            note = await attach_decoded(msgs)
            if note:
                out["decodeNote"] = note
        return out
