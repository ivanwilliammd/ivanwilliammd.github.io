#!/usr/bin/env python3
"""Prove the probe host is alive, not only the services it probes.

`uptime.py` records whether the services answer. Nothing records whether the machine
running it still exists: if the VPS dies, `uptime-cron.sh` stops silently and the status
page simply stops moving while every alerting path in the repo dies with it (item 118 gave
the flips a Telegram message, but nothing watches the messenger).

Two modes:
  --write   VPS cron, every run. Writes {"host", "at"} to data/vps-heartbeat.json, which
            the existing hourly status commit carries to the repo.
  default   GitHub Actions. Reads that file and exits 1 when it is older than --max-age,
            so the workflow's judgement of "the VPS is dead" turns into a failed job —
            the one sender that does not live on the VPS.

Ceiling, stated: the GitHub `schedule` is best-effort and fires every ~3-7 h on this repo,
so a dead VPS is reported hours later, and by GitHub's own failed-workflow notification
rather than in the chat. A chat message needs TELEGRAM_BOT_TOKEN as a repo secret; that
is Ivan's call, not a pulse's.
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import sys
from datetime import datetime, timezone

PATH = "data/vps-heartbeat.json"
MAX_AGE_H = 3.0


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def write(path: str = PATH, now: datetime | None = None) -> dict:
    """Write the heartbeat. Called once per VPS cron run."""
    now = now or datetime.now(timezone.utc)
    entry = {"host": socket.gethostname(), "at": now.strftime("%Y-%m-%dT%H:%M:%SZ")}
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(entry, fh)
        fh.write("\n")
    return entry


def verdict(entry: dict, now: datetime, max_age_s: float) -> tuple[bool, str]:
    """(ok, reason). Pure: no clock, no filesystem, so the self-check needs no fixture."""
    try:
        at = _parse(entry["at"])
    except (KeyError, TypeError, ValueError, AttributeError):
        return False, f"heartbeat has no readable 'at': {entry!r}"
    age = (now - at).total_seconds()
    if age > max_age_s:
        return False, (f"VPS heartbeat is {age / 3600:.1f} h old "
                       f"(limit {max_age_s / 3600:.1f} h): the probe host is down or its cron stopped")
    # A clock running ahead makes every stale file look fresh, so it fails instead.
    if age < -600:
        return False, f"VPS heartbeat is {-age / 3600:.1f} h in the future: clock skew on the probe host"
    return True, f"{entry.get('host', '?')} beat {age / 60:.0f} min ago"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="VPS heartbeat writer / staleness check")
    ap.add_argument("--path", default=PATH)
    ap.add_argument("--write", action="store_true", help="write the heartbeat (VPS cron)")
    ap.add_argument("--max-age", type=float, default=MAX_AGE_H, metavar="HOURS")
    args = ap.parse_args(argv)

    if args.write:
        print(f"heartbeat: {write(args.path)}")
        return 0

    try:
        with open(args.path, encoding="utf-8") as fh:
            entry = json.load(fh)
    except FileNotFoundError:
        print(f"heartbeat: MISSING {args.path} — the probe host has never reported")
        return 1
    except (OSError, ValueError) as exc:
        print(f"heartbeat: UNREADABLE {args.path}: {exc}")
        return 1

    ok, reason = verdict(entry, datetime.now(timezone.utc), args.max_age * 3600)
    print(f"heartbeat: {'ok' if ok else 'STALE'} — {reason}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
