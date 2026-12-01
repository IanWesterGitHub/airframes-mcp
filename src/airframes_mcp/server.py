"""Airframes MCP server: exposes read-only Airframes.io lookups as MCP tools."""

from __future__ import annotations

import os
import re
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations

from airframes_mcp import __version__
from airframes_mcp.client import AirframesClient, AirframesError

INSTRUCTIONS = (
    "Unofficial tools for the Airframes.io API (ACARS, VDL, HFDL and related aircraft data "
    "collected by volunteer feeders). Use find_airframe to identify an aircraft from its "
    "registration (tail, e.g. G-EUUA) or its ICAO 24-bit hex address (e.g. 400A0B)."
)

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=True)

_HEX6 = re.compile(r"^[0-9A-Fa-f]{6}$")

# Fields kept in tool output. Large nested lists (messages, flights, stations) are dropped
# so a single lookup doesn't flood the model's context.
_AIRFRAME_FIELDS = (
    "id", "tail", "icao", "iata", "icaoType", "description", "manufacturer",
    "manufacturerModel", "owner", "military", "faaPia", "faaLadd", "messagesCount",
    "createdAt", "updatedAt",
)


def _summarise_airframe(raw: dict[str, Any]) -> dict[str, Any]:
    out = {k: raw[k] for k in _AIRFRAME_FIELDS if raw.get(k) is not None}
    airline = raw.get("airline")
    if isinstance(airline, dict):
        out["airline"] = {k: airline[k] for k in ("name", "icao", "iata") if airline.get(k)}
    return out


def build_server(client: AirframesClient | None = None) -> MCPServer:
    mcp = MCPServer(
        name="airframes",
        title="Airframes.io (unofficial)",
        instructions=INSTRUCTIONS,
        version=__version__,
        website_url="https://github.com/IanWesterGitHub/airframes-mcp",
    )
    api = client or AirframesClient()

    @mcp.tool(annotations=READ_ONLY)
    async def find_airframe(
        identifier: str,
        kind: Literal["auto", "tail", "icao"] = "auto",
    ) -> dict[str, Any]:
        """Look up an aircraft (airframe) on Airframes.io.

        Args:
            identifier: Registration/tail number (e.g. "G-EUUA", "N12345") or ICAO 24-bit
                hex address (e.g. "400A0B").
            kind: "tail", "icao", or "auto" (default). Auto treats a 6-character hex value
                as an ICAO address first, then falls back to a tail lookup.

        Returns the airframe's type, registration, ICAO address, owner/operator, airline,
        military/privacy flags and how many messages Airframes has received from it.
        """
        ident = identifier.strip()
        if not ident:
            return {"found": False, "error": "identifier is empty"}

        if kind == "auto":
            order = ["icao", "tail"] if _HEX6.match(ident) else ["tail"]
        else:
            order = [kind]

        try:
            for k in order:
                value = ident.upper()
                raw = await api.airframe_by(k, value)
                if raw:
                    return {"found": True, "matched_by": k, "airframe": _summarise_airframe(raw)}
        except AirframesError as e:
            return {"found": False, "error": str(e)}

        return {"found": False, "searched": order, "identifier": ident}

    return mcp


def main() -> None:
    transport = os.environ.get("MCP_TRANSPORT", "stdio").lower()
    server = build_server()
    if transport == "stdio":
        server.run("stdio")
        return
    if transport not in ("http", "streamable-http"):
        raise SystemExit(f"Unknown MCP_TRANSPORT '{transport}' (use stdio or http)")

    host = os.environ.get("MCP_HOST", "0.0.0.0")
    port = int(os.environ.get("MCP_PORT", "8000"))
    allowed = [h.strip() for h in os.environ.get("MCP_ALLOWED_HOSTS", "").split(",") if h.strip()]
    security = (
        TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=allowed)
        if allowed
        else None
    )
    server.run("streamable-http", host=host, port=port, transport_security=security)


if __name__ == "__main__":
    main()
