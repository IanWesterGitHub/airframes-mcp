"""ACARS / VDL / HFDL message tools."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer

from airframes_mcp.client import AirframesClient, AirframesError
from airframes_mcp.shaping import clamp, pick
from airframes_mcp.tools import READ_ONLY
from airframes_mcp.tools.airframes import resolve_airframe

MAX_TEXT = 600

MESSAGE_FIELDS = (
    "id", "timestamp", "tail", "flightNumber", "label", "text", "sourceType",
    "linkDirection", "frequency", "level", "latitude", "longitude", "altitude",
)


def summarise_message(raw: dict[str, Any]) -> dict[str, Any]:
    out = pick(raw, MESSAGE_FIELDS, nested=("station", "departingAirport", "destinationAirport"))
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
        return ("text", m.get("label"), _BLOCK_PREFIX.sub("", text.strip())), DUP_WINDOW_S
    who = m.get("tail") or m.get("flightId") or m.get("flightNumber")
    return ("ack", who, m.get("label"), m.get("frequency"), m.get("linkDirection")), ACK_WINDOW_S


def dedupe(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge copies of the same message heard by several stations.

    Messages with text merge when label and text match (ignoring #XXX block prefixes)
    within DUP_WINDOW_S. Text-less messages merge on aircraft, label, frequency and
    direction within ACK_WINDOW_S. The merged entry lists every station in heardBy.
    """
    out: list[dict[str, Any]] = []
    seen: dict[tuple, dict[str, Any]] = {}
    for m in messages:
        key, window = _merge_key(m)
        t = _ts(m.get("timestamp"))
        prev = seen.get(key)
        if prev is not None and t and prev["_t"] and abs((prev["_t"] - t).total_seconds()) <= window:
            st = (m.get("station") or {}).get("ident")
            if st and st not in prev["heardBy"]:
                prev["heardBy"].append(st)
            continue
        entry = dict(m)
        station = entry.pop("station", None) or {}
        entry["heardBy"] = [station["ident"]] if station.get("ident") else []
        entry["_t"] = t
        seen[key] = entry
        out.append(entry)
    for e in out:
        e.pop("_t", None)
    return out


async def fetch_raw_messages(
    api: AirframesClient, params: dict[str, Any], hours: int, max_pages: int = MAX_PAGES,
    stop: Any = None,
) -> tuple[list[dict[str, Any]], bool]:
    """Page backwards through /v1/messages. Returns (raw rows, truncated?).

    `stop(rows)` may return True to end paging early (e.g. enough merged messages).
    """
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    base = {**params, "since": since.isoformat(timespec="seconds").replace("+00:00", "Z"),
            "limit": PAGE_SIZE}
    rows: list[dict[str, Any]] = []
    before_id = None
    for _ in range(max_pages):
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


async def fetch_messages(
    api: AirframesClient, params: dict[str, Any], limit: int, hours: int,
    include_link_messages: bool = False,
) -> list[dict[str, Any]]:
    """Fetch, summarise and merge messages; page until `limit` merged messages or the window ends."""
    def visible(rows):
        msgs = [summarise_message(m) for m in rows]
        if not include_link_messages:
            msgs = [m for m in msgs if m.get("label") not in LINK_LABELS]
        return dedupe(msgs)

    rows, _ = await fetch_raw_messages(api, params, hours, stop=lambda r: len(visible(r)) > limit)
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
    ) -> dict[str, Any]:
        """Recent ACARS/VDL/HFDL messages Airframes has received from or to an aircraft.

        Args:
            identifier: Registration/tail (e.g. "C-FIUW") or ICAO hex address (e.g. "C0173F").
            hours: How far back to look (1-168, default 24).
            limit: Maximum messages to return (1-100, default 20). Newest first.
            text: Only messages whose text contains this (case-insensitive).
            labels: Comma-separated ACARS labels to include, e.g. "H1,5Z".
            kind: "tail", "icao" or "auto" (default), as for find_airframe.
            include_link_messages: Include link-level housekeeping (_d, Q0, SQ). Default off.

        Copies of the same message heard by several feeder stations are merged into one,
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

        return {
            "found": True,
            "aircraft": {"tail": airframe.get("tail"), "icao": airframe.get("icao"),
                         "type": airframe.get("icaoType")},
            "hours": clamp(hours, 1, 168),
            "count": len(msgs),
            "messages": msgs,
        }
