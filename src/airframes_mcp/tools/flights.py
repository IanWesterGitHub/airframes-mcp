"""Flight tools."""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer

from airframes_mcp.client import AirframesClient, AirframesError
from airframes_mcp.shaping import clamp, pick
from airframes_mcp.tools import READ_ONLY
from airframes_mcp.tools.messages import summarise_message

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
    events = raw.get("events")
    if isinstance(events, list) and events:
        out["events"] = [
            pick(e, ("type", "event", "name", "description", "createdAt", "timestamp"))
            for e in events[-MAX_EVENTS:] if isinstance(e, dict)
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
    async def flight_messages(flight_id: int, limit: int = 30, since_hours: int | None = None) -> dict[str, Any]:
        """ACARS/VDL/HFDL messages Airframes received for one flight, newest first.

        Args:
            flight_id: Numeric Airframes flight id (from recent_messages or get_flight).
            limit: Maximum messages to return (1-100, default 30).
            since_hours: Only messages from the last N hours (optional; speeds up the query).
        """
        fid = _flight_id(flight_id)
        if fid is None:
            return {"found": False, "error": "flight_id must be a number"}
        try:
            raw = await api.get(f"/v1/flights/{fid}/messages", {
                "limit": clamp(limit, 1, 100),
                "sinceHours": clamp(since_hours, 1, 720) if since_hours else None,
            })
        except AirframesError as e:
            return {"found": False, "error": str(e)}
        msgs = [summarise_message(m) for m in (raw or []) if isinstance(m, dict)]
        return {"found": True, "flight_id": int(fid), "count": len(msgs), "messages": msgs}
