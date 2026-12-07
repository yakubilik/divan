#!/bin/sh
# The multi-user tools' tests (ops/people): temp folders only, no sudo, no
# launchctl, no network. They need macOS (stat -f, PlistBuddy-shaped plists,
# ACLs, /usr/bin/python3), so elsewhere they say so and pass.
#
#     PYTHON=/path/to/daemon/python sh ops/people/tests/run.sh
#
# PYTHON is the daemon's interpreter: the tests of the door, the board and the
# notice (the last two on a daemon of their own) need its packages, and
# PYTHONPATH is pointed at this tree's daemon folder for them.
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../../.." && pwd)"
PYTHON="${PYTHON:-python3}"
if [ "$(uname -s)" != Darwin ]; then
  echo "ops/people: macOS only, skipped on $(uname -s)"
  exit 0
fi
failed=""
for t in test_root_helpers.py test_requests.py test_notice.py test_door.py test_board.py test_inbox.py test_memory_keeper.py; do
  echo "== $t"
  PYTHONPATH="$ROOT/daemon" "$PYTHON" "$HERE/$t" || failed="$failed $t"
done
# The tools run under the system Python too (launchd and sudo use it): the
# parts that do are run once more with it.
if [ -x /usr/bin/python3 ]; then
  for t in test_root_helpers.py test_requests.py; do
    echo "== $t (/usr/bin/python3)"
    /usr/bin/python3 "$HERE/$t" >/dev/null || failed="$failed $t(/usr/bin/python3)"
  done
fi
find "$ROOT/ops/people" -name __pycache__ -type d -prune -exec rm -rf {} + 2>/dev/null
if [ -n "$failed" ]; then echo "failed:$failed"; exit 1; fi
echo "ops/people: all good"
