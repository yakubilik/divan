#!/bin/sh
# Dead man's switch. Independent of the supervisor: only checks the heartbeat stamp
# the supervisor writes at the start of every tick. Silent when healthy.
# POSIX sh with both stat dialects, so the same script runs from launchd, systemd or cron.
STATE="${USTABASI_STATE_DIR:-$HOME/projects/.ustabasi}"
MAX_MIN="${1:-30}"
STAMP="$STATE/supervisor.heartbeat"
REPO="$(cd "$(dirname "$0")/.." && pwd)"
# Last resort when ustabasi itself will not import: a command that reads the message on
# stdin (a Telegram or mail script of your own). Empty: stderr only. The old name is still
# read, so an existing install keeps its fallback.
FALLBACK="${USTABASI_NOTIFY_FALLBACK:-${USTABASI_TELEGRAM_FALLBACK:-}}"
FLAG="$STATE/deadman.alerted"
CONFIG="${USTABASI_CONFIG:-$REPO/config.json}"
title=""

# GNU first: GNU stat reads -f as "file system" and prints that before failing, so a
# BSD-first `||` would append the right answer to garbage. BSD stat rejects -c silently.
mtime() { stat -c %Y "$1" 2>/dev/null || stat -f %m "$1"; }
hhmm() { date -d "@$1" +%H:%M 2>/dev/null || date -r "$1" +%H:%M; }
boottime() {
  if [ -n "${USTABASI_FAKE_BOOTTIME:-}" ]; then echo "$USTABASI_FAKE_BOOTTIME"; return; fi
  # sysctl's own status decides, not sed's: on Linux there is no kern.boottime
  if out=$(sysctl -n kern.boottime 2>/dev/null); then
    printf '%s\n' "$out" | sed -E 's/.*sec = ([0-9]+).*/\1/'
    return
  fi
  awk '/^btime/ {print $2}' /proc/stat 2>/dev/null
}

if [ ! -f "$STAMP" ]; then
  msg="ustabasi supervisor never wrote a heartbeat ($STAMP missing)."
else
  beat=$(mtime "$STAMP")
  age=$(( ($(date +%s) - beat) / 60 ))
  if [ "$age" -le "$MAX_MIN" ]; then
    rm -f "$FLAG"
    exit 0
  fi
  msg="ustabasi supervisor went quiet: last heartbeat ${age} min ago (threshold ${MAX_MIN} min). Is the tick job loaded?"
  # Night watch A65 (28 Oct 2026): the Mac's battery died at ~07:39; the first run after the
  # 09:46 boot said "went quiet". A boot newer than the heartbeat means the machine was off.
  boot=$(boottime)
  case $boot in ''|*[!0-9]*) boot="" ;; esac
  if [ -n "$boot" ] && [ "$boot" -gt "$beat" ]; then
    title="Machine was off, booted $(hhmm "$boot")"
    msg="Machine was off: last heartbeat $(hhmm "$beat"), booted $(hhmm "$boot"). The battery may have run out or it restarted; the queue recovers within a few minutes. ustabasi ls"
  fi
fi

# A config.json that does not parse stops every pass before its heartbeat: say so, since
# nothing else will.
if [ -f "$CONFIG" ] && ! why=$(/usr/bin/env python3 -I -c 'import json, sys; json.load(open(sys.argv[1]))' "$CONFIG" 2>&1); then
  msg="$msg $CONFIG cannot be read ($(printf '%s\n' "$why" | tail -n 1)); every pass stops on it."
fi

# alert once per outage, not every run: the flag is written once a path took the message,
# so an alert no path took is tried again on the next run
[ -f "$FLAG" ] && exit 0
# Same two paths as a block: the push into Divan first, notify_cmd behind it, both
# recorded in the db. The supervisor being down is exactly when one channel cannot be
# trusted on its own — and the last line is the raw fallback command, in case the outage
# is ustabasi itself being unimportable. A config.json that cannot be read is no reason to
# stay silent: the message goes out on the defaults (USTABASI_CONFIG_LENIENT).
# It runs in this copy's folder, the one `-m` puts first on the module path.
send() {
  if [ -n "$title" ]; then
    (cd "$REPO" && USTABASI_CONFIG_LENIENT=1 PYTHONPATH="$REPO" /usr/bin/env python3 -m ustabasi.notify --kind deadman --title "$title")
  else
    (cd "$REPO" && USTABASI_CONFIG_LENIENT=1 PYTHONPATH="$REPO" /usr/bin/env python3 -m ustabasi.notify --kind deadman)
  fi
}
fallback() {  # a .py path runs under python3, anything else is a shell command
  case $FALLBACK in *.py) python3 "$FALLBACK" ;; *) sh -c "$FALLBACK" ;; esac
}
if printf '%s\n%s\n' "🚨 $msg" "ustabasi ls" | send \
  || { [ -n "$FALLBACK" ] && printf '%s\n' "🚨 $msg" | fallback; }; then
  touch "$FLAG"
else
  printf '%s\n' "$msg" >&2
fi
