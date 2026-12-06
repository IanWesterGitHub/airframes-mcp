# Try airframes-mcp in 2 minutes

You can try airframes-mcp for free without installing anything. Get a free demo link, add it to your AI assistant, and ask about aircraft, flights and the ACARS messages they send, using live data from the [Airframes.io](https://airframes.io) volunteer feeder network.

**→ [airframes.trybyte.dev](https://airframes.trybyte.dev)**

- **No sign-up:** no account needed, no email address required.
- **Works with:** Claude (web, desktop and phone), ChatGPT, Grok and any other AI app that supports remote MCP servers.
- **Free:** each link lasts **24 hours** and allows **100 lookups**.

> This is an **unofficial** demo of an open-source project. It isn't affiliated with or endorsed by Airframes.io.

## 1. Get your link

Open [airframes.trybyte.dev](https://airframes.trybyte.dev), wait for the Cloudflare check to show **Success!**, and then click **Get my 24-hour link**. Copy the link it gives you. It looks like this:

```
https://airframes.trybyte.dev/mcp?token=afd1.eyJ2Ijo...
```

Treat the link like a password for the next 24 hours: anyone who has it can use your 100 lookups.

## 2. Add it to your AI assistant

### Claude (web, desktop or phone)

1. Open **Customize → Connectors → + → Add custom connector**.
2. Name it `Airframes demo` and paste your link as the URL.
3. Leave authentication as **No sign in** and click **Add**.
4. Start a new chat and make sure the connector is switched on in the chat's tools menu.

Connectors added on the web also appear in the Claude desktop and phone apps.

### ChatGPT

1. Open **Settings → Apps**. On some plans you first need to turn on **Developer mode** under Advanced settings.
2. Create a custom MCP server, paste your link as the URL and choose **No Authentication**.

### Grok

1. In settings, add a remote MCP server (connector).
2. Paste your link as the URL, with no OAuth or API key.

### Other MCP clients

The demo works with most AI apps and developer tools that let you add your own **remote MCP server** (sometimes called a connector, custom app or integration). In the app's settings, look for support for remote MCP over **Streamable HTTP**. Examples include VS Code with GitHub Copilot (agent mode), Cursor, Claude Code and Gemini CLI.

1. Add a new remote (HTTP) MCP server and name it `Airframes demo`. If the app asks you to choose between **Streamable HTTP** and **SSE**, choose Streamable HTTP: the older SSE option won't connect.
2. Paste your link as the URL.
3. Choose no sign-in (no OAuth). If the app asks for a header instead, use `https://airframes.trybyte.dev/mcp` as the URL and send the code after `token=` as an `X-API-Key` or `Authorization: Bearer` header.

It won't work in apps that only run **local** MCP servers on your own computer, apps that insist on an OAuth sign-in, or apps with no option to add your own server.

More detail on each app is in [the client guide](clients.md).

## 3. Ask away

Some ideas to start with:

- "What's flying within 30 miles of Manchester right now?"
- "What's arriving at Heathrow in the next hour?"
- "Find flight BA117 and show me its route and latest position."
- "What has G-VNEW been sending today? Decode the messages."
- "Any military aircraft heard in the last hour?"
- "Any emergency or medical messages on the network today?"
- "How is feeder station CRANAGE01 doing today?"

You don't need to know the tool names: ask in plain English and the assistant picks the right one. The [tools table in the README](../README.md#tools) lists everything it can do.

## Limits

| | |
|---|---|
| Link lifetime | 24 hours from when you get it |
| Lookups per link | 100 (each tool call is one lookup; a single question can use several) |
| Shared limits | The demo also has hourly and daily limits shared by everyone, so it may occasionally say it's busy |
| Large searches | Very large searches may be cut short |

When a link runs out or expires, your AI assistant will tell you. Get a fresh link from [airframes.trybyte.dev](https://airframes.trybyte.dev) and replace the old one in your connector settings.

## Privacy

- **No account:** you don't need an account or an email address, and the page sets no cookies of its own. The bot check is provided by Cloudflare Turnstile.
- **Your link:** the code after `token=` is what lets you in, and it expires by itself after 24 hours. It isn't saved anywhere when it's created: there's no copy and no list of links. The demo server never writes it to its logs; wherever it would appear, it's replaced with `[redacted]`.
- **What is logged:** to keep the demo running and stop abuse, the demo server logs the time and IP address of each request, and the lookups it makes to Airframes.io on your behalf (for example, an aircraft registration you asked about). It doesn't see your conversation with your AI assistant, only the lookups. Logs are size-limited and older entries are deleted automatically.

## Troubleshooting

| What you see | What to do |
|---|---|
| "This demo URL is missing, invalid or has expired" | The link is more than 24 hours old, or wasn't pasted in full. Get a new one. |
| "This demo token has used all 100 of its tool calls" | Get a new link from the demo page, or [run your own copy](../README.md#run-it-with-docker-recommended) for unlimited use. |
| "The airframes-mcp demo is busy right now" | The shared hourly or daily limit has been reached. Try again later. |
| The assistant doesn't use the tools | Check the connector is switched on in that chat, and start a new chat after adding it. |
| The assistant describes old or missing features | Some apps keep their own copy of a server's tool list. Disconnect and reconnect the connector, then start a new chat. |
| "Live traffic" questions don't work | `What's flying near…` and airport arrivals/departures depend on the Airframes API and may occasionally be unavailable. Everything else still works. |

## Want more?

The demo is designed to be a taster so you can try the MCP before deciding if you want to implement it fully. To get unlimited use with your own Airframes API key, run airframes-mcp yourself. Setup with Docker or Python is simple and takes a few minutes:

- [Run it with Docker](../README.md#run-it-with-docker-recommended) (a Raspberry Pi or NAS is fine)
- [Reach it from anywhere with a Cloudflare Tunnel](remote-access-cloudflare-tunnel.md)
- [Add it to Claude, ChatGPT, Grok and others](clients.md)

Feedback and ideas are welcome as [GitHub issues](https://github.com/IanWesterGitHub/airframes-mcp/issues).
