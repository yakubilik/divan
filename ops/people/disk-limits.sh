#!/bin/bash
# Disk limits for the people on this Mac. APFS has no per-user quota, so this
# looks every hour. Near the limit a person's caches and trash are emptied. At
# the limit their own agent is asked, in a chat of their own Divan, to free
# space and to ask them before deleting anything that is not plainly rubbish.
# Well past it their daemon is stopped, which stops whatever was filling the
# disk. The admin's phone is told each time. If the whole disk runs low,
# everybody's daemon but the admin's is stopped.
#
#   limits.conf (site pack)   lines of "NAME GB"; "default GB" for everyone else
#   site.json disk.*          floor_gb, warn_pct, stop_pct
set -uo pipefail
export PATH=/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"
load_site

CONF="$SITE/limits.conf"
LOG="$STATE/disk-limits.log"
STATE_FILE="$STATE/disk-limits.state"
FLOOR_GB=$DISK_FLOOR_GB      # free space under which everybody is stopped
WARN_PCT=$DISK_WARN_PCT
STOP_PCT=$DISK_STOP_PCT      # past this the daemon is stopped

say() { echo "$(stamp) $*" >> "$LOG"; }

# One push per event, not one an hour: what was already said is kept in STATE_FILE.
tell() {  # tell KEY MESSAGE [name=value ...]
  local key=$1 msg=$2 out; shift 2
  grep -q -x -F "$key" "$STATE_FILE" 2>/dev/null && return 0
  echo "$key" >> "$STATE_FILE"
  out=$(DIVAN_HOME="$ADMIN_HOME/.divan" "$ADMIN_PY" "$PEOPLE_DIR/push_admin.py" disk disk "$msg" "$@" 2>&1)
  say "$(echo "$out" | head -1)"
  echo "$out" | tail -n +2 >> "$LOG"
}
forget() { [ -f "$STATE_FILE" ] && { grep -v -x -F "$1" "$STATE_FILE" > "$STATE_FILE.tmp" || true; mv "$STATE_FILE.tmp" "$STATE_FILE"; }; }

limit_for() {
  local gb
  gb=$(awk -v n="$1" '$1==n {print $2}' "$CONF" 2>/dev/null | tail -1)
  [ -n "$gb" ] || gb=$(awk '$1=="default" {print $2}' "$CONF" 2>/dev/null | tail -1)
  echo "${gb:-50}"
}

free_gb=$(df -g /System/Volumes/Data | awk 'NR==2 {print $4}')
usage=$(sudo -n "$HELPER" usage) || { say "could not read usage"; exit 1; }

if [ "${free_gb:-999}" -lt "$FLOOR_GB" ]; then
  while read -r name kb; do
    [ -n "$name" ] && sudo -n "$HELPER" stop "$name" >> "$LOG" 2>&1
  done <<< "$usage"
  tell "floor" floor "free_gb=$free_gb"
  exit 0
fi
forget "floor"

size_gb() { sudo -n "$HELPER" usage | awk -v n="$1" '$1==n {print int($2/1048576)}'; }

while read -r name kb; do
  [ -n "$name" ] || continue
  gb=$((kb / 1048576)); lim=$(limit_for "$name")
  if [ $((gb * 100)) -ge $((lim * WARN_PCT)) ]; then
    # First what can always go, without anybody being asked.
    sudo -n "$HELPER" clean "$name" >> "$LOG" 2>&1
    gb=$(size_gb "$name"); gb=${gb:-0}
  fi
  if [ $((gb * 100)) -ge $((lim * STOP_PCT)) ]; then
    sudo -n "$HELPER" stop "$name" >> "$LOG" 2>&1
    tell "stop:$name" stop "name=$name" "gb=$gb" "limit=$lim"
  elif [ "$gb" -ge "$lim" ]; then
    # Then the person's own agent, in their own Divan, which asks them.
    if ! grep -q -x -F "ask:$name" "$STATE_FILE" 2>/dev/null; then
      # It waits for the agent's turn to end, which takes minutes: not in the way of the rest.
      echo "ask:$name" >> "$STATE_FILE"
      ( sudo -n "$HELPER" clean-ask "$name" "$gb" "$lim" >> "$LOG" 2>&1 & )
    fi
    tell "over:$name" over "name=$name" "gb=$gb" "limit=$lim"
  elif [ $((gb * 100)) -ge $((lim * WARN_PCT)) ]; then
    tell "warn:$name" warn "name=$name" "gb=$gb" "limit=$lim"
  else
    forget "stop:$name"; forget "over:$name"; forget "ask:$name"; forget "warn:$name"
  fi
  say "$name ${gb}/${lim} GB"
done <<< "$usage"
