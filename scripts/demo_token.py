"""Mint an airframes-mcp demo token by hand (testing, or issuing tokens manually).

    MCP_DEMO_SECRET=... python scripts/demo_token.py                 # 24-hour token
    MCP_DEMO_SECRET=... python scripts/demo_token.py --minutes 2     # short-lived, for expiry tests
    MCP_DEMO_SECRET=... python scripts/demo_token.py --url https://airframes.trybyte.dev/mcp

The secret must match the demo server's MCP_DEMO_SECRET (and the token page Worker's).
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import sys

from airframes_mcp.demo import mint_token, verify_token


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--hours", type=float, default=None, help="lifetime in hours (default 24)")
    ap.add_argument("--minutes", type=float, default=None, help="lifetime in minutes")
    ap.add_argument("--url", help="demo MCP endpoint; prints a ready-to-paste URL")
    args = ap.parse_args()
    secret = os.environ.get("MCP_DEMO_SECRET", "")
    if len(secret) < 32:
        sys.exit("Set MCP_DEMO_SECRET (at least 32 characters) to the demo server's secret.")
    seconds = args.minutes * 60 if args.minutes else (args.hours or 24) * 3600
    token = mint_token(secret, int(seconds))
    info = verify_token(secret, token)
    print(token)
    print(f"expires {dt.datetime.fromtimestamp(info.exp, dt.timezone.utc):%Y-%m-%d %H:%M} UTC, id {info.jti}",
          file=sys.stderr)
    if args.url:
        print(f"{args.url.rstrip('/')}?token={token}")


if __name__ == "__main__":
    main()
