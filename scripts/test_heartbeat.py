#!/usr/bin/env python3
"""Self-check scripts/heartbeat.py on fixtures. No clock, no network, no repo file.

Run: python3 scripts/test_heartbeat.py   -> "cases: N, failed: 0", rc 0
"""

from __future__ import annotations

import importlib.util
import json
import os
import tempfile
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("heartbeat", os.path.join(HERE, "heartbeat.py"))
hb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hb)

CASES = 0
FAILED: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    global CASES
    CASES += 1
    if not cond:
        FAILED.append(f"{name}{(': ' + detail) if detail else ''}")


NOW = datetime(2026, 11, 29, 14, 0, 0, tzinfo=timezone.utc)
AGE = 3 * 3600.0


def at(minutes: float) -> dict:
    return {"host": "vps", "at": (NOW - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")}


# 1. A beat from one cron run ago (15 min) is fresh.
ok, why = hb.verdict(at(15), NOW, AGE)
check("15 min old is fresh", ok, why)

# 2. One hour old — the hourly commit cadence — is still fresh.
ok, why = hb.verdict(at(60), NOW, AGE)
check("60 min old is fresh", ok, why)

# 3. Past the limit: stale, and the reason says so (non-vacuous: rc must move).
ok, why = hb.verdict(at(181), NOW, AGE)
check("181 min old is stale", not ok, why)
check("stale reason names the host limit", "3.0 h" in why, why)

# 4. Exactly at the limit is fresh (">" not ">="), so a 3 h threshold is not a coin flip.
ok, _ = hb.verdict(at(180), NOW, AGE)
check("180 min old is fresh", ok)

# 5. A future timestamp is a skew fault, not a fresh beat.
ok, why = hb.verdict({"host": "vps", "at": "2026-11-29T20:00:00Z"}, NOW, AGE)
check("future beat fails", not ok, why)
check("future reason says skew", "clock skew" in why, why)

# 6. Junk must not crash the check: an unreadable 'at' is a fault, never an exception.
for bad in ({}, {"at": None}, {"at": "not-a-date"}, {"host": "vps"}):
    try:
        ok, why = hb.verdict(bad, NOW, AGE)
        check(f"junk {bad!r} fails", not ok, why)
    except Exception as exc:  # noqa: BLE001 — the point of the case
        check(f"junk {bad!r} fails", False, f"raised {exc!r}")

# 7. write() round-trips through the same parser, so writer and reader cannot drift.
d = tempfile.mkdtemp(prefix="heartbeat-")
path = os.path.join(d, "nested", "vps-heartbeat.json")
entry = hb.write(path, NOW)
with open(path, encoding="utf-8") as fh:
    disk = json.load(fh)
check("write creates the parent dir", os.path.exists(path))
check("write round-trips", disk == entry and hb._parse(disk["at"]) == NOW, str(disk))
ok, why = hb.verdict(disk, NOW, AGE)
check("fresh write reads fresh", ok, why)

# 8. main() end to end: missing file rc 1, stale file rc 1, fresh file rc 0.
# main() reads the wall clock, so the fresh fixture must be stamped with it too: the NOW
# fixture above went stale three weeks after it was written and this case failed for that
# reason alone. The verdict maths stays clock-free on the fixed NOW.
missing = os.path.join(d, "absent.json")
check("missing file rc 1", hb.main(["--path", missing]) == 1)
stale = os.path.join(d, "stale.json")
with open(stale, "w", encoding="utf-8") as fh:
    json.dump(at(400), fh)
check("stale file rc 1", hb.main(["--path", stale, "--max-age", "3"]) == 1)
fresh = os.path.join(d, "fresh.json")
hb.write(fresh)
check("fresh file rc 0", hb.main(["--path", fresh, "--max-age", "3"]) == 0)

print(f"cases: {CASES}, failed: {len(FAILED)}")
for f in FAILED:
    print(f"  FAIL {f}")
raise SystemExit(1 if FAILED else 0)
