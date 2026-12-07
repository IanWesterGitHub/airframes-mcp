"""Save GitHub traffic and container-pull figures for this repo to a JSON history file.

GitHub keeps traffic data for only 14 days, so this runs daily (in the live-check
workflow) and merges each run into stats/traffic.json on the `stats` branch, which the
owner's daily summary email reads.

Needs GH_TRAFFIC_TOKEN: a fine-grained token with Administration: Read-only on this
repository (the traffic API requires it; the workflow's own token can't read traffic).

Usage: python scripts/traffic_snapshot.py <path/to/traffic.json>
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import datetime, timezone

import httpx

REPO = os.environ.get("GITHUB_REPOSITORY", "IanWesterGitHub/airframes-mcp")
OWNER, NAME = REPO.split("/")
API = "https://api.github.com"
RETRY_DELAYS = (5, 15, 30)  # seconds to wait before each retry


def gh(client: httpx.Client, path: str):
    """GET a repo API path, retrying GitHub's occasional 5xx errors and dropped connections."""
    url = f"{API}/repos/{REPO}{path}"
    for attempt in range(len(RETRY_DELAYS) + 1):
        try:
            r = client.get(url)
            if r.status_code < 500:
                r.raise_for_status()
                return r.json()
            problem = f"HTTP {r.status_code}"
        except httpx.TransportError as e:
            problem = f"{type(e).__name__}: {e}"
        if attempt < len(RETRY_DELAYS):
            delay = RETRY_DELAYS[attempt]
            print(f"{url}: {problem}; retrying in {delay}s", file=sys.stderr)
            time.sleep(delay)
    raise RuntimeError(f"{url}: {problem} after {len(RETRY_DELAYS) + 1} attempts")


def image_downloads() -> int | None:
    """Total downloads shown on the package page (GitHub's API doesn't expose it)."""
    url = f"https://github.com/{OWNER}/{NAME}/pkgs/container/{NAME}"
    try:
        html = httpx.get(url, timeout=30, follow_redirects=True).text
    except httpx.HTTPError:
        return None
    i = html.find("Total downloads")
    if i < 0:
        return None
    window = html[i:i + 600]
    m = re.search(r'title="([\d,]+)"', window) or re.search(r">\s*([\d,.]+[kKmM]?)\s*<", window)
    if not m:
        return None
    raw = m.group(1).replace(",", "")
    mult = 1000 if raw[-1:].lower() == "k" else 1_000_000 if raw[-1:].lower() == "m" else 1
    try:
        return int(float(raw.rstrip("kKmM")) * mult)
    except ValueError:
        return None


def main(path: str) -> None:
    token = os.environ["GH_TRAFFIC_TOKEN"]
    today = datetime.now(timezone.utc).date().isoformat()
    try:
        with open(path) as f:
            hist = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        hist = {}

    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
               "X-GitHub-Api-Version": "2022-11-28"}
    with httpx.Client(headers=headers, timeout=30) as c:
        views = gh(c, "/traffic/views")
        clones = gh(c, "/traffic/clones")
        referrers = gh(c, "/traffic/popular/referrers")
        paths = gh(c, "/traffic/popular/paths")
        repo = gh(c, "")

    # Daily views/clones: merge, newest values win (today's partial day gets updated next run).
    for key, data, field in (("views_daily", views, "views"), ("clones_daily", clones, "clones")):
        daily = hist.setdefault(key, {})
        for d in data.get(field, []):
            daily[d["timestamp"][:10]] = {"count": d["count"], "uniques": d["uniques"]}
        hist[key] = dict(sorted(daily.items()))

    hist["last_14_days"] = {
        "views": views.get("count"), "view_uniques": views.get("uniques"),
        "clones": clones.get("count"), "clone_uniques": clones.get("uniques"),
        "referrers": [{"referrer": r["referrer"], "count": r["count"], "uniques": r["uniques"]} for r in referrers],
        "pages": [{"path": p["path"], "title": p.get("title"), "count": p["count"], "uniques": p["uniques"]}
                  for p in paths],
    }
    snap = hist.setdefault("daily_snapshot", {})
    snap[today] = {"image_downloads_total": image_downloads(), "stars": repo.get("stargazers_count"),
                   "forks": repo.get("forks_count"), "watchers": repo.get("subscribers_count")}
    hist["daily_snapshot"] = dict(sorted(snap.items()))
    hist["updated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    hist["notes"] = ("views_daily/clones_daily are per UTC day from GitHub (kept here beyond GitHub's 14 days); "
                     "last_14_days referrers/pages are GitHub's rolling 14-day totals; image_downloads_total is "
                     "the package page's all-time count and includes the maintainer's own pulls.")

    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w") as f:
        json.dump(hist, f, indent=1)
        f.write("\n")
    print(json.dumps({k: hist[k] for k in ("last_14_days", "updated_at")}, indent=1))
    print("today:", snap[today])


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "stats/traffic.json")
