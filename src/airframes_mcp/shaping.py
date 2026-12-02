"""Helpers that trim Airframes API objects down to what's useful in a chat.

The API returns rich, deeply nested objects (a flight embeds its airframe, airline,
events and messages). Passing all of that to a model wastes context, so tools pick
fields explicitly and nested objects are reduced to their identifying keys.
"""

from __future__ import annotations

from typing import Any, Iterable

# For nested objects, keep only the keys that identify them.
_IDENTIFYING_KEYS = ("id", "ident", "tail", "icao", "iata", "name", "flight", "icaoType")


def ref(obj: Any) -> Any:
    """Reduce a nested object (airline, airport, station...) to its identifying keys."""
    if not isinstance(obj, dict):
        return obj
    out = {k: obj[k] for k in _IDENTIFYING_KEYS if obj.get(k) not in (None, "")}
    return out or None


def pick(obj: dict[str, Any], fields: Iterable[str], nested: Iterable[str] = ()) -> dict[str, Any]:
    """Keep the listed scalar fields, plus listed nested objects reduced with ref()."""
    out: dict[str, Any] = {}
    for k in fields:
        v = obj.get(k)
        if v not in (None, "", [], {}):
            out[k] = v
    for k in nested:
        r = ref(obj.get(k))
        if r:
            out[k] = r
    return out


def clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, int(value)))


# ---- flight numbers and registrations -------------------------------------------

import re as _re

_NON_ALNUM = _re.compile(r"[^A-Z0-9]")
# Airline code + number + optional suffix. The suffix can be two letters for
# alphanumeric ATC callsigns such as easyJet's U245WE / EZY45WE or BA69WL (#33).
_FLIGHT = _re.compile(r"^([A-Z]{3}|[A-Z0-9]{2})(\d{1,4})([A-Z]{0,2})$")

# Callsign prefixes that ground systems and non-airline traffic use with 0000/0001
# (e.g. ZD0000 heartbeats, GS0001, XA0001). Number 0000 is treated as a placeholder for
# any prefix.
_PLACEHOLDER_PREFIXES = {"XA", "XX", "GS", "GR", "AG", "ZD", "ZZ"}


def parse_flight_number(value: Any) -> tuple[str, int, str] | None:
    """Split 'WS2', 'WJA2', 'WS0002', 'BA 173A', 'U2 45WE' into (airline code, number, suffix)."""
    s = _re.sub(r"[\s-]", "", str(value or "").upper())
    m = _FLIGHT.match(s)
    if not m:
        return None
    return m.group(1), int(m.group(2)), m.group(3)


def clean_flight_number(value: Any) -> str | None:
    """Uppercase and drop control/odd characters; None if nothing usable is left."""
    if not value:
        return None
    s = _NON_ALNUM.sub("", str(value).upper())
    return s if parse_flight_number(s) else None


def is_placeholder_flight(value: Any) -> bool:
    """True for non-airline placeholder callsigns such as ZD0000, GS0001, XA0001."""
    p = parse_flight_number(value)
    if not p:
        return True
    code, number, _ = p
    return number == 0 or (number <= 1 and code in _PLACEHOLDER_PREFIXES)


def real_flight_number(value: Any) -> str | None:
    """A cleaned flight number, or None if it's junk or a placeholder."""
    fn = clean_flight_number(value)
    return None if fn is None or is_placeholder_flight(fn) else fn


def flight_key(value: Any) -> str | None:
    """Canonical form for comparing flight numbers: 'BA0173' and 'BA173' -> 'BA173'."""
    p = parse_flight_number(value)
    return f"{p[0]}{p[1]}{p[2]}" if p else None


def norm_tail(value: Any) -> str | None:
    """Registration for comparison: uppercase, no hyphens or spaces ('G-IPDP' == 'GIPDP')."""
    if not value:
        return None
    s = _NON_ALNUM.sub("", str(value).upper())
    return s or None
