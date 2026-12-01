"""Flight tools."""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer

from airframes_mcp.client import AirframesClient, AirframesError
from airframes_mcp.shaping import clamp, pick
from airframes_mcp.tools import READ_ONLY
from airframes_mcp.tools.messages import fetch_messages

FLIGHT_FIELDS = (
    "id", "flight", "flightIcao", "flightIata", "status", "phase", "phaseAt",
    "departureTimeScheduled", "departureTimeEstimated", "departureTimeActual",
    "departureGateScheduled", "departureGateActual",
    "arrivalTimeScheduled", "arrivalTimeEstimated", "arrivalTimeActual",
    "arrivalGateScheduled", "arrivalGateActual",
    "latitude", "longitude", "altitude", "track", "groundSpeed", "groundSpeedAt",
    "messagesCount", "lastSource", "createdAt", "updatedAt",
)

MAX_EVENTS = 15


def summarise_flight(raw: dict[str, Any]) -> dict[str, Any]:
    out = pick(raw, FLIGHT_FIELDS, nested=("airframe", "airline", "departingAirport", "destinationAirport"))
    events = [e for e in (raw.get("events") or []) if isinstance(e, dict)]
    if events:
        events.sort(key=lambda e: str(e.get("eventAt") or e.get("createdAt") or ""), reverse=True)
        out["events"] = [
            pick(e, ("eventAt", "code", "title", "summary", "category", "details"))
            for e in events[:MAX_EVENTS]
        ]
    return out


def _flight_id(flight_id: int | str) -> str | None:
    s = str(flight_id).strip()
    return s if s.isdigit() else None


def register(mcp: MCPServer, api: AirframesClient) -> None:
    @mcp.tool(annotations=READ_ONLY)
    async def get_flight(flight_id: int) -> dict[str, Any]:
        """Details of one flight on Airframes.io: callsign, aircraft, airline, route,
        scheduled/estimated/actual times, gates, phase, last known position and recent events.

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
        return {"found": True, "flight": summarise_flight(raw)}

    @mcp.tool(annotations=READ_ONLY)
    async def flight_messages(
        flight_id: int, limit: int = 30, hours: int = 24, text: str | None = None, labels: str | None = None
    ) -> dict[str, Any]:
        """ACARS/VDL/HFDL messages Airframes received for one flight, newest first.
        Copies heard by several stations are merged, with heardBy listing the stations.

        Args:
            flight_id: Numeric Airframes flight id (from recent_messages or get_flight).
            limit: Maximum messages to return (1-100, default 30).
            hours: How far back to look (1-168, default 24).
            text: Only messages whose text contains this (case-insensitive).
            labels: Comma-separated ACARS labels to include, e.g. "H1,5Z".
        """
        fid = _flight_id(flight_id)
        if fid is None:
            return {"found": False, "error": "flight_id must be a number"}
        try:
            msgs = await fetch_messages(
                api, {"flight_id": fid, "text": text, "labels": labels},
                limit=clamp(limit, 1, 100), hours=clamp(hours, 1, 168),
            )
        except AirframesError as e:
            return {"found": False, "error": str(e)}
        return {"found": True, "flight_id": int(fid), "count": len(msgs), "messages": msgs}
