"""Check Airframes' published OpenAPI spec still has everything airframes-mcp relies on.

Usage: python scripts/check_spec.py [path-or-url-to-openapi.yaml]

Exits 1 (and lists what's missing) if an endpoint, parameter or response field we use
has disappeared. Also reports, for information, anything added to or removed from
those endpoints and schemas since the snapshot in scripts/spec_snapshot.json, so new
capabilities get noticed too. Writes a Markdown report to $GITHUB_STEP_SUMMARY when set.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from pathlib import Path

import yaml

SPEC_URL = "https://raw.githubusercontent.com/airframesio/docs/main/api/openapi.yaml"
SNAPSHOT = Path(__file__).with_name("spec_snapshot.json")

# Endpoint -> query/path parameters we send.
ENDPOINTS: dict[str, list[str]] = {
    "/v1/messages": ["since", "until", "limit", "before_id", "text", "labels", "exclude_labels",
                     "station_ids", "airframe_ids", "flight_id", "aircraft"],
    "/v1/flights": ["limit"],
    "/v1/flights/live": ["limit"],
    "/v1/flights/active": [],
    "/v1/flights/{id}": [],
    "/v1/airframes/tail/{tail}": [],
    "/v1/airframes/icao/{icao}": [],
    "/v1/airlines/iata/{iata}": [],
    "/v1/airlines/icao/{icao}": [],
    "/v1/stations": [],
    "/v1/stations/{id}": [],
    "/v1/stations/ident/{ident}": [],
    "/v1/stations/{id}/feeds": [],
    "/v1/stations/{id}/coverage": ["timeFilter"],
}

# Schema -> response fields we read.
SCHEMAS: dict[str, list[str]] = {
    "Message": ["id", "timestamp", "tail", "flightNumber", "label", "text", "sourceType",
                "frequency", "level", "station", "flight", "airframe", "latitude", "longitude"],
    "Flight": ["id", "flight", "flightIcao", "flightIata", "status", "phase", "latitude",
               "longitude", "altitude", "track", "groundSpeed", "groundSpeedAt", "positions",
               "events", "airframe", "airline", "departingAirport", "destinationAirport"],
    "FlightPosition": ["latitude", "longitude", "createdAt"],
    "Airframe": ["id", "tail", "icao", "icaoType", "owner", "military", "faaPia", "faaLadd"],
    "Airline": ["icao", "iata", "name"],
    "Station": ["id", "ident", "type", "status", "latitude", "longitude", "useFuzzedLocation",
                "lastReportAt", "messagesCount", "sourceType", "sourceApplication"],
    "LiveFlightDto": ["flightIata", "flightIcao", "tail", "hex", "dbId", "position"],
}


def load(source: str) -> dict:
    if source.startswith("http"):
        with urllib.request.urlopen(source, timeout=30) as r:  # noqa: S310 (fixed URL)
            return yaml.safe_load(r.read())
    return yaml.safe_load(Path(source).read_text())


def extract(spec: dict) -> dict:
    """The parts of the spec we care about: params per endpoint, fields per schema."""
    out: dict = {"endpoints": {}, "schemas": {}}
    for path in ENDPOINTS:
        op = (spec.get("paths", {}).get(path) or {}).get("get")
        out["endpoints"][path] = None if op is None else sorted(
            p.get("name") for p in op.get("parameters", []) if isinstance(p, dict))
    for name in SCHEMAS:
        sch = spec.get("components", {}).get("schemas", {}).get(name)
        out["schemas"][name] = None if sch is None else sorted((sch.get("properties") or {}).keys())
    return out


def missing(current: dict) -> list[str]:
    problems = []
    for path, params in ENDPOINTS.items():
        have = current["endpoints"][path]
        if have is None:
            problems.append(f"Endpoint removed: GET {path}")
            continue
        problems += [f"Parameter removed: GET {path} ?{p}" for p in params if p not in have]
    for name, fields in SCHEMAS.items():
        have = current["schemas"][name]
        if have is None:
            problems.append(f"Schema removed: {name}")
            continue
        problems += [f"Field removed: {name}.{f}" for f in fields if f not in have]
    return problems


def changes(old: dict, new: dict) -> list[str]:
    notes = []
    for section in ("endpoints", "schemas"):
        for key, items in new[section].items():
            before = set(old.get(section, {}).get(key) or [])
            after = set(items or [])
            if after - before:
                notes.append(f"Added to {key}: {', '.join(sorted(after - before))}")
            if before - after:
                notes.append(f"Removed from {key}: {', '.join(sorted(before - after))}")
    return notes


def main() -> int:
    source = sys.argv[1] if len(sys.argv) > 1 else SPEC_URL
    current = extract(load(source))
    problems = missing(current)
    old = json.loads(SNAPSHOT.read_text()) if SNAPSHOT.exists() else {}
    notes = changes(old, current) if old else []

    lines = ["## Airframes API spec check", ""]
    if problems:
        lines += ["**Breaking: things airframes-mcp relies on have gone:**", ""]
        lines += [f"- {p}" for p in problems]
    else:
        lines.append("All endpoints, parameters and fields airframes-mcp relies on are present.")
    if notes:
        lines += ["", "**Changes since the snapshot (for information):**", ""]
        lines += [f"- {n}" for n in notes]
        lines += ["", "Update the snapshot with `python scripts/check_spec.py --update` once reviewed."]
    report = "\n".join(lines)
    print(report)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(report + "\n")
    return 1 if problems else 0


if __name__ == "__main__":
    if "--update" in sys.argv:
        args = [a for a in sys.argv[1:] if a != "--update"]
        SNAPSHOT.write_text(json.dumps(extract(load(args[0] if args else SPEC_URL)), indent=2) + "\n")
        print(f"Snapshot written to {SNAPSHOT}")
        sys.exit(0)
    sys.exit(main())
