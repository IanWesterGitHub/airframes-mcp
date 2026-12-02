"""Origin/destination for a flight when the Airframes flight record doesn't carry them (#15).

Two sources, in order of trust:

1. The flight's own events. Airframes decodes flight plans (FPL), FMS route plans (ROUTE),
   progress reports (PRG) and OOOI reports (OFF/ON...) into events whose details name the
   departure and arrival airports. The flight record often has only one of the two, so the
   other can usually be filled from here. If the arrival airport changes over the flight
   (a diversion or a re-plan) the changes are listed.
2. The message text, for flights with no such events. Only anchored, well-known layouts:
   - ARINC 702 flight plans: ":DA:EGLL:AA:KJFK"
   - the flight number followed by an origin/destination pair: "DL1555KORFKDTW"
   - the registration followed by a pair: "G-ZBLJ KSEAEGLL"
   - Airbus maintenance reports: "CCN373NW,DEC02,111327,KDCA,KDTW,2869"
   - free-text headers: "021130 KDCA KDTW" (day/time, then the pair, at the start)
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any, Iterable

# ICAO airport codes: four letters; no region starts with I, J, Q or X.
_ICAO = r"[A-HK-PR-WYZ][A-Z]{3}"
ICAO_RE = re.compile(rf"^{_ICAO}$")
_FPN = re.compile(rf":DA:({_ICAO}):AA:({_ICAO})")
_HEADER = re.compile(rf"^\s*\d{{6}} ({_ICAO}) ({_ICAO})")

_DEP_KEYS = ("departure_airport", "departure", "origin")
_ARR_KEYS = ("arrival_airport", "arrival", "destination")


def _airport(value: Any) -> str | None:
    if isinstance(value, str):
        v = value.strip().upper()
        if ICAO_RE.match(v):
            return v
    return None


def _first(details: dict[str, Any], keys: Iterable[str]) -> str | None:
    for k in keys:
        a = _airport(details.get(k))
        if a:
            return a
    return None


def route_from_events(events: Any) -> dict[str, Any]:
    """Latest departure/arrival named in the flight's events, plus any arrival changes."""
    rows = [e for e in (events or []) if isinstance(e, dict) and isinstance(e.get("details"), dict)]
    rows.sort(key=lambda e: str(e.get("eventAt") or e.get("createdAt") or ""))
    dep = arr = None
    changes: list[dict[str, Any]] = []
    for e in rows:
        d = e["details"]
        dep = _first(d, _DEP_KEYS) or dep
        a = _first(d, _ARR_KEYS)
        if a and a != arr:
            if arr:
                changes.append({"from": arr, "to": a, "at": e.get("eventAt"), "event": e.get("code")})
            arr = a
    out: dict[str, Any] = {}
    if dep:
        out["departure"] = dep
    if arr:
        out["arrival"] = arr
    if changes:
        out["arrivalChanges"] = changes
    return out


def _variants(flight_numbers: Iterable[Any]) -> list[str]:
    out = set()
    for f in flight_numbers:
        if isinstance(f, str) and len(f.strip()) >= 3:
            out.add(f.strip().upper())
            out.add(f.strip().upper().replace("-", ""))   # tails are often written without it
    return sorted(out, key=len, reverse=True)


def route_from_texts(rows: Iterable[dict[str, Any]], flight_numbers: Iterable[Any] = (),
                     tails: Iterable[Any] = ()) -> dict[str, Any]:
    """Origin/destination from message text. The newest match wins (so a re-filed plan
    after a diversion is preferred); `seen` counts the messages that agree with it."""
    patterns: list[tuple[str, re.Pattern]] = [("flight plan", _FPN)]
    for fn in _variants(flight_numbers):
        patterns.append(("flight number", re.compile(rf"(?<![A-Z]){re.escape(fn)} ?({_ICAO}) ?({_ICAO})")))
    for tail in _variants(tails):
        t = re.escape(tail)
        patterns.append(("registration", re.compile(rf"(?<![A-Z]){t}\s+({_ICAO})({_ICAO})")))
        patterns.append(("maintenance report",
                         re.compile(rf"{t},[A-Z]{{3}}\d{{2}},\d{{6}},({_ICAO}),({_ICAO})")))
    patterns.append(("message header", _HEADER))
    found: list[tuple[str, str, str, str]] = []   # (timestamp, dep, arr, basis)
    for m in rows:
        text = m.get("text")
        if not isinstance(text, str) or len(text) < 8:
            continue
        up = text.upper()
        for basis, pat in patterns:
            hit = pat.search(up)
            if hit and hit.group(1) != hit.group(2):
                found.append((str(m.get("timestamp") or ""), hit.group(1), hit.group(2), basis))
                break
    if not found:
        return {}
    found.sort()
    _, dep, arr, basis = found[-1]
    seen = Counter((d, a) for _, d, a, _ in found)[(dep, arr)]
    return {"departure": dep, "arrival": arr, "basis": basis, "seen": seen}
