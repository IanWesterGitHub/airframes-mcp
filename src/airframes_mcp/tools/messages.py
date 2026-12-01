"""ACARS / VDL / HFDL message tools."""

from __future__ import annotations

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


def register(mcp: MCPServer, api: AirframesClient) -> None:
    @mcp.tool(annotations=READ_ONLY)
    async def recent_messages(
        identifier: str,
        hours: int = 24,
        limit: int = 20,
        text: str | None = None,
        labels: str | None = None,
        kind: Literal["auto", "tail", "icao"] = "auto",
    ) -> dict[str, Any]:
        """Recent ACARS/VDL/HFDL messages Airframes has received from or to an aircraft.

        Args:
            identifier: Registration/tail (e.g. "C-FIUW") or ICAO hex address (e.g. "C0173F").
            hours: How far back to look (1-168, default 24).
            limit: Maximum messages to return (1-100, default 20). Newest first.
            text: Only messages whose text contains this (case-insensitive).
            labels: Comma-separated ACARS labels to include, e.g. "H1,5Z".
            kind: "tail", "icao" or "auto" (default), as for find_airframe.

        Each message includes a flightId when Airframes linked it to a flight; pass that
        to get_flight or flight_messages for more detail.
        """
        if not identifier.strip():
            return {"found": False, "error": "identifier is empty"}
        try:
            airframe, _, order = await resolve_airframe(api, identifier, kind)
            if airframe is None:
                return {"found": False, "searched": order, "identifier": identifier.strip(),
                        "note": "Aircraft not in the Airframes database."}
            since = datetime.now(timezone.utc) - timedelta(hours=clamp(hours, 1, 168))
            raw = await api.get("/v1/messages", {
                "airframe_ids": airframe.get("id"),
                "since": since.isoformat(timespec="seconds").replace("+00:00", "Z"),
                "limit": clamp(limit, 1, 100),
                "text": text,
                "labels": labels,
            })
        except AirframesError as e:
            return {"found": False, "error": str(e)}

        msgs = [summarise_message(m) for m in (raw or []) if isinstance(m, dict)]
        return {
            "found": True,
            "aircraft": {"tail": airframe.get("tail"), "icao": airframe.get("icao"),
                         "type": airframe.get("icaoType")},
            "hours": clamp(hours, 1, 168),
            "count": len(msgs),
            "messages": msgs,
        }
