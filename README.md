# airframes-mcp

[![CI](https://github.com/IanWesterGitHub/airframes-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/IanWesterGitHub/airframes-mcp/actions/workflows/ci.yml) [![Daily live API check](https://github.com/IanWesterGitHub/airframes-mcp/actions/workflows/live.yml/badge.svg)](https://github.com/IanWesterGitHub/airframes-mcp/actions/workflows/live.yml) [![Glama score](https://glama.ai/mcp/servers/IanWesterGitHub/airframes-mcp/badges/score.svg)](https://glama.ai/mcp/servers/IanWesterGitHub/airframes-mcp) [![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-FFDD00?logo=buymeacoffee&logoColor=black)](https://buymeacoffee.com/iangwebster)

This is an **unofficial** [MCP](https://modelcontextprotocol.io) server for the [Airframes.io](https://airframes.io) API. It lets you use an AI assistant such as Claude, ChatGPT or Grok to look up, in plain English, the aircraft and ACARS data that Airframes feeders collect. For example: "Find flight BA117 and show me its route and latest position, then show me its latest messages and decode them."

> **Status: early, read-only.** The Airframes API is still pre-release, so its endpoints may change. We check the API for changes daily ([Live API checks](#live-api-checks)) and update the server when it changes. This project has no connection to Airframes.io and is not endorsed by it.

> **Try it now:** get a free 24-hour demo link at **[airframes.trybyte.dev](https://airframes.trybyte.dev)** and add it to Claude, ChatGPT or Grok in two minutes. No sign-up or install is needed for the demo. [How the demo works](docs/demo.md).

**Guides:** [trying the demo](docs/demo.md) · setting up the server with Docker (this page) · [remote access with a Cloudflare Tunnel](docs/remote-access-cloudflare-tunnel.md) · [adding it to Claude, ChatGPT, Grok and other AI assistants](docs/clients.md)

**Directory listings:** airframes-mcp is in the [official MCP Registry](https://registry.modelcontextprotocol.io) and on [Glama](https://glama.ai/mcp/servers/IanWesterGitHub/airframes-mcp), where you can browse its tools and see its quality score before installing it.

## Tools

| Tool | What it does |
|------|--------------|
| `find_airframe` | Looks up an aircraft by registration (`G-VNEW`) or ICAO hex address (`406B49`). Returns its type and, where Airframes has them, maker and model, operator, airline, military/PIA/LADD flags and message count. |
| `find_flight` | Finds a flight by flight number in any form (`WS2`, `WJA2`, `WS0002`), including old ACARS prefixes such as `NW` for Delta. Returns the aircraft, route, status, latest position and latest messages in one step. |
| `recent_messages` | Shows an aircraft's recent ACARS/VDL/HFDL messages, with optional text and label filters. Copies heard by several stations are merged, and `heardBy` lists those stations; a long message re-sent on another label appears once, with `labels` listing both. Each message includes a `flightId`, and a missing flight number is filled from the same flight or the text (`flightNumberFrom`). |
| `flight_track` | Builds a flight's or aircraft's track from the position reports in its messages (ARINC `POS`, `POSA1`, KLM-style `POS`, label 16, `FST01`, CPDLC/ADS-C logons, labels 83 and 1L): time, position, altitude, waypoints, oldest first. |
| `flights_in_area` | Lists flights Airframes is tracking right now around a point or a feeder station, nearest first: flight, tail, type, airline, route, phase, distance and bearing, altitude, speed and position age. |
| `airport_flights` | Shows an airport's current arrivals and departures (ICAO code, e.g. `EGCC`), with times, gates, phase and latest position. |
| `decode_message` | Decodes one ACARS message (by message id, or label and text) into readable fields with Airframes' open-source decoder: position reports, progress/ETA reports, flight plans and more. `recent_messages` and `flight_messages` take `decode: true` to do this for every message they return. |
| `get_flight` | Shows one flight: callsign, aircraft, airline, route, times, gates, phase, last position and recent events. Missing origin/destination is filled from the flight's events or message text (with `routeSource`), and `arrivalChanges` flags a diversion or re-plan. |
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

**Privacy:** the station tools show only the position Airframes itself publishes for a station: exact if the owner set it and left privacy off, otherwise a GeoIP guess or the privacy-fuzzed point. We will say if a location is fuzzed. We never return IP addresses, raw GeoIP or user location fields, or owner details, and `nearby_stations` gives distances, not other stations' coordinates. If you are a feeder and don't want your station's exact position shown, turn on the "fuzz location" option in your Airframes station settings.

Aircraft results flag `military`, and `pia`/`ladd` for aircraft in the FAA privacy programmes. `station_aircraft` and `station_summary` can filter on them.

## Get an Airframes API key

**You need an Airframes API key to run airframes-mcp.** Airframes is switching off access without a key on 22 or 23 December 2026 (UTC). This applies to everyone who uses the API, including feeders (sending your receiver data to Airframes is not affected). Keys are free.

1. Sign in at [airframes.io](https://airframes.io), open **API Keys** in your account and choose **New Key**.
2. Make it a **read-only** key. That's all airframes-mcp needs, and all you should give it.
3. Set it as `AIRFRAMES_API_KEY` where you run the server ([Docker](#run-it-with-docker-recommended) or [Python](#run-it-with-python)).

**Already running it without a key?** Add `AIRFRAMES_API_KEY` to your stack's environment and redeploy. Your AI assistant's connector doesn't need to change.

Your key is private to you. It stays in an environment variable on your own machine and is never baked into the image. Requests count against your Airframes account's rate limits, which depend on your plan.

If the key is missing or wrong, the tools say so. The only thing that works without one is decoding message text you paste in yourself. The free [demo](docs/demo.md) uses its own key, so you don't need one to try it.

## What you need to run the MCP server

- Docker, or Python 3.11+.
- A free [Airframes API key](#get-an-airframes-api-key).

## Run it with Docker (recommended)

The image is built for both `amd64` (most NAS boxes and PCs) and `arm64` (Raspberry Pi 4/5, Apple Silicon).

### As a long-running service using Docker

Create a stack from `compose.yaml`:

```yaml
services:
  airframes-mcp:
    image: ghcr.io/ianwestergithub/airframes-mcp:latest
    container_name: airframes-mcp
    restart: unless-stopped
    environment:
      AIRFRAMES_API_KEY: ${AIRFRAMES_API_KEY}   # required
      MCP_TRANSPORT: http
    ports:
      - "8765:8000"
```

Put your [Airframes API key](#get-an-airframes-api-key) in the stack's environment (`.env`) as `AIRFRAMES_API_KEY=...`. The MCP endpoint is then exposed at `http://<your-host>:8765/mcp`.

Unless you set `MCP_AUTH_TOKEN` (see below), the server endpoint has **no authentication**. Keep it on your LAN or put it behind Tailscale or a VPN if you want remote access. Don't expose it to the internet directly. 

For extra protection on a LAN, set `MCP_ALLOWED_HOSTS` to the names and addresses you connect with (for example `nas.local:*,192.168.1.10:*`). The server then only answers requests addressed to those names. This "Host-header checking" stops a malicious web page from using your own browser to reach the server through a different domain name (a trick called DNS rebinding). It's off unless you set it; with `MCP_AUTH_TOKEN` set as well, it's an extra layer rather than essential.

### Exposing it to the internet (optional)

To use the tools without you needing to be sat at a computer at home, the server needs a public HTTPS address, for example through a Cloudflare Tunnel. **Protect it first** with a secret token, so only you (and anyone you give it to) can use it.

**1. Create a token.** Make a long random string, at least 32 characters, using **letters and numbers only** (symbols can break when the token goes on the end of a URL). Either generate one with your password manager (1Password, Bitwarden, Apple Passwords and so on; set it to 48 characters with symbols turned off) and save it there, or run this on any Mac or Linux machine:

```bash
openssl rand -base64 36 | tr -d '/+=' | cut -c1-48
```

**2. Add it to the server.** Put the token in the stack's environment (`.env`) as `MCP_AUTH_TOKEN=...` and add it to your compose file:

```yaml
    environment:
      AIRFRAMES_API_KEY: ${AIRFRAMES_API_KEY}   # required
      MCP_TRANSPORT: http
      MCP_AUTH_TOKEN: ${MCP_AUTH_TOKEN}
```

Your AI app then sends the token with every request, in a header or on the end of the URL (ChatGPT and Grok need the URL form); [the client guide](docs/clients.md) shows how for each app.

**3. Put your server behind HTTPS.** **[Step-by-step guide: Cloudflare Tunnel](docs/remote-access-cloudflare-tunnel.md)**.

Anyone who has the token can use your server and your Airframes API key's quota, so keep it private, and change it if it ever leaks. Leave `MCP_AUTH_TOKEN` unset for LAN-only instances.

## Run it with Python

```bash
pip install git+https://github.com/IanWesterGitHub/airframes-mcp
AIRFRAMES_API_KEY=af_... airframes-mcp                     # stdio
AIRFRAMES_API_KEY=af_... MCP_TRANSPORT=http airframes-mcp  # HTTP on :8000/mcp
```

Message decoding also needs Node.js 18+ and Airframes' decoder, which the Docker image includes. Without them, everything except decoding still works; [CONTRIBUTING.md](CONTRIBUTING.md#making-a-change) shows how to add them when running from a copy of the code.

## Connect your AI assistant

**[Adding airframes-mcp to your AI assistant](docs/clients.md)** covers Claude (custom connector, or Claude Desktop starting the container locally), ChatGPT, Grok and other MCP clients.

## Configuration

| Variable | Default | Purpose |
|----------|---------|---------|
| `AIRFRAMES_API_KEY` | – | **Required.** Your [Airframes API key](#get-an-airframes-api-key) |
| `AIRFRAMES_API_URL` | `https://api.airframes.io` | API base URL |
| `MCP_TRANSPORT` | `stdio` | How AI apps talk to the server. `http`: the server runs as a long-lived service and apps connect to `http://<host>:<port>/mcp` over the network (needed for custom connectors, ChatGPT, Grok, and for the Docker compose setup above). `stdio`: the AI app starts the server itself on the same computer and talks to it directly, with no network port (for example Claude Desktop launching it via `docker run -i` or the Python command) |
| `MCP_HOST` / `MCP_PORT` | `0.0.0.0` / `8000` | HTTP bind address |
| `MCP_AUTH_TOKEN` | – | If set, HTTP requests must send the token as `X-API-Key`, `X-Auth-Token`, `Authorization: Bearer` or `?token=` on the URL (for internet-exposed instances) |
| `MCP_ALLOWED_HOSTS` | – | Comma-separated names/addresses clients use to reach the server, e.g. `nas.local:*`. When set, requests addressed to any other name are refused (protection against DNS rebinding) |
| `AIRFRAMES_MAX_REQUESTS_PER_MINUTE` / `AIRFRAMES_MAX_REQUESTS_PER_HOUR` | – | Ceilings on requests this server makes to Airframes; over them, tools answer "busy" instead of calling the API |
| `AIRFRAMES_MAX_PAGES` | – | Caps API pages fetched per search (bounds the cost of very large searches) |
| `BUSY_ALERT_WEBHOOK` | – | A Discord or Slack webhook URL. The server posts a short message there when it starts turning requests away (a request cap is reached, or Airframes rate-limits it). No tokens or questions are ever included |
| `BUSY_ALERT_NAME` / `BUSY_ALERT_COOLDOWN_MIN` | `airframes-mcp` / 30 | Name used in busy alerts, and the minimum minutes between alerts of the same kind |

<details>
<summary>Settings for running a public demo (you won't need these for your own server)</summary>

These power the free demo at [airframes.trybyte.dev](https://airframes.trybyte.dev). Setting `MCP_DEMO_SECRET` switches the server into demo mode, where it accepts only signed, self-expiring demo links and `MCP_AUTH_TOKEN` is ignored.

| Variable | Default | Purpose |
|----------|---------|---------|
| `MCP_DEMO_SECRET` | – | Secret (32+ characters) used to sign and check demo links. `scripts/demo_token.py` makes a link by hand |
| `DEMO_CALLS_PER_TOKEN` / `DEMO_CALLS_PER_HOUR` / `DEMO_CALLS_PER_DAY` | 100 / 300 / 2000 | Tool-call limits: per link, and across all links |
| `DEMO_DENY_JTI` | – | Comma-separated link ids to revoke |

</details>

## Updating

Pull the latest image and redeploy (in Dockhand or Portainer, redeploy the stack with "pull image" ticked; on the command line, `docker compose pull && docker compose up -d`). If you run it with Python, use `pip install --upgrade git+https://github.com/IanWesterGitHub/airframes-mcp`. Then start a **new chat** in your AI app, because existing chats keep the tool list they started with. If the app still shows the old tools, disconnect and reconnect the connector, or restart the app.

## Roadmap

The roadmap lives in GitHub Issues: **[open issues labelled `roadmap`](https://github.com/IanWesterGitHub/airframes-mcp/issues?q=is%3Aissue+is%3Aopen+label%3Aroadmap)**. Currently planned:

- [#34](https://github.com/IanWesterGitHub/airframes-mcp/issues/34) Watchlist: tell me when an aircraft appears
- [#35](https://github.com/IanWesterGitHub/airframes-mcp/issues/35) Daily station digest: what did my station hear?
- [#36](https://github.com/IanWesterGitHub/airframes-mcp/issues/36) Aircraft flight history
- [#37](https://github.com/IanWesterGitHub/airframes-mcp/issues/37) More position report formats

Ideas, bug reports and pull requests are welcome: please [open an issue](https://github.com/IanWesterGitHub/airframes-mcp/issues/new). If you'd like to work on the code, see [CONTRIBUTING.md](CONTRIBUTING.md). A 👍 on an existing roadmap issue helps decide what comes next. Requests that are already on the roadmap are closed as duplicates of the roadmap issue, so follow that one for progress.

## Live API checks

Every day at 05:23 UTC, a scheduled GitHub Actions job (`.github/workflows/live.yml`) checks the real Airframes API:

1. **Spec check** (`scripts/check_spec.py`): compares Airframes' published OpenAPI spec with the list of endpoints, parameters and fields this server relies on, and fails if any have gone. Additions are reported for information.
2. **Live tests** (`tests/live/`): about 15 real calls checking response shapes, filters (`until`, `exclude_labels`, `before_id`, text search), that the position decoders still match current traffic, and that `find_flight` and the station tools work end to end.

Live test requests that time out are retried. If either fails, the job opens an `api-change` issue (or comments on the existing one) and closes it automatically once the checks pass again. The issue's title and first line say whether Airframes was just slow (requests kept timing out) or the API may have changed.

## Support this project

airframes-mcp is free to use. If you find it useful, you can buy me a coffee to help with development and hosting costs:

[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-FFDD00?logo=buymeacoffee&logoColor=black)](https://buymeacoffee.com/iangwebster)

Donations support this project only. They don't go to Airframes.io or its feeders.

## Credits

Message decoding uses Airframes' open-source [ACARS decoder](https://github.com/airframesio/acars-decoder-typescript) (`@airframes/acars-decoder`, MIT licence), bundled in the Docker image.

## Licence

MIT. See [LICENSE](LICENSE).
