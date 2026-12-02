#!/bin/sh
# Linux: install (or refresh) the same two jobs as bin/install-launchd.sh, as systemd user
# timers:
#   ustabasi-tick.timer     every 1 min  -> bin/ustabasi tick
#   ustabasi-deadman.timer  every 15 min -> bin/deadman.sh 30
# A user timer runs only while you are logged in unless lingering is on
# (`loginctl enable-linger "$USER"`). Without systemd, the two crontab lines in
# docs/ustabasi.md do the same.
# Usage: bin/install-systemd.sh [uninstall]
set -e
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
STATE="${USTABASI_STATE_DIR:-$HOME/projects/.ustabasi}"
UNITS="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
mkdir -p "$STATE" "$UNITS"

for name in tick deadman; do
  systemctl --user disable --now "ustabasi-$name.timer" 2>/dev/null || true
done

if [ "${1:-}" = "uninstall" ]; then
  rm -f "$UNITS"/ustabasi-tick.service "$UNITS"/ustabasi-tick.timer \
        "$UNITS"/ustabasi-deadman.service "$UNITS"/ustabasi-deadman.timer
  systemctl --user daemon-reload
  echo "removed"
  exit 0
fi

/bin/sh "$ROOT/bin/ustabasi" setup
touch "$STATE/supervisor.heartbeat"
rm -f "$STATE/deadman.alerted"

unit() {  # name, interval, command
  cat > "$UNITS/ustabasi-$1.service" <<UNIT
[Unit]
Description=ustabasi $1

[Service]
Type=oneshot
Environment=USTABASI_STATE_DIR=$STATE
${USTABASI_CONFIG:+Environment=USTABASI_CONFIG=$USTABASI_CONFIG}
Environment=PATH=$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin
ExecStart=$3
StandardOutput=append:$STATE/launchd.log
StandardError=append:$STATE/launchd.log
UNIT
  cat > "$UNITS/ustabasi-$1.timer" <<UNIT
[Unit]
Description=ustabasi $1 every $2

[Timer]
OnBootSec=1min
OnUnitActiveSec=$2

[Install]
WantedBy=timers.target
UNIT
}
unit tick 1min "/bin/sh $ROOT/bin/ustabasi tick"
unit deadman 15min "/bin/sh $ROOT/bin/deadman.sh 30"
systemctl --user daemon-reload
for name in tick deadman; do
  systemctl --user enable --now "ustabasi-$name.timer"
done
systemctl --user list-timers 'ustabasi-*' --no-pager
echo "installed; logs -> $STATE/launchd.log"
