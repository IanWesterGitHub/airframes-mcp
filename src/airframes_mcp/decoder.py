"""ACARS message decoding with Airframes' open-source decoder (#5).

Airframes' /v1/acars/decode endpoint needs a full-scope key, so instead the image bundles
@airframes/acars-decoder (MIT, the decoder Airframes and acarshub use) and runs it with
Node: decoder/decode.mjs reads a JSON array of {label, text} on stdin and writes the
results. Works without an API key. If Node or the bridge is missing (e.g. a plain pip
install), decoding reports itself unavailable instead of failing.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
from pathlib import Path
from typing import Any

TIMEOUT_S = 15
MAX_BATCH = 200


def bridge_path() -> Path | None:
    candidates = [os.environ.get("AIRFRAMES_DECODER"),
                  Path(__file__).resolve().parents[2] / "decoder" / "decode.mjs",
                  "/app/decoder/decode.mjs"]
    for c in candidates:
        if c and Path(c).is_file():
            return Path(c)
    return None


def available() -> tuple[bool, str | None]:
    if not shutil.which("node"):
        return False, "Decoding needs Node.js, which isn't installed here (the Docker image includes it)."
    p = bridge_path()
    if not p or not (p.parent / "node_modules" / "@airframes" / "acars-decoder").is_dir():
        return False, "The decoder isn't installed (run 'npm ci' in the decoder folder, or use the Docker image)."
    return True, None


async def decode_many(messages: list[dict[str, Any]]) -> list[dict[str, Any] | None]:
    """Decode [{label, text}] in one Node run. Returns one result per input (None if the
    decoder is unavailable or failed)."""
    ok, _ = available()
    if not ok or not messages:
        return [None] * len(messages)
    batch = [{"label": str(m.get("label") or ""), "text": str(m.get("text") or "")} for m in messages[:MAX_BATCH]]
    try:
        proc = await asyncio.create_subprocess_exec(
            "node", str(bridge_path()), stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, _ = await asyncio.wait_for(proc.communicate(json.dumps(batch).encode()), TIMEOUT_S)
        results = json.loads(out.decode() or "[]")
    except (OSError, asyncio.TimeoutError, ValueError):
        return [None] * len(messages)
    if not isinstance(results, list):
        return [None] * len(messages)
    results += [None] * (len(messages) - len(results))
    return results


def tidy(result: dict[str, Any] | None) -> dict[str, Any] | None:
    """Compact form for attaching to a message: only when something was decoded."""
    if not result or not result.get("decoded"):
        return None
    fields = [{"label": i.get("label"), "value": i.get("value")} for i in result.get("items") or []
              if i.get("label") and i.get("value") not in (None, "")]
    out = {"description": result.get("description"),
           "level": (result.get("decoder") or {}).get("level"), "fields": fields}
    if result.get("remaining"):
        out["undecodedText"] = str(result["remaining"])[:300]
    return out


async def attach_decoded(messages: list[dict[str, Any]]) -> str | None:
    """Add a 'decoded' block to each message the decoder understands. Returns a note if
    decoding isn't available."""
    ok, why = available()
    if not ok:
        return why
    todo = [m for m in messages if isinstance(m.get("text"), str) and m["text"].strip()]
    for m, r in zip(todo, await decode_many(todo)):
        d = tidy(r)
        if d:
            m["decoded"] = d
    return None
