"""Alert detection (acarshub-style keyword alerts) across Airframes messages."""

from __future__ import annotations

import asyncio
import re
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer

from airframes_mcp.client import AirframesClient, AirframesError
from airframes_mcp.shaping import clamp
from airframes_mcp.tools import READ_ONLY
from airframes_mcp.tools.airframes import resolve_airframe
from airframes_mcp.tools.messages import (
    LINK_LABELS, WindowError, dedupe, excluder, fetch_raw_messages, group_by_flight_fn,
    link_filter, resolve_window, summarise_message, window_out, with_exclusions,
)

# Default alert keywords by category. Matched as whole words, case-insensitive.
CATEGORIES: dict[str, list[str]] = {
    "emergency": ["MAYDAY", "PAN PAN", "EMERGENCY", "SQUAWK 7700"],
    "medical": ["MEDICAL", "DOCTOR", "PARAMEDIC", "AMBULANCE", "DEFIBRILLATOR"],
    "diversion": ["DIVERT", "DIVERTING", "DIVERSION", "DIVERTED"],
    "fire_smoke": ["FIRE", "SMOKE", "FUMES", "BURNING SMELL"],
    "security": ["POLICE", "UNRULY", "DISRUPTIVE", "BOMB", "HIJACK", "SQUAWK 7500"],
    "weather": ["SEVERE TURB", "SEVERE TURBULENCE", "WINDSHEAR"],
}

KEYWORD_PAGES = 2       # per keyword: up to 200 rows
CONCURRENCY = 4


def _pattern(word: str) -> re.Pattern[str]:
    parts = [re.escape(p) for p in word.upper().split()]
    return re.compile(r"(?<![A-Z0-9])" + r"\s+".join(parts) + r"(?![A-Z0-9])")


def _keywords(categories: list[str] | None, keywords: str | None) -> dict[str, str]:
    """keyword -> category. Custom keywords replace the defaults."""
    if keywords and keywords.strip():
        return {k.strip().upper(): "custom" for k in keywords.split(",") if k.strip()}
    chosen = categories or list(CATEGORIES)
    out: dict[str, str] = {}
    for cat in chosen:
        for word in CATEGORIES.get(cat, []):
            out[word] = cat
    return out


def register(mcp: MCPServer, api: AirframesClient) -> None:
    @mcp.tool(annotations=READ_ONLY)
    async def find_alerts(
        station: str | None = None,
        aircraft: str | None = None,
        categories: list[Literal["emergency", "medical", "diversion", "fire_smoke", "security",
                                 "weather"]] | None = None,
        keywords: str | None = None,
        military: Literal["all", "military", "civil"] = "all",
        hours: int = 24,
        minutes: int | None = None,
        since: str | None = None,
        until: str | None = None,
        limit: int = 20,
        group_by_flight: bool = True,
        exclude_labels: str | None = None,
        exclude_text: str | None = None,
    ) -> dict[str, Any]:
        """Find alert-worthy ACARS messages (acarshub style): emergencies, medical events,
        diversions, fire/smoke, security and severe weather. Searches the whole network,
        or one station or aircraft, and says which keywords each message matched.

        Args:
            station: Only messages heard by this station (id or ident, e.g. "CRANAGE01").
                Leave empty to search all of Airframes.
            aircraft: Only this aircraft (registration or ICAO hex).
            categories: Which default keyword groups to use (default: all of emergency,
                medical, diversion, fire_smoke, security, weather).
            keywords: Your own comma-separated keywords instead of the defaults,
                e.g. "OXYGEN,PAX DISTURBANCE".
            military: "military", "civil" or "all" (default).
            hours / minutes / since / until: Time window (default last 24 hours, UTC).
            limit: Maximum flights (when grouped) or messages to return (1-50, default 20).
            group_by_flight: One entry per flight with its matches (default true).
            exclude_labels: Comma-separated labels to ignore, e.g. "C1" (dangerous-goods
                summaries, which often say "MEDICAL USE").
            exclude_text: Comma-separated phrases that rule a message out, e.g. "MEDICAL USE".

        Matching is whole-word and case-insensitive ("PAN PAN" won't match "COMPANY").
        Mentions aren't always incidents: crews discuss diversion airports and medical
        kits routinely, so read the message text before drawing conclusions.
        """
        words = _keywords(categories, keywords)
        if not words:
            return {"found": False, "error": "No keywords to search for."}
        try:
            start, end = resolve_window(hours, minutes, since, until)
            base: dict[str, Any] = {"aircraft": None if military == "all" else military}
            scope: dict[str, Any] = {}
            if station:
                from airframes_mcp.tools.stations import resolve_station
                st = await resolve_station(api, station)
                if not isinstance(st, dict) or not st.get("id"):
                    return {"found": False, "error": f"Station '{station}' not found."}
                base["station_ids"] = st["id"]
                scope["station"] = st.get("ident")
            if aircraft:
                af, _, _ = await resolve_airframe(api, aircraft)
                if not af:
                    return {"found": False, "error": f"Aircraft '{aircraft}' not in the Airframes database."}
                base["airframe_ids"] = af.get("id")
                scope["aircraft"] = af.get("tail") or af.get("icao")

            sem = asyncio.Semaphore(CONCURRENCY)

            async def search(word: str):
                async with sem:
                    return await fetch_raw_messages(
                        api, with_exclusions(link_filter({**base, "text": word}, False), exclude_labels),
                        max_pages=KEYWORD_PAGES, since=start, until=end)

            results = await asyncio.gather(*(search(w) for w in words), return_exceptions=True)
        except (AirframesError, WindowError) as e:
            return {"found": False, "error": str(e)}

        errors = [str(r) for r in results if isinstance(r, Exception)]
        if errors and len(errors) == len(results):
            return {"found": False, "error": errors[0]}
        truncated_words = [w for w, r in zip(words, results)
                           if not isinstance(r, Exception) and r[1]]

        # Combine, keep each raw message once, then confirm whole-word matches.
        patterns = {w: _pattern(w) for w in words}
        drop = excluder(exclude_text)
        seen: set[Any] = set()
        hits: list[dict[str, Any]] = []
        for r in results:
            if isinstance(r, Exception):
                continue
            for raw in r[0]:
                if raw.get("id") in seen or raw.get("label") in LINK_LABELS or drop(raw):
                    continue
                seen.add(raw.get("id"))
                text = str(raw.get("text") or "").upper()
                matched = [w for w, p in patterns.items() if p.search(text)]
                if not matched:
                    continue
                msg = summarise_message(raw)
                msg["matched"] = matched
                msg["categories"] = sorted({words[w] for w in matched})
                hits.append(msg)
        hits.sort(key=lambda m: str(m.get("timestamp") or ""), reverse=True)
        merged = dedupe(hits)

        by_category: dict[str, int] = {}
        for m in merged:
            for c in m["categories"]:
                by_category[c] = by_category.get(c, 0) + 1

        n = clamp(limit, 1, 50)
        result: dict[str, Any] = {
            "found": bool(merged),
            "scope": scope or {"network": "all of Airframes"},
            "window": window_out(start, end),
            "keywordsSearched": len(words),
            "alertMessages": len(merged),
            "byCategory": by_category,
        }
        if group_by_flight:
            groups = group_by_flight_fn(merged)
            for g in groups:
                g["categories"] = sorted({c for msg in g["messages"] for c in msg.get("categories", [])})
            result["flights"] = groups[:n]
        else:
            result["messages"] = merged[:n]
        if truncated_words:
            result["note"] = ("Very common keywords hit the per-keyword limit (most recent 200 "
                              f"messages): {', '.join(truncated_words)}. Narrow the window or add a "
                              "station to see older matches.")
        if errors:
            result["partialErrors"] = errors[:3]
        return result
