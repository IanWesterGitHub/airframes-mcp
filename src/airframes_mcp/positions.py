"""Decode aircraft positions from common ACARS / VDL / HFDL message texts.

Each decoder recognises one format and returns a dict with at least lat/lon (decimal
degrees) and "format"; where the format carries them, also altitudeFt, time (HH:MM:SS
UTC), waypoint, next waypoint/ETA, temperature and wind. Only formats confirmed against
real traffic are decoded, and every result is range-checked, so unrecognised text
returns None rather than a guess.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

Decoded = dict[str, Any]


def _dm(hemi: str, deg: str, minutes: str) -> float:
    """Degrees + decimal minutes to signed decimal degrees."""
    value = int(deg) + float(minutes) / 60
    return -value if hemi in "SW" else value


def _tenths(digits: str) -> str:
    """'015' (minutes and tenths) -> '01.5'."""
    return f"{digits[:-1]}.{digits[-1]}"


def _hms(t: str) -> str | None:
    if len(t) == 6 and t.isdigit() and int(t[:2]) < 24 and int(t[2:4]) < 60 and int(t[4:]) < 60:
        return f"{t[:2]}:{t[2:4]}:{t[4:]}"
    if len(t) == 4 and t.isdigit() and int(t[:2]) < 24 and int(t[2:]) < 60:
        return f"{t[:2]}:{t[2:]}:00"
    return None


def _valid(d: Decoded | None) -> Decoded | None:
    if not d:
        return None
    lat, lon = d.get("lat"), d.get("lon")
    if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    if lat == 0 and lon == 0:
        return None
    d["lat"], d["lon"] = round(lat, 4), round(lon, 4)
    return {k: v for k, v in d.items() if v is not None}


# ---- decoders -------------------------------------------------------------------

# ARINC 702-style position report:
# POSN53015W002191,NUGRA,121132,340,TOBID,121949,SOPIT,M52,26257,266
_WPT = r"[A-Z0-9][A-Z0-9/-]{1,12}"   # names (NUGRA), fixes (BAK-03) or coordinates (N54300W020000)
_ARINC_POS = re.compile(
    r"POS([NS])(\d{2})(\d{3})([EW])(\d{3})(\d{3}),(" + _WPT + r")?,(\d{6}),(\d{2,3}),"
    r"(" + _WPT + r")?,(\d{4,6})?,(" + _WPT + r")?,([MP]\d{2,3})?,(\d{5,6})?")


def _arinc_pos(text: str) -> Decoded | None:
    m = _ARINC_POS.search(text)
    if not m:
        return None
    ns, la, lam, ew, lo, lom, wpt, t, fl, nxt, eta, then, temp, wind = m.groups()
    d: Decoded = {
        "format": "arinc-pos",
        "lat": _dm(ns, la, _tenths(lam)), "lon": _dm(ew, lo, _tenths(lom)),
        "time": _hms(t), "altitudeFt": int(fl) * 100, "waypoint": wpt,
        "nextWaypoint": nxt, "nextEta": _hms(eta) if eta else None, "thenWaypoint": then,
    }
    if temp:
        d["temperatureC"] = -int(temp[1:]) if temp[0] == "M" else int(temp[1:])
    if wind:
        d["wind"] = {"directionDeg": int(wind[:3]), "speedKt": int(wind[3:])}
    return d


# POSA1 variant (seen from PIA): POSA1N51550E   116,COWLY  ,190130,328,KONAN  ,191529,,-48,...
_POSA1 = re.compile(
    r"POSA1([NS])(\d{2})(\d{3})([EW])\s*(\d{1,6}),\s*(" + _WPT + r")?\s*,(\d{6}),(\d{2,3}),"
    r"\s*(" + _WPT + r")?\s*,(\d{4,6})?,[^,]*,\s*(-?\d{1,3})?")


def _posa1(text: str) -> Decoded | None:
    m = _POSA1.search(text)
    if not m:
        return None
    ns, la, lam, ew, lon_digits, wpt, t, fl, nxt, eta, temp = m.groups()
    lon6 = lon_digits.rjust(6, "0")
    d: Decoded = {"format": "pos-a1", "lat": _dm(ns, la, _tenths(lam)),
                  "lon": _dm(ew, lon6[:3], _tenths(lon6[3:])), "time": _hms(t),
                  "altitudeFt": int(fl) * 100, "waypoint": wpt, "nextWaypoint": nxt,
                  "nextEta": _hms(eta) if eta else None}
    if temp:
        d["temperatureC"] = int(temp)
    return d


# KLM / Air France-KLM free text: (POS-KLM743  -5132N00031W/114544 F280
_POS_DASH = re.compile(r"\(POS-([A-Z0-9]+)\s+-(\d{2})(\d{2})([NS])(\d{3})(\d{2})([EW])/(\d{4,6})\s+F(\d{3})")


def _pos_dash(text: str) -> Decoded | None:
    m = _POS_DASH.search(text)
    if not m:
        return None
    cs, la, lam, ns, lo, lom, ew, t, fl = m.groups()
    d: Decoded = {"format": "pos-report", "callsign": cs, "lat": _dm(ns, la, lam),
                  "lon": _dm(ew, lo, lom), "time": _hms(t), "altitudeFt": int(fl) * 100}
    fuel = re.search(r"FUEL\s+([\d.]+)", text)
    mach = re.search(r"\bM(0\.\d+)", text)
    if fuel:
        d["fuel"] = float(fuel.group(1))
    if mach:
        d["mach"] = float(mach.group(1))
    return d


# Label 16 style: N52534W002142,32198,121240,...
_L16 = re.compile(r"(?:^|\s)([NS])(\d{2})(\d{3})([EW])(\d{3})(\d{3}),(\d{3,5}),(\d{6})")


def _label16(text: str) -> Decoded | None:
    m = _L16.search(text)
    if not m:
        return None
    ns, la, lam, ew, lo, lom, alt, t = m.groups()
    return {"format": "label16", "lat": _dm(ns, la, _tenths(lam)),
            "lon": _dm(ew, lo, _tenths(lom)), "altitudeFt": int(alt), "time": _hms(t)}


# Flight status: FST01EGLLKJFKN521379W0033926318 (decimal degrees x 10^4, then FL)
_FST = re.compile(r"FST01([A-Z]{4})([A-Z]{4})([NS])(\d{6})([EW])(\d{7})(\d{3})")


def _fst(text: str) -> Decoded | None:
    m = _FST.search(text)
    if not m:
        return None
    dep, arr, ns, la, ew, lo, fl = m.groups()
    lat = int(la) / 10000 * (-1 if ns == "S" else 1)
    lon = int(lo) / 10000 * (-1 if ew == "W" else 1)
    return {"format": "fst", "lat": lat, "lon": lon, "altitudeFt": int(fl) * 100,
            "from": dep, "to": arr}


# CPDLC / ADS-C logon (AFN): /FPON52015W000335
_FPO = re.compile(r"/FPO([NS])(\d{2})(\d{3})([EW])(\d{3})(\d{3})")


def _fpo(text: str) -> Decoded | None:
    m = _FPO.search(text)
    if not m:
        return None
    ns, la, lam, ew, lo, lom = m.groups()
    d: Decoded = {"format": "afn-logon", "lat": _dm(ns, la, _tenths(lam)),
                  "lon": _dm(ew, lo, _tenths(lom))}
    t = re.search(r",(\d{6})/FPO", text)
    if t:
        d["time"] = _hms(t.group(1))
    return d


# Position report: PR01114313N5131.0W00108.0
_PR = re.compile(r"PR\d{2}(\d{6})([NS])(\d{2})(\d{2}\.\d)([EW])(\d{3})(\d{2}\.\d)")


def _pr(text: str) -> Decoded | None:
    m = _PR.search(text)
    if not m:
        return None
    t, ns, la, lam, ew, lo, lom = m.groups()
    return {"format": "pr", "lat": _dm(ns, la, lam), "lon": _dm(ew, lo, lom), "time": _hms(t)}


# Austrian-style label 1L: 000000660N52186W003285,120944360RESNO
_L1L = re.compile(r"\d{9}([NS])(\d{2})(\d{3})([EW])(\d{3})(\d{3}),(\d{6})\d{3}([A-Z]{2,5})")


def _label1l(text: str) -> Decoded | None:
    m = _L1L.match(text.strip())
    if not m:
        return None
    ns, la, lam, ew, lo, lom, t, wpt = m.groups()
    return {"format": "label1L", "lat": _dm(ns, la, _tenths(lam)),
            "lon": _dm(ew, lo, _tenths(lom)), "time": _hms(t), "waypoint": wpt}


DECODERS: list[tuple[set[str] | None, Callable[[str], Decoded | None]]] = [
    (None, _arinc_pos),
    (None, _posa1),
    (None, _pos_dash),
    ({"16"}, _label16),
    ({"15"}, _fst),
    (None, _fpo),
    ({"83"}, _pr),
    ({"1L"}, _label1l),
]


def decode_position(text: Any, label: Any = None) -> Decoded | None:
    """Decode a position from a message's text, or None if no known format matches."""
    if not text:
        return None
    t = str(text).upper()
    for labels, decoder in DECODERS:
        if labels is not None and label not in labels:
            continue
        try:
            d = _valid(decoder(t))
        except (ValueError, IndexError):
            d = None
        if d:
            return d
    return None


def report_time(decoded: Decoded, message_ts: Any) -> str | None:
    """Combine a decoded HH:MM:SS with the message's date (handling midnight rollover)."""
    hms = decoded.get("time")
    if not hms or not message_ts:
        return None
    try:
        msg = datetime.fromisoformat(str(message_ts).replace("Z", "+00:00")).astimezone(timezone.utc)
        h, m, s = (int(x) for x in hms.split(":"))
    except ValueError:
        return None
    at = msg.replace(hour=h, minute=m, second=s, microsecond=0)
    if at - msg > timedelta(hours=12):
        at -= timedelta(days=1)
    elif msg - at > timedelta(hours=12):
        at += timedelta(days=1)
    return at.isoformat().replace("+00:00", "Z")
