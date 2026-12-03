"""Aircraft (airframe) lookups."""

from __future__ import annotations

import re
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer

from airframes_mcp.client import AirframesClient, AirframesError
from airframes_mcp.shaping import pick
from airframes_mcp.tools import READ_ONLY

_HEX6 = re.compile(r"^[0-9A-Fa-f]{6}$")

AIRFRAME_FIELDS = (
    "id", "tail", "icao", "iata", "icaoType", "description", "manufacturer",
    "manufacturerModel", "owner", "military", "faaPia", "faaLadd", "messagesCount",
    "createdAt", "updatedAt",
)


async def resolve_airframe(
    api: AirframesClient, identifier: str, kind: str = "auto"
) -> tuple[dict[str, Any] | None, str | None, list[str]]:
    """Find an airframe by tail or ICAO hex. Returns (raw airframe, matched_by, kinds searched).

    Raises AirframesError on API problems. Shared by other tool modules.
    """
    ident = identifier.strip().upper()
    order = (["icao", "tail"] if _HEX6.match(ident) else ["tail"]) if kind == "auto" else [kind]
    for k in order:
        raw = await api.airframe_by(k, ident)
        if raw:
            return raw, k, order
    return None, None, order


def summarise_airframe(raw: dict[str, Any]) -> dict[str, Any]:
    out = pick(raw, AIRFRAME_FIELDS)
    airline = raw.get("airline")
    if isinstance(airline, dict):
        a = {k: airline[k] for k in ("name", "icao", "iata") if airline.get(k)}
        if a:
            out["airline"] = a
    return out


def register(mcp: MCPServer, api: AirframesClient) -> None:
    @mcp.tool(annotations=READ_ONLY)
    async def find_airframe(
        identifier: str,
        kind: Literal["auto", "tail", "icao"] = "auto",
    ) -> dict[str, Any]:
        """Look up an aircraft (airframe) on Airframes.io.

        Args:
            identifier: Registration/tail number (e.g. "G-VNEW", "N12345") or ICAO 24-bit
                hex address (e.g. "406B49").
            kind: "tail", "icao", or "auto" (default). Auto treats a 6-character hex value
                as an ICAO address first, then falls back to a tail lookup.

        Returns the airframe's registration, ICAO address and type, plus whichever of
        these Airframes holds for it: manufacturer and model, owner/operator, airline,
        military/privacy flags and a message count. Many airframes only have the first three.
        """
        if not identifier.strip():
            return {"found": False, "error": "identifier is empty"}
        try:
            raw, matched_by, order = await resolve_airframe(api, identifier, kind)
        except AirframesError as e:
            return {"found": False, "error": str(e)}
        if raw is None:
            return {"found": False, "searched": order, "identifier": identifier.strip()}
        return {"found": True, "matched_by": matched_by, "airframe": summarise_airframe(raw)}
