#!/usr/bin/env python3
"""Self-check scripts/alert.py on fixtures. No network: `send` is injected.

Run: python3 scripts/test_alert.py   -> "cases: N, failed: 0", rc 0
"""

from __future__ import annotations

import importlib.util
import json
import os
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("alert", os.path.join(HERE, "alert.py"))
alert = importlib.util.module_from_spec(spec)
spec.loader.exec_module(alert)

CASES = 0
FAILED: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    global CASES
    CASES += 1
    if not cond:
        FAILED.append(f"{name}{(': ' + detail) if detail else ''}")


def payload(*rows, at="2026-11-29T13:00:00Z") -> dict:
    return {"generated_at": at, "services": [
        {"slug": s, "name": s.upper(), "ok": ok, "code": code, "checked": f"https://{s}/up"}
        for s, ok, code in rows]}


def run(new: dict, old: dict | None, *flags: str, creds=("tok", "chat")):
    """Drive main() against a real temp dir; returns (rc, stdout, state, sent)."""
    d = tempfile.mkdtemp(prefix="alert-")
    sp = os.path.join(d, "status.json")
    st = os.path.join(d, "state.json")
    with open(sp, "w", encoding="utf-8") as fh:
        json.dump(new, fh)
    if old is not None:
        with open(st, "w", encoding="utf-8") as fh:
            json.dump({"services": old}, fh)
    sent: list[str] = []
    alert.send = lambda text, token, chat: sent.append(text)
    alert.creds = lambda: creds
    import contextlib, io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
        rc = alert.main([sp, st, *flags])
    state = json.load(open(st, encoding="utf-8"))["services"] if os.path.exists(st) else {}
    return rc, buf.getvalue(), state, sent


# 1. first run: baseline, never a page
rc, out, state, sent = run(payload(("a", True, 200), ("b", False, 500)), None, "--send")
check("baseline seeds state", state == {"a": True, "b": False}, str(state))
check("baseline sends nothing", rc == 0 and not sent)

# 2. up -> down alerts, once
rc, out, state, sent = run(payload(("a", False, 500)), {"a": True}, "--send")
check("down alerts", rc == 0 and len(sent) == 1, str(sent))
first = sent[0] if sent else ""
check("down names the service", "DOWN" in first and "A" in first, first)
check("state recorded the flip", state == {"a": False}, str(state))

# 3. same state again: silence (no repeat page every 15 min)
rc, out, state, sent = run(payload(("a", False, 500)), {"a": False}, "--send")
check("no repeat alert", rc == 0 and not sent, str(sent))

# 4. recovery alerts
rc, out, state, sent = run(payload(("a", True, 200)), {"a": False}, "--send")
check("recovery alerts", len(sent) == 1 and "UP" in (sent[0] if sent else ""), str(sent))

# 5. a new service is a baseline, not a page
rc, out, state, sent = run(payload(("a", True, 200), ("n", False, 502)), {"a": True}, "--send")
check("new slug does not page", not sent, str(sent))
check("new slug enters state", state.get("n") is False, str(state))

# 6. a removed service leaves state without a page
rc, out, state, sent = run(payload(("a", True, 200)), {"a": True, "gone": False}, "--send")
check("removed slug does not page", not sent, str(sent))
check("removed slug dropped", "gone" not in state, str(state))

# 7. two flips -> one message listing both
rc, out, state, sent = run(payload(("a", False, 500), ("b", True, 200)),
                           {"a": True, "b": False}, "--send")
check("one message for two flips", len(sent) == 1, str(sent))
first = sent[0] if sent else ""
check("both flips listed", "DOWN" in first and "UP" in first, first)

# 8. --dry-run: no send, no state write
rc, out, state, sent = run(payload(("a", False, 500)), {"a": True}, "--dry-run")
check("dry-run sends nothing", not sent)
check("dry-run keeps old state", state == {"a": True}, str(state))

# 9. --send without credentials: UNMEASURED rc 2 and the state must NOT advance,
#    so the next run still sees the transition (a lost alert, not a lost memory).
rc, out, state, sent = run(payload(("a", False, 500)), {"a": True}, "--send", creds=(None, None))
check("missing creds -> rc 2", rc == 2, f"rc={rc}")
check("missing creds keeps state", state == {"a": True}, str(state))
check("missing creds still prints the message", "DOWN" in out, out)

# 10. no flag: prints, updates state, sends nothing (the workflow's mode)
rc, out, state, sent = run(payload(("a", False, 500)), {"a": True})
check("no --send: prints only", not sent and "DOWN" in out)
check("no --send: state advances", state == {"a": False}, str(state))

print(f"cases: {CASES}, failed: {len(FAILED)}")
for f in FAILED:
    print(f"  FAIL {f}")
raise SystemExit(1 if FAILED else 0)
