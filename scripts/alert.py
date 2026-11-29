#!/usr/bin/env python3
"""Kirim satu pesan saat status sebuah layanan berubah (naik -> turun, atau pulih).

Sebelum ini probe hanya menulis status.json: layanan yang mati pukul 03:00 baru
terlihat kalau ada orang membuka halaman status. Berkas ini menutup celah itu —
satu pesan per transisi, tanpa mengulang pesan yang sama tiap 15 menit.

Kenapa state sendiri (`.git/uptime-alert-state.json`), bukan diff `git show HEAD`:
dua penulis menyentuh status.json (cron VPS + workflow Actions) dan yang lebih dulu
meng-commit transisi akan menghabiskan bukti bagi penulis lain — alert-nya hilang.
State di dalam `.git/` tidak ikut `git reset --hard`, jadi kedua penulis membaca
"terakhir diberitahukan" yang sama.

Kredensial: TELEGRAM_BOT_TOKEN + TELEGRAM_HOME_CHANNEL dari environment, kalau tidak
ada dibaca dari ~/.hermes/.env (nilainya tidak pernah dicetak).

Keluar 0 = terkirim / tidak ada perubahan. 2 = UNMEASURED (kredensial tidak ada):
state TIDAK dimajukan, supaya percobaan berikutnya masih melihat transisinya.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.parse
import urllib.request

STATUS = "status.json"
STATE = ".git/uptime-alert-state.json"
ENV_FILE = os.path.expanduser("~/.hermes/.env")
KEYS = ("TELEGRAM_BOT_TOKEN", "TELEGRAM_HOME_CHANNEL")


def transitions(old: dict, new: dict) -> list[dict]:
    """[(slug, name, was_ok, ok)] for every service whose health flipped.

    Pure. A service seen for the first time (absent from `old`) is a baseline, not a
    change: a new row in services.json must not page anyone.
    """
    out = []
    for svc in new.get("services", []):
        slug = svc.get("slug")
        if slug not in old:
            continue
        if bool(old[slug]) != bool(svc.get("ok")):
            out.append({"slug": slug, "name": svc.get("name", slug),
                        "was_ok": bool(old[slug]), "ok": bool(svc.get("ok")),
                        "code": svc.get("code"), "checked": svc.get("checked")})
    return out


def message(rows: list[dict], generated_at: str) -> str:
    """Satu pesan: yang turun lebih dulu, lalu yang pulih."""
    turun = [r for r in rows if not r["ok"]]
    pulih = [r for r in rows if r["ok"]]
    head = f"uptime {generated_at}"
    lines = [head]
    if turun:
        lines.append(f"DOWN ({len(turun)}):")
        lines += [f"  - {r['name']} — HTTP {r['code']} {r['checked']}" for r in turun]
    if pulih:
        lines.append(f"UP ({len(pulih)}):")
        lines += [f"  + {r['name']} — HTTP {r['code']}" for r in pulih]
    return "\n".join(lines)


def creds() -> tuple[str | None, str | None]:
    vals = {k: os.environ.get(k) for k in KEYS}
    if not all(vals.values()) and os.path.exists(ENV_FILE):
        with open(ENV_FILE, encoding="utf-8") as fh:
            for line in fh:
                key, sep, val = line.partition("=")
                if sep and key.strip() in KEYS and not vals.get(key.strip()):
                    vals[key.strip()] = val.strip().strip("'\"")
    return vals["TELEGRAM_BOT_TOKEN"], vals["TELEGRAM_HOME_CHANNEL"]


def send(text: str, token: str, chat: str) -> None:
    data = urllib.parse.urlencode({"chat_id": chat, "text": text,
                                   "disable_web_page_preview": "true"}).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=data)
    with urllib.request.urlopen(req, timeout=15) as resp:
        if resp.status != 200:
            raise RuntimeError(f"telegram HTTP {resp.status}")


def main(argv: list[str]) -> int:
    args = list(argv)
    send_flag = "--send" in args
    dry = "--dry-run" in args
    args = [a for a in args if a not in ("--send", "--dry-run")]
    status_path = args[0] if args else STATUS
    state_path = args[1] if len(args) > 1 else STATE

    with open(status_path, encoding="utf-8") as fh:
        new = json.load(fh)
    old: dict = {}
    if os.path.exists(state_path):
        with open(state_path, encoding="utf-8") as fh:
            old = json.load(fh).get("services", {})

    rows = transitions(old, new)
    current = {s["slug"]: bool(s.get("ok")) for s in new.get("services", [])}

    if not old:                                  # baselining: record, never page
        if not dry:
            with open(state_path, "w", encoding="utf-8") as fh:
                json.dump({"services": current}, fh, separators=(",", ":"))
        print(f"alert: baseline seeded ({len(current)} services)", file=sys.stderr)
        return 0

    if not rows:
        if not dry:
            with open(state_path, "w", encoding="utf-8") as fh:
                json.dump({"services": current}, fh, separators=(",", ":"))
        return 0

    text = message(rows, new.get("generated_at", ""))
    print(text)
    if dry:
        return 0
    if send_flag:
        token, chat = creds()
        if not (token and chat):
            print("alert: UNMEASURED — TELEGRAM_BOT_TOKEN / TELEGRAM_HOME_CHANNEL missing",
                  file=sys.stderr)
            return 2                             # state stays put, next run retries
        send(text, token, chat)
    with open(state_path, "w", encoding="utf-8") as fh:
        json.dump({"services": current}, fh, separators=(",", ":"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
