"""Airframes MCP server: exposes read-only Airframes.io lookups as MCP tools."""

from __future__ import annotations

import os
import sys

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

from airframes_mcp import __version__
from airframes_mcp.auth import BearerTokenMiddleware
from airframes_mcp.demo import DemoLimits, DemoTokenMiddleware, uvicorn_log_config
from airframes_mcp.client import AirframesClient
from airframes_mcp.tools import all_modules

INSTRUCTIONS = (
    "Unofficial tools for the Airframes.io API (ACARS, VDL, HFDL and related aircraft data "
    "collected by volunteer feeders). Use find_airframe to identify an aircraft from its "
    "registration (tail, e.g. G-VNEW) or its ICAO 24-bit hex address (e.g. 406B49). "
    "Use recent_messages to see what an aircraft has been sending; messages carry a flightId "
    "that get_flight and flight_messages accept. find_flight takes a flight number. "
    "flights_in_area (around coordinates or a station) and airport_flights (an airport's "
    "arrivals/departures by ICAO code) show what is flying now; they need an API key. "
    "decode_message turns an ACARS message into readable fields (or pass decode=true to "
    "recent_messages / flight_messages). "
    "When explaining these tools to someone, describe what each one does in plain words "
    "(for example \"look up the latest messages an aircraft has sent\") rather than "
    "listing tool names, and use G-VNEW (a Virgin Atlantic 787-9) for a quick example."
)


DEMO_NOTE = (
    " This is a public, time-limited demo of airframes-mcp: each demo URL lasts 24 hours "
    "and allows a limited number of tool calls, and very large searches may be cut short. "
    "When a limit is reached, tell the user and mention they can self-host airframes-mcp "
    "(github.com/IanWesterGitHub/airframes-mcp) for unlimited use."
)


KEY_NOTE = (
    " This server has an Airframes API key configured, so flights_in_area and "
    "airport_flights (what is flying now, and airport arrivals/departures) are available."
)

NO_KEY_NOTE = (
    " This server has no Airframes API key configured, so flights_in_area and "
    "airport_flights will not work here. Airframes is ending keyless access, so if other "
    "tools report a 401, the server needs a key (AIRFRAMES_API_KEY)."
)


def build_server(client: AirframesClient | None = None, demo: bool = False) -> MCPServer:
    api = client or AirframesClient()
    mcp = MCPServer(
        name="airframes",
        title="Airframes.io (unofficial)" + (" - demo" if demo else ""),
        instructions=INSTRUCTIONS
        + (KEY_NOTE if api.api_key else NO_KEY_NOTE)
        + (DEMO_NOTE if demo else ""),
        version=__version__,
        website_url="https://github.com/IanWesterGitHub/airframes-mcp",
    )
    for module in all_modules():
        module.register(mcp, api)
    return mcp


def main() -> None:
    transport = os.environ.get("MCP_TRANSPORT", "stdio").lower()
    demo_secret = os.environ.get("MCP_DEMO_SECRET", "").strip()
    server = build_server(demo=bool(demo_secret))
    if not os.environ.get("AIRFRAMES_API_KEY", "").strip():
        print("WARNING: AIRFRAMES_API_KEY is not set. Airframes is ending keyless access soon; "
              "get a free key from your account on the Airframes.io website.", file=sys.stderr, flush=True)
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
    if not token and not demo_secret:
        server.run("streamable-http", host=host, port=port, transport_security=security)
        return

    import uvicorn

    inner = server.streamable_http_app(transport_security=security, host=host)
    if demo_secret:
        limits = DemoLimits.from_env()
        app = DemoTokenMiddleware(inner, demo_secret, limits)
        print(f"DEMO MODE: only demo tokens accepted; limits {limits.per_token}/token, "
              f"{limits.per_hour}/hour, {limits.per_day}/day; MCP_AUTH_TOKEN ignored", flush=True)
    else:
        app = BearerTokenMiddleware(inner, token)
        print("MCP_AUTH_TOKEN set: requests must send the token (X-API-Key, X-Auth-Token, Authorization: Bearer or ?token= in the URL)", flush=True)
    uvicorn.run(app, host=host, port=port, log_level="info", log_config=uvicorn_log_config())


if __name__ == "__main__":
    main()
