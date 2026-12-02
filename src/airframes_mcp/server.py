"""Airframes MCP server: exposes read-only Airframes.io lookups as MCP tools."""

from __future__ import annotations

import os

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

from airframes_mcp import __version__
from airframes_mcp.auth import BearerTokenMiddleware
from airframes_mcp.client import AirframesClient
from airframes_mcp.tools import all_modules

INSTRUCTIONS = (
    "Unofficial tools for the Airframes.io API (ACARS, VDL, HFDL and related aircraft data "
    "collected by volunteer feeders). Use find_airframe to identify an aircraft from its "
    "registration (tail, e.g. G-EUUA) or its ICAO 24-bit hex address (e.g. 400A0B). "
    "Use recent_messages to see what an aircraft has been sending; messages carry a flightId "
    "that get_flight and flight_messages accept. find_flight takes a flight number. "
    "flights_in_area (around coordinates or a station) and airport_flights (an airport's "
    "arrivals/departures by ICAO code) show what is flying now; they need an API key. "
    "decode_message turns an ACARS message into readable fields (or pass decode=true to "
    "recent_messages / flight_messages)."
)


def build_server(client: AirframesClient | None = None) -> MCPServer:
    mcp = MCPServer(
        name="airframes",
        title="Airframes.io (unofficial)",
        instructions=INSTRUCTIONS,
        version=__version__,
        website_url="https://github.com/IanWesterGitHub/airframes-mcp",
    )
    api = client or AirframesClient()
    for module in all_modules():
        module.register(mcp, api)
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
    token = os.environ.get("MCP_AUTH_TOKEN", "").strip()
    if not token:
        server.run("streamable-http", host=host, port=port, transport_security=security)
        return

    import uvicorn

    app = BearerTokenMiddleware(server.streamable_http_app(transport_security=security, host=host), token)
    print("MCP_AUTH_TOKEN set: requests must send the token (X-API-Key, X-Auth-Token, Authorization: Bearer or ?token= in the URL)", flush=True)
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
