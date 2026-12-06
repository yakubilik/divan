#!/bin/bash
# Every night: run the isolation probes as each person, and tell the admin's
# phone if any of them no longer holds. A firewall rule dropped by an update,
# a permission widened by mistake: this is the only thing that would notice.
set -uo pipefail
export PATH=/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"
load_site
LOG="$STATE/health.log"
say() { echo "$(stamp) $*" >> "$LOG"; }

bad=""
while read -r name port state rest; do
  [ -n "$name" ] || continue
  [ "$state" = running ] || { say "$name: daemon $state"; continue; }
  out=$(sudo -n "$HELPER" check "$name" 2>&1); rc=$?
  fails=$(echo "$out" | grep -E '^(FAIL|\?\?)' || true)
  # A check that could not run at all proved nothing: that is a failure too.
  if [ $rc -ne 0 ] || ! echo "$out" | grep -q '^ok'; then
    fails="${fails:+$fails
}check did not run (exit $rc): $(echo "$out" | tail -1)"
  fi
  if [ -n "$fails" ]; then
    bad="$bad $name"
    say "$name: FAILED"; echo "$fails" >> "$LOG"
  else
    say "$name: $(echo "$out" | grep -c '^ok') checks ok"
  fi
done <<< "$(sudo -n "$HELPER" list)"

if [ -n "$bad" ]; then
  DIVAN_HOME="$ADMIN_HOME/.divan" "$ADMIN_PY" "$PEOPLE_DIR/push_admin.py" health health "" \
    "people=$bad" "log=$(basename "$LOG")" >> "$LOG" 2>&1 || true
fi
