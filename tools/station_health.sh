#!/usr/bin/env bash
# Starfall Sentinel — station health watchdog.
# Gathers the health of the Vostro station over SSH (read-only) and posts a
# compact summary to the Discord webhook. Runs on the Hermes management host.
#
# Webhook URL is read from ./config.ini (gitignored — never committed).
# Exits 0 even when the station is degraded: the Discord post IS the alert.
#
# Usage:
#   tools/station_health.sh            # gather + post to Discord + print
#   STARFALL_HOST=... tools/station_health.sh   # override station host
set -uo pipefail

HOST="${STARFALL_HOST:-ciberjohn-vostro-5581}"
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CFG="$REPO_DIR/config.ini"
NOW_UTC="$(date -u +%Y-%m-%dT%H:%M:%SZ)"

WEBHOOK=""
if [ -f "$CFG" ]; then
  WEBHOOK="$(grep -E '^webhook[[:space:]]*=' "$CFG" | head -1 | cut -d= -f2- | tr -d ' \r')"
fi

# ---------- gather remote state (single SSH session, read-only) ----------
REMOTE="$(ssh -o BatchMode=yes -o ConnectTimeout=6 -o StrictHostKeyChecking=accept-new "$HOST" 'bash -s' <<'RMT' 2>/dev/null
export XDG_RUNTIME_DIR=/run/user/$(id -u)
R="$HOME/graves-detector"
D="$R/data"
echo "detector_active=$(systemctl --user is-active graves-watch 2>/dev/null)"
echo "dash_active=$(systemctl --user is-active graves-dashboard 2>/dev/null)"
echo "iss_active=$(systemctl --user is-active graves-iss 2>/dev/null)"
echo "dongle=$(lsusb | grep -c '0bda:2838')"
last="$(tail -1 "$D/live.csv" 2>/dev/null | cut -d, -f1)"
now="$(date +%s%3N)"
if [ -n "$last" ] && [ "$last" -gt 1000000000000 ] 2>/dev/null; then
  echo "live_age=$(( (now - last) / 1000 ))"
else
  echo "live_age=-1"
fi
echo "pings_today=$(grep -c "^$(date -u +%Y-%m-%d)" "$D/pings.csv" 2>/dev/null || true)"
echo "pings_total=$([ -f "$D/pings.csv" ] && echo $(( $(wc -l < "$D/pings.csv") - 1 )) || echo 0)"
if [ -f "$D/iss_hits.csv" ]; then
  echo "iss_hits=$(( $(wc -l < "$D/iss_hits.csv") - 1 ))"
  echo "iss_last=$(tail -1 "$D/iss_hits.csv" | cut -c1-90)"
else
  echo "iss_hits=-1"
  echo "iss_last=none"
fi
echo "backup_last=$(tail -1 "$HOME/Dropbox/Starfall-Sentinel-Backup/backup.log" 2>/dev/null | cut -c1-90)"
echo "dash_status=$(curl -s -m 4 http://localhost:8090/status 2>/dev/null | cut -c1-70)"
RMT
)"

gv() { printf '%s\n' "$REMOTE" | grep "^$1=" | head -1 | cut -d= -f2-; }
det="$(gv detector_active)"; dsh="$(gv dash_active)"; iss="$(gv iss_active)"
dongle="$(gv dongle)"; age="$(gv live_age)"; pt="$(gv pings_today)"; ptot="$(gv pings_total)"
ih="$(gv iss_hits)"; il="$(gv iss_last)"; bl="$(gv backup_last)"; ds="$(gv dash_status)"

# ---------- compose the message ----------
if [ -z "$REMOTE" ]; then
  BODY="❌ **Vostro unreachable** — health check could not connect ($NOW_UTC)"
elif [ "$det" = "active" ] && [ "$age" != "-1" ] && [ "$age" -lt 60 ]; then
  RF="✅ radio streaming (live age ${age}s)"
else
  RF="⚠️ radio issue — detector=$det live_age=${age}s"
fi
[ "$det" = "active" ] && DET="✅" || DET="⚠️"
[ "$dsh" = "active" ] && DSH="✅" || DSH="⚠️"
[ "$iss" = "active" ] && ISS="✅" || ISS="⚠️"
[ "$dongle" -ge 1 ] 2>/dev/null && DGL="✅ dongle" || DGL="❌ dongle missing"
[ "$ih" = "-1" ] && IH="no ISS pass yet" || IH="${ih} hits${il:+ · last: ${il}}"

BODY="${BODY:-🛰 **Starfall Sentinel — health check** ($NOW_UTC)
${DET} detector · ${DSH} dashboard · ${ISS} ISS scheduler · ${DGL}
📻 ${RF}
🌠 pings: ${pt} today (${ptot} total) · ISS: ${IH}
💾 backup: ${bl:-no backup log}
📊 dashboard: ${ds:-no response}}"

# ---------- deliver ----------
if [ -n "$WEBHOOK" ]; then
  PAYLOAD="$(python3 -c 'import json,sys; print(json.dumps({"content": sys.argv[1]}))' "$BODY")"
  if curl -s -m 10 -X POST "$WEBHOOK" -H 'Content-Type: application/json' -d "$PAYLOAD" >/dev/null 2>&1; then
    echo "posted to Discord: $NOW_UTC"
  else
    echo "WARN: webhook POST failed: $NOW_UTC"
  fi
else
  echo "WARN: no webhook in $CFG — status not posted"
fi
printf '\n%s\n' "$BODY"
exit 0
