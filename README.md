# airframes-mcp

[![CI](https://github.com/IanWesterGitHub/airframes-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/IanWesterGitHub/airframes-mcp/actions/workflows/ci.yml) [![Daily live API check](https://github.com/IanWesterGitHub/airframes-mcp/actions/workflows/live.yml/badge.svg)](https://github.com/IanWesterGitHub/airframes-mcp/actions/workflows/live.yml)

An **unofficial** [MCP](https://modelcontextprotocol.io) server for the [Airframes.io](https://airframes.io) API. It lets AI assistants such as Claude look up aircraft and ACARS data that Airframes feeders collect.

> **Status: early, read-only.** The Airframes API is still pre-release, so its endpoints may change. This project has no connection to Airframes.io and is not endorsed by it.

## Tools

| Tool | What it does |
|------|--------------|
| `find_airframe` | Looks up an aircraft by registration (`G-EUUA`) or ICAO hex address (`400A0B`). Returns its type, operator, airline, military/PIA/LADD flags and message count. |
| `find_flight` | Finds a flight by flight number in any form (`WS2`, `WJA2`, `WS0002`). Returns the aircraft, route, status, latest position and latest messages in one step. |
| `recent_messages` | Shows an aircraft's recent ACARS/VDL/HFDL messages, with optional text and label filters. Copies heard by several stations are merged, and `heardBy` lists those stations. Each message includes a `flightId`. |
| `flight_track` | Builds a flight's or aircraft's track from the position reports in its messages (ARINC `POS`, `POSA1`, KLM-style `POS`, label 16, `FST01`, CPDLC/ADS-C logons, labels 83 and 1L): time, position, altitude, waypoints, oldest first. |
| `get_flight` | Shows one flight: callsign, aircraft, airline, route, times, gates, phase, last position and recent events. |
| `flight_messages` | Lists all messages for one flight, newest first. |
| `station_status` | Shows a feeder station's status: details, equipment, published position (and whether it's owner-set, GeoIP or privacy-fuzzed), last report, lifetime and last-hour message counts, per-feed live status (feed-gateway stations) and coverage extent. |
| `nearby_stations` | Lists feeder stations within a radius of a station or a point, nearest first, flagging how reliable each position is. |
| `station_messages` | Shows what a feeder station has heard recently. Can be filtered to military or civil aircraft. |
| `station_summary` | Gives an overview of a station's activity over a period: totals, unique aircraft and flights, messages per hour, frequencies, labels, top airlines, busiest aircraft, military aircraft, signal levels and furthest positions. |
| `search_messages` | Searches messages by keyword and/or ACARS label, across the whole network or narrowed by station, aircraft, airline, military flag or time. Can group results by flight. |
| `find_alerts` | Finds alert-worthy messages (emergency, medical, diversion, fire/smoke, security, severe weather) across the network, a station or an aircraft, acarshub-style. Matches whole words and shows which keywords hit. Custom keyword lists are supported. |
| `station_aircraft` | Lists every aircraft a station heard in a time window, one row per aircraft (type, operator, military flag, flight numbers, message count, first and last heard). Can be filtered to military or civil aircraft. |

Messages that contain a recognised position report carry a decoded `position` (lat/lon, altitude, time, waypoints and, for ARINC reports, temperature and wind). Only layouts checked against real traffic are decoded, so unrecognised text is left alone rather than guessed.

Station and search tools take `hours`, `minutes`, or an explicit UTC window with `since`/`until` (e.g. `06:00`–`12:00`), so a busy day can be covered in slices.

Message tools merge copies of the same message heard by several stations (`heardBy` lists them) and hide link-level housekeeping (`_d`, `Q0`, `SQ`) unless `include_link_messages` is set.

**Privacy:** the station tools show only the position Airframes itself publishes for a station: exact if the owner set it and left privacy off, otherwise a GeoIP guess or the privacy-fuzzed point. They say which kind it is. They never return IP addresses, raw GeoIP or user location fields, or owner details, and `nearby_stations` gives distances, not other stations' coordinates. If you don't want your station's exact position shown, turn on the privacy option in your Airframes station settings.

Aircraft results flag `military`, and `pia`/`ladd` for aircraft in the FAA privacy programmes. `station_aircraft` and `station_summary` can filter on them.

Some endpoints may need an API key. Without one, those tools say so clearly instead of failing.

## What you need

- An **Airframes API key**. If you feed Airframes, you can usually get one free. Email `api@airframes.io` with your station ID; the station must have been feeding for at least 7 days.
- Docker, or Python 3.11+.

Your key stays with you. It goes in an environment variable on your own machine and is never baked into the image.

## Run it with Docker (recommended)

The image is built for both `amd64` (most NAS boxes and PCs) and `arm64` (Raspberry Pi 4/5, Apple Silicon).

### As a long-running service (NAS / Dockhand / Portainer)

Create a stack from `compose.yaml`:

```yaml
services:
  airframes-mcp:
    image: ghcr.io/ianwestergithub/airframes-mcp:latest
    container_name: airframes-mcp
    restart: unless-stopped
    environment:
      AIRFRAMES_API_KEY: ${AIRFRAMES_API_KEY}
      MCP_TRANSPORT: http
    ports:
      - "8765:8000"
```

Put your key in the stack's environment (`.env`) as `AIRFRAMES_API_KEY=...`. The MCP endpoint is then at `http://<your-host>:8765/mcp`.

The server has **no authentication of its own**. Keep it on your LAN or behind Tailscale/a VPN, and don't expose it to the internet. If you want Host-header checking, set `MCP_ALLOWED_HOSTS` (for example `nas.local:*,192.168.1.10:*`).

### Exposing it to the internet (optional)

To use the tools from Claude on the web or your phone without a computer at home, the server needs a public HTTPS address, for example through a Cloudflare Tunnel. **Protect it first.** Set a long random `MCP_AUTH_TOKEN` (32+ characters). Every request must then carry the token as `X-API-Key: <token>`, `X-Auth-Token: <token>` or `Authorization: Bearer <token>`, or as `?token=<token>` on the URL for clients that can't send headers, such as ChatGPT:

```yaml
    environment:
      AIRFRAMES_API_KEY: ${AIRFRAMES_API_KEY}
      MCP_TRANSPORT: http
      MCP_AUTH_TOKEN: ${MCP_AUTH_TOKEN}
```

Then add it in Claude as a custom connector. **[Step-by-step guide: Cloudflare Tunnel + Claude custom connector](docs/remote-access-cloudflare-tunnel.md)**.

In short: use your public URL ending in `/mcp`. Under **Authentication** choose **No sign in**, and under **Request headers** add `x-api-key` with your token as the value. Anyone who has the token can use your Airframes API key's quota, so keep it private. Leave `MCP_AUTH_TOKEN` unset for LAN-only instances.

**ChatGPT** can't send custom headers: use `https://<host>/mcp?token=<token>` with **No Authentication** ([details](docs/remote-access-cloudflare-tunnel.md#6-optional-add-it-to-chatgpt)).

### Connecting Claude Desktop

**Local (stdio)**. Claude Desktop starts the container itself. Add this to `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "airframes": {
      "command": "docker",
      "args": ["run", "--rm", "-i", "-e", "AIRFRAMES_API_KEY", "ghcr.io/ianwestergithub/airframes-mcp:latest"],
      "env": { "AIRFRAMES_API_KEY": "af_your_key_here" }
    }
  }
}
```

**Remote (HTTP)**. If the service is running on your NAS, add it in Claude as a custom connector at `http://<your-host>:8765/mcp`. An HTTPS URL may be required, depending on your client; a reverse proxy or Tailscale Serve can provide one.

## Run it with Python

```bash
pip install git+https://github.com/IanWesterGitHub/airframes-mcp
AIRFRAMES_API_KEY=af_... airframes-mcp                     # stdio
AIRFRAMES_API_KEY=af_... MCP_TRANSPORT=http airframes-mcp  # HTTP on :8000/mcp
```

## Configuration

| Variable | Default | Purpose |
|----------|---------|---------|
| `AIRFRAMES_API_KEY` | – | Your Airframes API key |
| `AIRFRAMES_API_URL` | `https://api.airframes.io` | API base URL |
| `MCP_TRANSPORT` | `stdio` | `stdio` or `http` |
| `MCP_HOST` / `MCP_PORT` | `0.0.0.0` / `8000` | HTTP bind address |
| `MCP_AUTH_TOKEN` | – | If set, HTTP requests must send the token as `X-API-Key`, `X-Auth-Token`, `Authorization: Bearer` or `?token=` on the URL (for internet-exposed instances) |
| `MCP_ALLOWED_HOSTS` | – | Comma-separated Host headers to allow (turns on DNS-rebinding protection) |

## Updating

Redeploy the stack with "pull" (in Dockhand or Portainer, or `docker compose pull && docker compose up -d`). When a new version adds or changes tools:
- **Custom connector** (claude.ai, phone, Desktop): start a **new chat**. Existing chats keep the tool list they started with.
- **Claude Desktop config file** (stdio / `mcp-remote`): quit Claude Desktop completely (⌘Q) and reopen it.

## Development

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest
```

The tests mock the Airframes API, so you don't need a key to run them.

Tools are grouped by topic in `src/airframes_mcp/tools/` (`airframes.py`, `messages.py`, `flights.py`, `stations.py`, `alerts.py`). Each file has a `register(mcp, api)` function. To add a group, create a new file and list it in `tools/__init__.py`. On every push, GitHub Actions runs the tests, then builds and publishes the multi-arch image to GHCR.

## Roadmap

- Active flights in an area or at an airport
- More position formats, and full message decoding with an API key (`/v1/acars/decode`)

Ideas and pull requests are welcome.

## Live API checks

Every day at 05:23 UTC, a scheduled GitHub Actions job (`.github/workflows/live.yml`) checks the real Airframes API:

1. **Spec check** (`scripts/check_spec.py`): compares Airframes' published OpenAPI spec with the list of endpoints, parameters and fields this server relies on, and fails if any have gone. Additions are reported for information.
2. **Live tests** (`tests/live/`): about 15 real calls checking response shapes, filters (`until`, `exclude_labels`, `before_id`, text search), that the position decoders still match current traffic, and that `find_flight` and the station tools work end to end.

If either fails, the job opens an `api-change` issue, or comments on the existing one, and closes it automatically once checks pass again. The job uses `AIRFRAMES_API_KEY` from the repository's Actions secrets if set, and runs keyless otherwise. To run it locally: `AIRFRAMES_LIVE=1 pytest -m live tests/live -v`.

## Licence

MIT. See [LICENSE](LICENSE).
