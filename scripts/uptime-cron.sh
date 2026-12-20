#!/usr/bin/env bash
# Pinger status untuk pit stop, dijalankan cron VPS tiap 15 menit.
#
# Kenapa bukan GitHub Actions: cron `schedule` di Actions bersifat best-effort.
# Jadwal */15 pada repo ini nyatanya berjalan tiap 2,8–7 jam (lihat Actions run
# history), jadi riwayat uptime-nya bolong dan angka 24 jam tidak bisa dipercaya.
# VPS ini yang memegang jadwal sebenarnya; workflow di GitHub tinggal jaring
# pengaman kalau VPS mati.
#
# Aturan commit: setiap kali status sebuah layanan berubah, atau minimal sekali
# sejam — supaya tidak ada 96 push/hari yang memicu 96 kali build Pages.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# Satu baris per jalan, supaya "cron benar-benar berjalan" bisa dibuktikan dari log,
# bukan ditebak dari timestamp berkas.
echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] mulai"

# Two writers touch the same generated JSON (this cron and .github/workflows/uptime.yml), so
# `pull --rebase --autostash` conflicts whenever both have a commit, and its autostash restore
# leaves a half-merged index that fails json.load() on every later run. Move the branch and let
# the probe rewrite the files instead; a failure is logged because set -e made it silent before.
trap 'echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] FAILED at line $LINENO" >> "$ROOT/.git/uptime-cron.err"' ERR

git fetch --quiet origin master 2>/dev/null || true

# The cron used to operate on whatever branch this clone happened to have checked out. On
# 2026-12-20 the clone was left on a feature branch, so the hourly commit landed there and
# `git push origin master` pushed the stale local master: rejected every 15 minutes, the
# heartbeat never reached GitHub, and the uptime workflow reported the VPS dead. Give the
# cron its own worktree pinned to origin/master, so a checked-out branch cannot break it and
# the cron never touches the branch a human is working on.
WORKTREE="${UPTIME_WORKTREE:-$HOME/.local/share/uptime-cron-worktree}"
if [ -e "$WORKTREE/.git" ]; then
	git -C "$WORKTREE" reset --hard --quiet origin/master
else
	mkdir -p "$(dirname "$WORKTREE")"
	git worktree add --quiet --detach "$WORKTREE" origin/master
fi
cd "$WORKTREE"

python3 scripts/uptime.py >/dev/null

# Heartbeat: prove this host is alive from a watcher that is not on this host. The
# workflow reads data/vps-heartbeat.json and fails when it is >3 h old, so a dead VPS turns
# into a red run instead of a status page nobody is watching.
python3 scripts/heartbeat.py --write >/dev/null

# Alert on a health flip before the commit cadence below can swallow it: a service that
# dies at 03:00 must not wait for the hourly status commit to be noticed. State lives in
# the shared .git dir (untracked, survives the reset above), so both writers agree who was
# told last — the worktree's own .git is a file, hence --git-common-dir.
STATE="$(cd "$(git rev-parse --git-common-dir)" && pwd)/uptime-alert-state.json"
python3 scripts/alert.py status.json "$STATE" --send || {
	rc=$?
	# rc 2 = no Telegram credential. The state did not advance, so the next run retries.
	echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] alert rc=$rc"
}

if git diff --quiet -- status.json data/history.json; then
	exit 0
fi

# Perubahan status layanan? Bandingkan `ok` per slug dengan versi ter-commit.
berubah=$(git show HEAD:status.json 2>/dev/null | python3 -c '
import json, sys
lama = {s["slug"]: s["ok"] for s in json.load(sys.stdin).get("services", [])}
baru = {s["slug"]: s["ok"] for s in json.load(open("status.json")).get("services", [])}
print("ya" if lama != baru else "tidak")
' 2>/dev/null || echo ya)

# Commit terjadwal: minimal sejam sejak commit terakhir.
menit=$(git log -1 --format=%ct -- status.json 2>/dev/null || echo 0)
sekarang=$(date +%s)
lewat=$((sekarang - menit))

if [ "$berubah" != "ya" ] && [ "$lewat" -lt 3600 ]; then
	exit 0
fi

# HEAD is detached at origin/master in the cron worktree, so the push names the branch
# explicitly — `git push origin master` would push the clone's stale local `master` again.
commit_and_push() {
	git add status.json data/history.json data/vps-heartbeat.json
	git -c user.name="uptime-bot" -c user.email="uptime-bot@users.noreply.github.com" \
		commit --quiet -m "uptime: refresh status (vps)"
	git push --quiet origin HEAD:refs/heads/master
}

commit_and_push || {
	# The Actions uptime workflow commits to the same branch. A push rejected because it
	# landed first is not a failure: re-probe from its commit and try once more.
	git fetch --quiet origin master
	git reset --hard --quiet origin/master
	python3 scripts/uptime.py >/dev/null
	python3 scripts/heartbeat.py --write >/dev/null
	git diff --quiet -- status.json data/history.json && exit 0
	commit_and_push
}
echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] commit $(git log --oneline -1 | cut -d" " -f1)"
