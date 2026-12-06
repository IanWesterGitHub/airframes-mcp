"""Optional "busy" alerts to a Discord or Slack webhook.

Set BUSY_ALERT_WEBHOOK to a Discord (or Slack) incoming-webhook URL and the server posts a
short message when it starts turning requests away: the demo's shared limit is reached, the
server's own cap on Airframes requests is hit, or Airframes rate-limits it. Each kind of
alert is sent at most once per BUSY_ALERT_COOLDOWN_MIN minutes (default 30). Messages never
include tokens, links or what anyone asked.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time

import httpx

log = logging.getLogger(__name__)

_last_sent: dict[str, float] = {}
_tasks: set[asyncio.Task] = set()


def _cooldown_s() -> float:
    try:
        return max(0.0, float(os.environ.get("BUSY_ALERT_COOLDOWN_MIN", "30"))) * 60
    except ValueError:
        return 1800.0


def busy(kind: str, detail: str) -> None:
    """Queue a busy alert of this kind, unless one was sent recently or no webhook is set."""
    url = os.environ.get("BUSY_ALERT_WEBHOOK", "").strip()
    if not url:
        return
    now = time.monotonic()
    last = _last_sent.get(kind)
    if last is not None and now - last < _cooldown_s():
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    _last_sent[kind] = now
    name = os.environ.get("BUSY_ALERT_NAME", "airframes-mcp").strip() or "airframes-mcp"
    text = f"⚠️ {name} is busy: {detail}"
    task = loop.create_task(_post(url, text))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def _post(url: str, text: str) -> None:
    payload = {"text": text} if "hooks.slack.com" in url else {"content": text}
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.post(url, json=payload)
            if resp.status_code >= 400:
                log.warning("Busy alert webhook returned HTTP %s", resp.status_code)
    except httpx.HTTPError as e:
        log.warning("Busy alert webhook failed: %s", e.__class__.__name__)
