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
