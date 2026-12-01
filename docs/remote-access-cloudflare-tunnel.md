# Remote access with a Cloudflare Tunnel

By default airframes-mcp runs on your home network, and Claude reaches it through Claude Desktop on a computer at home. That works on that computer, but not in Claude on the web, on your phone, or in voice mode in the car, and only while the computer is awake.

This guide puts the server behind a **Cloudflare Tunnel** with a token, so you can add it to Claude as a **custom connector** that works everywhere, with no computer at home involved.

```
Claude (web / phone / desktop)
        │  HTTPS + x-api-key header
        ▼
Cloudflare  ──tunnel──►  cloudflared  ──►  airframes-mcp container
                         (your Pi/NAS)      (no ports published)
```

No ports are opened on your router: `cloudflared` connects outwards to Cloudflare.

## What you need

- A domain on Cloudflare (the free plan is fine).
- A Docker host that's always on (a Raspberry Pi 4/5 or a NAS; images are built for amd64 and arm64).
- Optional but recommended: your Airframes API key. Everything here also works without one.

## 1. Create a token

Pick a long random secret, **at least 32 characters**. For example, run this on any Mac or Linux machine:

```bash
openssl rand -base64 36 | tr -d '/+=' | cut -c1-48
```

or use a password manager's generator (letters and digits only). Anyone who has this token can use your server, and your Airframes API key's quota, so treat it like a password.

> If your Docker manager (Dockhand, Portainer, …) can mark variables as secret, decide whether you want to be able to see the value again later. Secret values are usually masked once saved.

## 2. Run the container next to cloudflared

### Option A: you already have a tunnel (cloudflared running in Docker)

Put airframes-mcp on the **same Docker network** as your `cloudflared` container, and don't publish any ports. Replace `my-tunnel-network` with that network's name (`docker inspect <cloudflared-container>` shows it):

```yaml
services:
  airframes-mcp:
    image: ghcr.io/ianwestergithub/airframes-mcp:latest
    container_name: airframes-mcp-public
    restart: unless-stopped
    environment:
      MCP_TRANSPORT: http
      MCP_AUTH_TOKEN: ${MCP_AUTH_TOKEN}
      AIRFRAMES_API_KEY: ${AIRFRAMES_API_KEY}
    networks:
      - my-tunnel-network

networks:
  my-tunnel-network:
    external: true
```

with a `.env` next to it:

```
MCP_AUTH_TOKEN=<your token from step 1>
AIRFRAMES_API_KEY=<your key, or leave empty>
```

### Option B: no tunnel yet

In the Cloudflare dashboard, go to **Zero Trust → Networks → Tunnels → Create a tunnel**, choose **Cloudflared**, name it, and copy the tunnel token shown for the Docker install. Then run both containers together:

```yaml
services:
  airframes-mcp:
    image: ghcr.io/ianwestergithub/airframes-mcp:latest
    container_name: airframes-mcp-public
    restart: unless-stopped
    environment:
      MCP_TRANSPORT: http
      MCP_AUTH_TOKEN: ${MCP_AUTH_TOKEN}
      AIRFRAMES_API_KEY: ${AIRFRAMES_API_KEY}

  cloudflared:
    image: cloudflare/cloudflared:latest
    restart: unless-stopped
    command: tunnel --no-autoupdate run
    environment:
      TUNNEL_TOKEN: ${CLOUDFLARE_TUNNEL_TOKEN}
```

(Containers in the same stack share a network automatically, so no ports are needed here either.)

When it starts, the airframes-mcp log should say:

```
MCP_AUTH_TOKEN set: requests must send the token (X-API-Key, X-Auth-Token, Authorization: Bearer or ?token= in the URL)
Uvicorn running on http://0.0.0.0:8000
```

## 3. Add a public hostname to the tunnel

In **Zero Trust → Networks → Tunnels**, open your tunnel, go to **Public Hostname** (newer dashboards may call it **Published application routes**) and click **Add**:

| Field | Value |
|---|---|
| Subdomain | e.g. `airframes-mcp` |
| Domain | your domain, e.g. `example.com` |
| Path | *(leave empty)* |
| Service type | `HTTP` |
| URL | `airframes-mcp-public:8000` (the container name and port) |

Save. Cloudflare creates the DNS record for you.

## 4. Check it's protected

Open `https://airframes-mcp.example.com/mcp` in a browser. You should get:

```json
{"error": "unauthorized"}
```

and the container log shows `401 Unauthorized`. Without the token, nobody gets in.

## 5. Add it to Claude as a custom connector

1. In Claude, go to **Customize → Connectors → + Add → Add custom connector** (on Team and Enterprise plans an Owner adds it under **Organization settings → Connectors**).
2. **Name:** `Airframes`
3. **URL:** `https://airframes-mcp.example.com/mcp`, then **Continue**.
4. Under **Authentication**, choose **No sign in**.
5. Under **Request headers**, choose **`x-api-key`** and paste your token as the value (just the token, no "Bearer").
6. Click **Add**, then enable it in a chat and try: *"Use Airframes to find flight BA117."*

The connector then works in Claude on the web, the phone apps and Claude Desktop.

## 6. Optional: add it to ChatGPT

ChatGPT's custom MCP servers only offer OAuth, No Authentication or Mixed, with no way to add a request header. So put the token in the URL instead:

1. In ChatGPT, open **Settings → Apps** (custom MCP servers may need Developer mode turned on under **Advanced settings**, depending on your plan) and create a custom MCP server / app.
2. **URL:** `https://airframes-mcp.example.com/mcp?token=<your token>`
3. **Authentication:** **No Authentication**.
4. Create it, then try it in a chat.

On Plus and Pro, custom MCP servers are read-only, which is fine: every tool here only reads.

The trade-off: a token in a URL can end up in logs (Cloudflare, proxies, browser history). The service is read-only, so that's usually acceptable, but if the token leaks, change it (see below) and update both connectors.

## Good to know

- **The first 401 in the logs is normal.** When you add the connector, Claude probes the server before the header is configured, then looks for OAuth settings under `/.well-known/…`. The server answers 404 there on purpose, so Claude offers "No sign in". After that you should only see `200 OK`.
- **Remove any older local setup.** If you previously added airframes-mcp to `claude_desktop_config.json` (stdio or `mcp-remote`), remove that entry once the connector works, or Claude Desktop will show two copies of every tool.
- **Token options.** The server accepts the token as `X-API-Key`, `X-Auth-Token` or `Authorization: Bearer <token>`, or as `?token=<token>` on the URL for clients that can't set headers (such as ChatGPT). Prefer a header when the client supports one.
- **Changing the token.** Update `MCP_AUTH_TOKEN`, redeploy the stack, then edit the connector in Claude and paste the new value.
- **Updating.** Redeploy the stack with "pull" to get the latest image. After a new version adds tools, start a new chat to see them.
- **Security.** The server is read-only and only serves Airframes data, but keep the token private: it protects your API key's quota. To add an extra layer, Cloudflare WAF rules or rate limiting on the hostname work as normal.
