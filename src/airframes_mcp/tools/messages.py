"""ACARS / VDL / HFDL message tools."""

from __future__ import annotations

import os

import re
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer

from airframes_mcp.client import AirframesClient, AirframesError
from airframes_mcp.decoder import attach_decoded
from airframes_mcp.positions import decode_position, report_time
from airframes_mcp.shaping import (
    clamp, clean_flight_number, flight_key, norm_tail, parse_flight_number, pick,
    real_flight_number,
)
from airframes_mcp.tools import READ_ONLY
from airframes_mcp.tools.airframes import resolve_airframe

MAX_TEXT = 600

MESSAGE_FIELDS = (
    "id", "timestamp", "tail", "flightNumber", "label", "text", "sourceType",
    "linkDirection", "frequency", "level", "latitude", "longitude", "altitude",
)


def summarise_message(raw: dict[str, Any]) -> dict[str, Any]:
    out = pick(raw, MESSAGE_FIELDS, nested=("station", "departingAirport", "destinationAirport"))
    fn = clean_flight_number(raw.get("flightNumber"))
    if fn:
        out["flightNumber"] = fn
    else:
        out.pop("flightNumber", None)
    pos = decode_position(raw.get("text"), raw.get("label"))
    if pos:
        at = report_time(pos, raw.get("timestamp"))
        if at:
            pos["reportedAt"] = at
        out["position"] = pos
    text = out.get("text")
    if isinstance(text, str) and len(text) > MAX_TEXT:
        out["text"] = text[:MAX_TEXT] + "…"
    flight = raw.get("flight")
    if isinstance(flight, dict) and flight.get("id"):
        out["flightId"] = flight["id"]
    elif isinstance(flight, (int, str)) and str(flight).isdigit():
        out["flightId"] = int(flight)
    return out


DUP_WINDOW_S = 120      # copies of a message with text
LABEL_WINDOW_S = 60     # same content re-sent on another label (e.g. RA uplink + H1 copy)
BODY_MIN = 80           # only long texts are compared across labels
BODY_SIG = 100          # characters of the normalised body end used as the signature
ACK_WINDOW_S = 3        # copies of a text-less message (acknowledgements)
PAGE_SIZE = 100         # API maximum per request
MAX_PAGES = 5           # per tool call; keeps keyless use well inside rate limits

# Link-level housekeeping that carries no content: hidden unless asked for.
LINK_LABELS = {"_d", "Q0", "SQ"}

# Some feeders prefix multi-block texts with "#" + a 3-character block id (e.g. #DFB, #M2B).
_BLOCK_PREFIX = re.compile(r"^#[A-Z0-9]{3}")


def _ts(value: Any) -> datetime | None:
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / (1000 if value > 1e11 else 1), timezone.utc)
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def _merge_key(m: dict[str, Any]) -> tuple[tuple, int]:
    """Key and time window used to decide whether two rows are copies of one message."""
    text = m.get("text")
    if isinstance(text, str) and text.strip():
        return ("text", m.get("label"), _BLOCK_PREFIX.sub("", text.strip()).strip()), DUP_WINDOW_S
    who = m.get("tail") or m.get("flightId") or m.get("flightNumber")
    return ("ack", who, m.get("label"), m.get("frequency"), m.get("linkDirection")), ACK_WINDOW_S


_MARKERS = re.compile(r"\s-\s?#[A-Z]\d")   # " - #T1" between blocks of a long uplink
_SPACE = re.compile(r"\s+")


def _body_key(m: dict[str, Any]) -> tuple | None:
    """Signature of a long message's content, ignoring its header line, multi-block
    markers (- #T1) and spacing, so a copy sent on another label still matches (#28)."""
    text = m.get("text")
    who = m.get("tail") or m.get("flightId")
    if not who or not isinstance(text, str):
        return None
    lines = text.strip().split("\n", 1)
    if len(lines) < 2:
        return None
    body = _SPACE.sub("", _MARKERS.sub("", lines[1].upper()))
    if len(body) < BODY_MIN:
        return None
    return ("body", who, body[-BODY_SIG:])


def dedupe(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge copies of the same message heard by several stations.

    Messages with text merge when label and text match (ignoring #XXX block prefixes)
    within DUP_WINDOW_S. Text-less messages merge on aircraft, label, frequency and
    direction within ACK_WINDOW_S. A long message re-sent on a different label for the
    same aircraft within LABEL_WINDOW_S (same body, different header) is merged too, and
    the entry lists both in labels. The merged entry lists every station in heardBy.
    """
    out: list[dict[str, Any]] = []
    seen: dict[tuple, dict[str, Any]] = {}
    bodies: dict[tuple, dict[str, Any]] = {}

    def close(prev: dict[str, Any] | None, t: datetime | None, window: int) -> bool:
        return bool(prev is not None and t and prev["_t"] and abs((prev["_t"] - t).total_seconds()) <= window)

    for m in messages:
        key, window = _merge_key(m)
        bkey = _body_key(m)
        t = _ts(m.get("timestamp"))
        prev = seen.get(key)
        if not close(prev, t, window) and bkey:
            other = bodies.get(bkey)
            if close(other, t, LABEL_WINDOW_S) and other.get("label") != m.get("label"):
                prev = other
                labels = other.setdefault("labels", [other.get("label")])
                if m.get("label") not in labels:
                    labels.append(m.get("label"))
        if close(prev, t, LABEL_WINDOW_S if "labels" in (prev or {}) else window):
            st = (m.get("station") or {}).get("ident")
            if st and st not in prev["heardBy"]:
                prev["heardBy"].append(st)
            if not prev.get("flightNumber") and m.get("flightNumber"):
                prev["flightNumber"] = m["flightNumber"]
            continue
        entry = dict(m)
        station = entry.pop("station", None) or {}
        entry["heardBy"] = [station["ident"]] if station.get("ident") else []
        entry["_t"] = t
        seen[key] = entry
        if bkey:
            bodies[bkey] = entry
        out.append(entry)
    fill_flight_numbers(out)
    for e in out:
        e.pop("_t", None)
    return out


# Flight numbers written in the text (#27): "/FI AA0103" (AGM free text) and United's
# dangerous-goods summaries "UA1158/01 KLAX PHNL" (number/day, origin, destination).
_FN_TEXT = (
    re.compile(r"/FI\s?([A-Z0-9]{2}\d{1,4}[A-Z]?)\b"),
    re.compile(r"^\s*([A-Z0-9]{2}\d{1,4}[A-Z]?)/\d{2}\s+[A-Z]{4}\s+[A-Z]{4}\b", re.M),
)


def fill_flight_numbers(msgs: list[dict[str, Any]]) -> None:
    """Give messages without a flightNumber one, where it can be known (#27): first from
    other messages of the same flight (flightId) in the same results, then from a flight
    number written in the text. Sets flightNumberFrom to "same flight" or "text"."""
    by_flight: dict[Any, str] = {}
    for m in msgs:
        fn = m.get("flightNumber")
        if fn and m.get("flightId") and real_flight_number(fn):
            by_flight.setdefault(m["flightId"], fn)
    for m in msgs:
        if m.get("flightNumber"):
            continue
        fn = by_flight.get(m.get("flightId"))
        if fn:
            m["flightNumber"], m["flightNumberFrom"] = fn, "same flight"
            continue
        text = m.get("text")
        if isinstance(text, str):
            for pat in _FN_TEXT:
                hit = pat.search(text.upper())
                if hit and clean_flight_number(hit.group(1)):
                    m["flightNumber"], m["flightNumberFrom"] = clean_flight_number(hit.group(1)), "text"
                    break


class WindowError(ValueError):
    pass


def _parse_time(value: str, now: datetime) -> datetime:
    """Parse '2026-12-01', '2026-12-01T06:00', '2026-12-01 06:00Z' or '06:00' (today, UTC)."""
    v = value.strip().replace(" ", "T")
    if re.fullmatch(r"\d{1,2}:\d{2}", v):
        h, m = (int(x) for x in v.split(":"))
        return now.replace(hour=h, minute=m, second=0, microsecond=0)
    try:
        dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError as e:
        raise WindowError(f"Couldn't read time '{value}'. Use e.g. 2026-12-01T06:00 or 06:00 (UTC).") from e
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def resolve_window(
    hours: float | None = None, minutes: int | None = None,
    since: str | None = None, until: str | None = None, default_hours: float = 24,
) -> tuple[datetime, datetime | None]:
    """Work out (since, until) in UTC. since/until win; then minutes; then hours. Max 7 days."""
    now = datetime.now(timezone.utc)
    end = _parse_time(until, now) if until else None
    if since:
        start = _parse_time(since, now)
    elif minutes:
        start = (end or now) - timedelta(minutes=max(1, int(minutes)))
    else:
        start = (end or now) - timedelta(hours=max(1 / 60, float(hours or default_hours)))
    if end and end <= start:
        raise WindowError("'until' must be after 'since'.")
    if (end or now) - start > timedelta(days=7):
        raise WindowError("Windows are limited to 7 days.")
    return start, end


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def window_out(start: datetime, end: datetime | None) -> dict[str, str]:
    return {"from": _iso(start), "to": _iso(end) if end else "now"}


def _page_cap() -> int | None:
    """AIRFRAMES_MAX_PAGES caps pages per fetch (the public demo uses it to bound load)."""
    try:
        cap = int(os.environ.get("AIRFRAMES_MAX_PAGES", "") or 0)
    except ValueError:
        return None
    return cap if cap > 0 else None


async def fetch_raw_messages(
    api: AirframesClient, params: dict[str, Any], hours: float | None = None,
    max_pages: int = MAX_PAGES, stop: Any = None,
    since: datetime | None = None, until: datetime | None = None,
) -> tuple[list[dict[str, Any]], bool]:
    """Page backwards through /v1/messages. Returns (raw rows, truncated?).

    The window is since..until (datetimes), or the last `hours`. `stop(rows)` may
    return True to end paging early (e.g. enough merged messages).
    """
    if since is None:
        since = datetime.now(timezone.utc) - timedelta(hours=hours or 24)
    base = {**params, "since": _iso(since), "until": _iso(until) if until else None,
            "limit": PAGE_SIZE}
    rows: list[dict[str, Any]] = []
    before_id = None
    cap = _page_cap()
    for _ in range(min(max_pages, cap) if cap else max_pages):
        page = await api.get("/v1/messages", {**base, "before_id": before_id})
        page = [m for m in (page or []) if isinstance(m, dict)]
        rows.extend(page)
        if len(page) < PAGE_SIZE or (stop and stop(rows)):
            return rows, False
        ids = [m["id"] for m in page if isinstance(m.get("id"), int)]
        if not ids:
            return rows, False
        before_id = min(ids)
    return rows, True


def link_filter(params: dict[str, Any], include_link_messages: bool) -> dict[str, Any]:
    """Ask the API to drop link-level housekeeping, so each page holds more real messages."""
    if include_link_messages or params.get("labels"):
        return params
    return {**params, "exclude_labels": ",".join(sorted(LINK_LABELS))}


async def fetch_messages(
    api: AirframesClient, params: dict[str, Any], limit: int, hours: float | None = None,
    include_link_messages: bool = False,
    since: datetime | None = None, until: datetime | None = None,
) -> list[dict[str, Any]]:
    """Fetch, summarise and merge messages; page until `limit` merged messages or the window ends."""
    def visible(rows):
        msgs = [summarise_message(m) for m in rows]
        if not include_link_messages:
            msgs = [m for m in msgs if m.get("label") not in LINK_LABELS]
        return dedupe(msgs)

    rows, _ = await fetch_raw_messages(
        api, link_filter(params, include_link_messages), hours,
        stop=lambda r: len(visible(r)) > limit, since=since, until=until)
    return visible(rows)[:limit]


def register(mcp: MCPServer, api: AirframesClient) -> None:
    @mcp.tool(annotations=READ_ONLY)
    async def recent_messages(
        identifier: str,
        hours: int = 24,
        limit: int = 20,
        text: str | None = None,
        labels: str | None = None,
        kind: Literal["auto", "tail", "icao"] = "auto",
        include_link_messages: bool = False,
        decode: bool = False,
    ) -> dict[str, Any]:
        """Look up the latest ACARS/VDL/HFDL messages Airframes has received from or to an aircraft.

        Args:
            identifier: Registration/tail (e.g. "C-FIUW") or ICAO hex address (e.g. "C0173F").
            hours: How far back to look (1-168, default 24).
            limit: Maximum messages to return (1-100, default 20). Newest first.
            text: Only messages whose text contains this (case-insensitive).
            labels: Comma-separated ACARS labels to include, e.g. "H1,5Z".
            kind: "tail", "icao" or "auto" (default), as for find_airframe.
            include_link_messages: Include link-level housekeeping (_d, Q0, SQ). Default off.
            decode: Add a "decoded" block (description and labelled fields, e.g. a position
                report's position, altitude, wind and fuel) to each message the ACARS
                decoder understands. Default off.

        Copies of the same message heard by several feeder stations are merged into one
        (and a long message re-sent on another label is shown once, with labels listing both),
        with heardBy listing the stations. Each message includes a flightId when Airframes
        linked it to a flight; pass that to get_flight or flight_messages for more detail.
        """
        if not identifier.strip():
            return {"found": False, "error": "identifier is empty"}
        try:
            airframe, _, order = await resolve_airframe(api, identifier, kind)
            if airframe is None:
                return {"found": False, "searched": order, "identifier": identifier.strip(),
                        "note": "Aircraft not in the Airframes database."}
            msgs = await fetch_messages(
                api,
                {"airframe_ids": airframe.get("id"), "text": text, "labels": labels},
                limit=clamp(limit, 1, 100),
                hours=clamp(hours, 1, 168),
                include_link_messages=include_link_messages,
            )
        except AirframesError as e:
            return {"found": False, "error": str(e)}

        out = {
            "found": True,
            "aircraft": {"tail": airframe.get("tail"), "icao": airframe.get("icao"),
                         "type": airframe.get("icaoType")},
            "hours": clamp(hours, 1, 168),
            "count": len(msgs),
            "messages": msgs,
        }
        if decode:
            note = await attach_decoded(msgs)
            if note:
                out["decodeNote"] = note
        return out


    @mcp.tool(annotations=READ_ONLY)
    async def search_messages(
        text: str | None = None,
        labels: str | None = None,
        station: str | None = None,
        aircraft: str | None = None,
        airline: str | None = None,
        military: Literal["all", "military", "civil"] = "all",
        hours: int = 24,
        minutes: int | None = None,
        since: str | None = None,
        until: str | None = None,
        limit: int = 20,
        group_by_flight: bool = False,
        include_link_messages: bool = False,
        exclude_labels: str | None = None,
        exclude_text: str | None = None,
    ) -> dict[str, Any]:
        """Search Airframes messages by keyword and/or ACARS label, across the whole network
        or narrowed to a station, aircraft or airline. E.g. every message mentioning "PAX"
        today, all "MEDICAL" mentions in the last 6 hours, or label 5Z from British Airways.

        Args:
            text: Word or phrase to find in the message text (case-insensitive).
            labels: Comma-separated ACARS labels, e.g. "H1,5Z". Need text or labels (or both).
            station: Only messages heard by this station (id or ident, e.g. "CRANAGE01").
            aircraft: Only this aircraft (registration or ICAO hex).
            airline: Only this airline's flights (IATA "BA" or ICAO "BAW").
            military: "military", "civil" or "all" (default).
            hours / minutes / since / until: Time window (default last 24 hours; since/until
                in UTC, e.g. "06:00" or "2026-12-01T06:00").
            limit: Maximum results (1-100, default 20): messages, or flights when grouped.
            group_by_flight: Return one entry per flight with its match count and up to
                3 matching messages, instead of a flat list.
            include_link_messages: Include link-level housekeeping (_d, Q0, SQ). Default off.
            exclude_labels: Comma-separated labels to drop, e.g. "C1" (dangerous-goods
                summaries that mention "MEDICAL USE").
            exclude_text: Comma-separated phrases; messages containing any are dropped,
                e.g. "MEDICAL USE,TEST MSG".

        Copies heard by several stations are merged (heardBy lists them), and a long
        message re-sent on another label is shown once with both in labels. A missing
        flightNumber is filled from the same flight or the text (flightNumberFrom says which).
        """
        if not (text and text.strip()) and not (labels and labels.strip()):
            return {"found": False, "error": "Give a text to search for, labels, or both."}
        n = clamp(limit, 1, 100)
        try:
            start, end = resolve_window(hours, minutes, since, until)
            params: dict[str, Any] = {"text": (text or "").strip() or None, "labels": labels,
                                      "aircraft": None if military == "all" else military}
            filters: dict[str, Any] = {}
            if station:
                from airframes_mcp.tools.stations import resolve_station
                st = await resolve_station(api, station)
                if not isinstance(st, dict) or not st.get("id"):
                    return {"found": False, "error": f"Station '{station}' not found."}
                params["station_ids"] = st["id"]
                filters["station"] = st.get("ident")
            if aircraft:
                af, _, _ = await resolve_airframe(api, aircraft)
                if not af:
                    return {"found": False, "error": f"Aircraft '{aircraft}' not in the Airframes database."}
                params["airframe_ids"] = af.get("id")
                filters["aircraft"] = af.get("tail") or af.get("icao")
            codes: set[str] = set()
            if airline:
                from airframes_mcp.tools.flights import airline_codes
                codes = await airline_codes(api, airline.strip().upper())
                filters["airline"] = sorted(codes)

            drop = excluder(exclude_text)

            def wanted(rows):
                msgs = [summarise_message(m) for m in rows if not drop(m)]
                if not include_link_messages:
                    msgs = [m for m in msgs if m.get("label") not in LINK_LABELS]
                if codes:
                    msgs = [m for m in msgs if _airline_of(m.get("flightNumber")) in codes]
                return dedupe(msgs)

            def enough(rows):
                found = wanted(rows)
                return len(group_by_flight_fn(found) if group_by_flight else found) > n

            rows, truncated = await fetch_raw_messages(
                api, with_exclusions(link_filter(params, include_link_messages), exclude_labels),
                max_pages=SEARCH_PAGES, stop=enough, since=start, until=end)
        except (AirframesError, WindowError) as e:
            return {"found": False, "error": str(e)}

        msgs = wanted(rows)
        result: dict[str, Any] = {
            "found": bool(msgs),
            "query": {k: v for k, v in {"text": text, "labels": labels, "military": military
                      if military != "all" else None, "excludeLabels": exclude_labels,
                      "excludeText": exclude_text, **filters}.items() if v},
            "window": window_out(start, end),
        }
        if group_by_flight:
            groups = group_by_flight_fn(msgs)
            result.update(flightCount=len(groups[:n]), flights=groups[:n])
        else:
            result.update(count=len(msgs[:n]), messages=msgs[:n])
        if truncated and len(msgs) < n:
            result["truncated"] = True
            result["note"] = ("Searched the most recent 1,000 matching rows only. Narrow the "
                              "window (since/until) or add a station/aircraft to reach further back.")
        return result


SEARCH_PAGES = 10   # network-wide searches: up to 1,000 rows per call


def group_by_flight_fn(msgs: list[dict[str, Any]], per_flight: int = 3) -> list[dict[str, Any]]:
    """One entry per flight, newest first.

    Messages are grouped by aircraft + flight number, so planned/final copies that the
    API files under different flight ids (or none) still land in one group. Without a
    real flight number, the flight id is used, then the aircraft alone.
    """
    groups: dict[Any, dict[str, Any]] = {}
    for m in msgs:
        tail = norm_tail(m.get("tail"))
        fn = real_flight_number(m.get("flightNumber"))
        if fn:
            # Same aircraft + same flight number, whether written IATA (BA117) or ICAO (BAW117).
            p = parse_flight_number(fn)
            key: Any = ("fn", tail, f"{p[1]}{p[2]}") if tail and p else ("fn", None, flight_key(fn))
        elif m.get("flightId"):
            key = ("id", m["flightId"])
        else:
            key = ("tail", tail or m.get("id"))
        g = groups.get(key)
        if g is None:
            g = groups[key] = {k: m.get(k) for k in ("flightNumber", "tail") if m.get(k)}
            g.update(flightIds=[], matches=0, lastAt=m.get("timestamp"), firstAt=m.get("timestamp"),
                     messages=[])
        fid = m.get("flightId")
        if fid and fid not in g["flightIds"]:
            g["flightIds"].append(fid)
        g["matches"] += 1
        g["firstAt"] = m.get("timestamp") or g["firstAt"]
        if len(g["messages"]) < per_flight:
            g["messages"].append({k: v for k, v in m.items() if k not in ("flightNumber", "tail")})
    out = []
    for g in groups.values():
        if not g["flightIds"]:
            g.pop("flightIds")
        elif len(g["flightIds"]) == 1:
            g["flightId"] = g.pop("flightIds")[0]
        out.append(g)
    return out

_AIRLINE_PREFIX = re.compile(r"^([A-Z]{3}|[A-Z0-9]{2})\d")


def _airline_of(flight_number: Any) -> str | None:
    m = _AIRLINE_PREFIX.match(str(flight_number or ""))
    return m.group(1) if m else None


def with_exclusions(params: dict[str, Any], exclude_labels: str | None) -> dict[str, Any]:
    """Add user exclude_labels to any link-level exclusions already set."""
    extra = [x.strip() for x in (exclude_labels or "").split(",") if x.strip()]
    if not extra:
        return params
    current = [x for x in str(params.get("exclude_labels") or "").split(",") if x]
    return {**params, "exclude_labels": ",".join(sorted(set(current + extra)))}


def excluder(exclude_text: str | None):
    """Return a predicate: True for raw messages whose text contains an excluded phrase."""
    phrases = [p.strip().upper() for p in (exclude_text or "").split(",") if p.strip()]
    if not phrases:
        return lambda m: False
    return lambda m: any(p in str(m.get("text") or "").upper() for p in phrases)
