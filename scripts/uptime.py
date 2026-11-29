#!/usr/bin/env python3
"""Ping setiap layanan di data/services.json, tulis status.json + riwayat.

Dipakai .github/workflows/uptime.yml (tiap 15 menit). Tanpa dependensi: hanya
stdlib, supaya workflow tidak perlu `pip install` apa pun.

Arti kode:
  ok    = jaringan menjawab dengan HTTP < 500. 401/403 tetap dihitung hidup:
          aplikasi yang meminta login itu sehat, bukan mati.
  down  = tidak ada jawaban (timeout/DNS/TLS) atau HTTP >= 500.
  n/a   = belum pernah diprobe (riwayat kosong) — tidak dikarang jadi 100%.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVICES = os.path.join(ROOT, "data", "services.json")
STATUS = os.path.join(ROOT, "status.json")
HISTORY = os.path.join(ROOT, "data", "history.json")

TIMEOUT = 10
# Status yang berarti "instans sedang tidur/bangkit", bukan "aplikasi rusak".
# Render free menidurkan instans setelah ~15 menit tanpa trafik dan menjawab 503
# seketika dari tepi; satu percobaan saja akan mencatat layanan sehat sebagai mati.
COLD_CODES = (0, 502, 503, 504)
COLD_TRIES = 4
COLD_WAIT = 8               # 8 + 16 + 24 detik ≈ 48 detik, cukup untuk bangun
KEEP = 672          # 672 sampel x 15 menit = 7 hari
DAY_SAMPLES = 96    # 24 jam
UA = "Mozilla/5.0 (compatible; ivanwilliammd-uptime/1.0)"
# Laravel's own health endpoint (`withRouting(health: '/up')`) answers 200 with an HTML
# page naming "Application up", and 500 once a registered health check fails. That page is
# the framework's contract, not a landing page, so it counts as proof of health.
LARAVEL_UP = "application up"
BODY_BYTES = 4096  # the Laravel marker sits ~1.5 KB into that page


def _sekali(url: str) -> tuple[int, int, str]:
    """Satu percobaan. (kode HTTP, latensi ms, potongan body). 0 = tidak menjawab."""
    started = time.time()
    req = urllib.request.Request(url, method="GET")
    req.add_header("User-Agent", UA)
    req.add_header("Accept", "text/html,*/*")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            code = resp.status
            body = resp.read(BODY_BYTES).decode("utf-8", "replace")
    except urllib.error.HTTPError as err:
        code = err.code
        try:
            body = err.read(BODY_BYTES).decode("utf-8", "replace")
        except Exception:
            body = ""
    except Exception:
        code = 0
        body = ""
    return code, int((time.time() - started) * 1000), body


def probe(url: str) -> tuple[int, int, str, bool]:
    """Ulangi bila jawabannya tanda instans tidur. Bool = sempat tidur lalu bangun."""
    mulai = time.time()
    code, ms, body = 0, 0, ""
    for percobaan in range(COLD_TRIES):
        code, ms, body = _sekali(url)
        if code not in COLD_CODES:
            bangun = percobaan > 0
            return code, int((time.time() - mulai) * 1000), body, bangun
        if percobaan + 1 < COLD_TRIES:
            time.sleep(COLD_WAIT * (percobaan + 1))
    return code, int((time.time() - mulai) * 1000), body, False


def uptime(series: list, window: int | None) -> float | None:
    """Persen hidup. Kurang dari 4 sampel dianggap belum tahu, bukan 100%."""
    samples = series[-window:] if window else series
    if len(samples) < 4:
        return None
    return round(100.0 * sum(1 for s in samples if s[1]) / len(samples), 2)


def verify(code: int, body: str) -> tuple[bool, str | None]:
    """(verified, app_status) from one response. Pure, so the self-check needs no network.

    Three contracts count as the app speaking for itself:
      JSON `status`      — the shape most of these services answer
      JSON `status_code` — FastAPI style (iderare /health)
      Laravel `/up`      — 200 + "Application up" (500 the moment a health check fails)
    Anything else, an HTML landing page included, is only reachable.
    """
    try:
        payload = json.loads(body)
    except Exception:
        payload = None
    if isinstance(payload, dict):
        if "status" in payload:
            return True, str(payload.get("status"))
        if "status_code" in payload:
            return True, str(payload.get("status_code"))
    if code == 200 and LARAVEL_UP in body.lower():
        return True, "up"
    return False, None


def verify(code: int, body: str):
    """(verified, app_status) from one response. Pure, so the self-check needs no network.

    Three contracts count as the app speaking for itself:
      JSON `status`      - the shape most of these services answer
      JSON `status_code` - FastAPI style (iderare /health)
      Laravel `/up`      - 200 + "Application up"; it answers 500 the moment a health check fails
    Anything else, an HTML landing page included, is merely reachable.
    """
    try:
        payload = json.loads(body)
    except Exception:
        payload = None
    if isinstance(payload, dict):
        if "status" in payload:
            return True, str(payload.get("status"))
        if "status_code" in payload:
            return True, str(payload.get("status_code"))
    if code == 200 and LARAVEL_UP in body.lower():
        return True, "up"
    return False, None


def main() -> int:
    with open(SERVICES, encoding="utf-8") as fh:
        services = json.load(fh)["services"]
    with open(HISTORY, encoding="utf-8") as fh:
        history = json.load(fh)
    if not isinstance(history, dict):
        history = {}

    def target(svc: dict) -> str:
        """Endpoint /health bila dideklarasikan, kalau tidak halaman depan."""
        path = svc.get("health")
        return svc["url"].rstrip("/") + path if path else svc["url"]

    now = int(time.time())
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda s: (probe(target(s)), target(s)), services))

    out = []
    for svc, ((code, ms, body, bangun), checked) in zip(services, results):
        if code in (404, 405) and svc.get("health"):
            # Endpoint belum ter-deploy di server itu: ukur halaman depan, dan catat.
            code, ms, body, bangun = probe(svc["url"])
            checked = svc["url"]

        # Only a health contract counts as the app speaking; see verify().
        verified, app_status = verify(code, body)

        BAD_WORDS = ("down", "degraded", "error", "fail", "unhealthy", "offline")
        bad_reported = bool(app_status) and any(w in app_status.lower() for w in BAD_WORDS)
        if app_status is not None and app_status.isdigit():
            bad_reported = int(app_status) >= 500
        ok = code != 0 and code < 500 and not bad_reported
        series = history.get(svc["slug"], [])
        series.append([now, 1 if ok else 0, ms])
        history[svc["slug"]] = series[-KEEP:]
        out.append({
            "slug": svc["slug"],
            "name": svc["name"],
            "url": svc["url"],
            "checked": checked,
            "ok": ok,
            "verified": verified,
            "app_status": app_status,
            "code": code,
            "latency_ms": ms,
            "cold_start": bangun,
            "uptime_24h": uptime(history[svc["slug"]], DAY_SAMPLES),
            "uptime_7d": uptime(history[svc["slug"]], None),
            "samples": len(history[svc["slug"]]),
        })

    payload = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
        "checked": len(out),
        "up": sum(1 for s in out if s["ok"]),
        "services": out,
    }
    with open(STATUS, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, ensure_ascii=False)
    with open(HISTORY, "w", encoding="utf-8") as fh:
        json.dump(history, fh, separators=(",", ":"))

    print(f"{payload['up']}/{payload['checked']} up · {payload['generated_at']}")
    for s in out:
        mark = "ok " if s["ok"] else "DOWN"
        print(f"  {mark} {s['code']:>3} {s['latency_ms']:>5} ms  {s['name']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
