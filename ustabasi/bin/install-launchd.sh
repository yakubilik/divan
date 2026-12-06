#!/bin/zsh
# macOS: install (or refresh) the two launchd jobs:
#   <prefix>.tick     every 1 min  -> bin/ustabasi tick  (the sweep; a finished
#                                     run wakes a pass itself, see wrap.py)
#   <prefix>.deadman  every 15 min -> bin/deadman.sh 30
# <prefix> is USTABASI_LAUNCHD_PREFIX, org.divan.ustabasi by default. Linux has
# bin/install-systemd.sh instead.
# Usage: bin/install-launchd.sh [uninstall]
set -e
ROOT="${0:A:h:h}"
PREFIX="${USTABASI_LAUNCHD_PREFIX:-org.divan.ustabasi}"
STATE="${USTABASI_STATE_DIR:-$HOME/projects/.ustabasi}"
AGENTS="$HOME/Library/LaunchAgents"
mkdir -p "$STATE" "$AGENTS"

# ProcessType is Standard, not Background: every worker and check is a child of the tick and
# inherits its QoS, and macOS throttles a Background job's CPU, I/O and timers. On 5 Dec 2026
# Divan's check.sh ran about four times slower under it and scripts/test_autoarchive.py never
# exited, so one ticket's check was killed at the 45-minute ceiling three times in a row.
plist() {  # label, interval, program args...
  local label=$1 interval=$2; shift 2
  local args=""
  for a in "$@"; do args+="    <string>$a</string>\n"; done
  cat > "$AGENTS/$label.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$label</string>
  <key>ProgramArguments</key><array>
$(printf "$args")  </array>
  <key>StartInterval</key><integer>$interval</integer>
  <key>RunAtLoad</key><true/>
  <key>ProcessType</key><string>Standard</string>
  <key>EnvironmentVariables</key><dict>
    <key>HOME</key><string>$HOME</string>
    <key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:$HOME/.local/bin</string>
    <key>USTABASI_STATE_DIR</key><string>$STATE</string>
$( [ -n "${USTABASI_CONFIG:-}" ] && printf '    <key>USTABASI_CONFIG</key><string>%s</string>\n' "$USTABASI_CONFIG" )
  </dict>
  <key>StandardOutPath</key><string>$STATE/launchd.log</string>
  <key>StandardErrorPath</key><string>$STATE/launchd.log</string>
</dict></plist>
EOF
}

for label in $PREFIX.tick $PREFIX.deadman; do
  launchctl bootout "gui/$UID/$label" 2>/dev/null || true
done

if [[ "$1" == "uninstall" ]]; then
  rm -f "$AGENTS/$PREFIX.tick.plist" "$AGENTS/$PREFIX.deadman.plist"
  echo "removed"
  exit 0
fi

# Asks once which language commits, branches and titles are written in, when config.json
# does not say yet; an answer already there is kept.
/bin/sh "$ROOT/bin/ustabasi" setup

# Both jobs RunAtLoad; give the deadman a fresh stamp so it cannot fire before the first tick.
touch "$STATE/supervisor.heartbeat"
rm -f "$STATE/deadman.alerted"

# 60s, not the 300 this used to be. A finished stage now wakes a pass itself (wrap.py
# `_nudge`), so this timer is no longer how the queue moves — it is the sweep that
# catches what a nudge cannot: a run killed before it wrote its exit code, a nudge that
# landed while a pass held the lock, a deadline coming due with nothing running.
plist $PREFIX.tick 60 /bin/sh "$ROOT/bin/ustabasi" tick
plist $PREFIX.deadman 900 /bin/sh "$ROOT/bin/deadman.sh" 30
for label in $PREFIX.tick $PREFIX.deadman; do
  plutil -lint -s "$AGENTS/$label.plist"
  launchctl bootstrap "gui/$UID" "$AGENTS/$label.plist"
done
launchctl list | grep "$PREFIX"
echo "installed; logs -> $STATE/launchd.log"
