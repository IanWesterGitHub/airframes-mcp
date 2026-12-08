# Adding airframes-mcp to your AI assistant

This page covers the **client side**: how to connect Claude, ChatGPT, Grok or another MCP client to an airframes-mcp server.

You need a running server first:

- **On your own computer or home network:** see [Run it with Docker](../README.md#run-it-with-docker-recommended) in the README.
- **If you want it reachable from anywhere (the web, your phone, car):** put it behind a tunnel with a token, see [Remote access with a Cloudflare Tunnel](remote-access-cloudflare-tunnel.md).
- **Just want to try it?** Use the free 24-hour demo instead: no server needed. See [Try airframes-mcp in 2 minutes](demo.md).

In the examples below, `https://airframes-mcp.example.com` is your public hostname and `<token>` is your `MCP_AUTH_TOKEN`.

## Which method does my client need?

The server accepts the token in two ways:

| Method | How | Use for |
|---|---|---|
| **Request header** (preferred) | `X-API-Key: <token>` (or `X-Auth-Token`, or `Authorization: Bearer <token>`) | Clients that let you add a header: Claude |
| **In the URL** | `https://airframes-mcp.example.com/mcp?token=<token>` | Clients that can't set headers: ChatGPT, Grok |

Use a header when the client supports one. A token in a URL can end up in logs (Cloudflare, proxies, browser history). The service is read-only, so that's usually acceptable, but treat the URL as a secret.

## Claude (web, phone apps, Claude Desktop)

Add it once as a **custom connector**; it then works everywhere you use Claude.

1. In Claude, go to **Customize → Connectors → + → Add custom connector** (on Team and Enterprise plans an Owner adds it under **Organization settings → Connectors**).
2. **Name:** `Airframes`
3. **URL:** `https://airframes-mcp.example.com/mcp`, then **Continue**.
4. Under **Authentication**, choose **No sign in**.
5. Under **Request headers**, choose **`x-api-key`** and paste your token as the value (just the token, no "Bearer").
6. Click **Add**, then enable it in a chat and try: *"Use Airframes to find flight BA117."*

Notes:

- **The first 401 in the server log is normal.** When you add the connector, Claude probes the server before the header is configured, then looks for OAuth settings under `/.well-known/…`. The server answers 404 there on purpose, so Claude offers "No sign in". After that you should see `200 OK`.
- **New tools need a new chat** after an update ([Updating](../README.md#updating)).
- **Remove any older local setup.** If you previously added airframes-mcp to `claude_desktop_config.json`, remove that entry once the connector works, or Claude Desktop shows two copies of every tool.

### Claude Desktop without a public server (local only)

Claude Desktop can start the container itself (stdio, no network or token involved). Add this to `claude_desktop_config.json`:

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

Airframes will soon require a key for every request, so keep the `AIRFRAMES_API_KEY` lines and use your own key ([details](../README.md#do-i-need-an-airframes-api-key)). This setup only works on that computer, while it's awake.

## ChatGPT

ChatGPT's custom MCP servers offer only OAuth, No Authentication or Mixed, with no way to add a request header, so the token goes in the URL.

1. In ChatGPT, open **Settings → Apps** (depending on your plan you may need to turn on Developer mode under **Advanced settings** first) and create a custom MCP server / app.
2. **Name:** `Airframes`
3. **URL:** `https://airframes-mcp.example.com/mcp?token=<token>`
4. **Authentication:** **No Authentication**.
5. Create it, then try it in a chat.

On Plus and Pro, custom MCP servers are read-only. That's fine: every tool here only reads.

## Grok

Grok also takes the token in the URL.

1. In Grok's settings, add a remote MCP server / connector.
2. **URL:** `https://airframes-mcp.example.com/mcp?token=<token>`
3. Leave authentication off (no OAuth, no API key).
4. Save, then try it in a chat.

## Other MCP clients

Any client that supports **remote MCP over Streamable HTTP** should work:

- **Endpoint:** `https://airframes-mcp.example.com/mcp`
- **Auth:** a request header (`X-API-Key`, `X-Auth-Token` or `Authorization: Bearer`) if the client allows it, otherwise `?token=<token>` on the URL.
- If the client insists on OAuth, it won't work: the server doesn't offer an OAuth sign-in.

On your own network with no token set, use `http://<your-host>:8765/mcp` (some clients require HTTPS; a reverse proxy or Tailscale Serve can provide it).

## Changing the token

Update `MCP_AUTH_TOKEN` on the server and redeploy, then update **every** client: the header value in Claude, and the URL in ChatGPT and Grok. Do this straight away if a URL containing the token has been shared or leaked.
