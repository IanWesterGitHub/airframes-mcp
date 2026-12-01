# Deployments

The compose files for the instances the maintainer runs, kept here so they're versioned alongside the code.

| Folder | Where | Notes |
|---|---|---|
| `pi5-public/` | Dockhand stack `airframes-mcp-public` on a Raspberry Pi 5 | Internet-facing via Cloudflare Tunnel, token-protected. See [docs/remote-access-cloudflare-tunnel.md](../docs/remote-access-cloudflare-tunnel.md). |

Secrets live only in each stack's `.env` / Dockhand environment, never in this repository. If you change a stack in Dockhand, update its file here too, or the other way round.
