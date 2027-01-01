#!/bin/sh
# Whether a change can reach the ticket queue's own tests (ustabasi/scripts/test.sh).
#
#     sh scripts/ustabasi-affected.sh [ROOT]
#
# Exits 0, saying why, when the suite has to run, and 1 when nothing it reads
# changed. The change is this tree against its merge base with origin/main:
# its commits, its uncommitted edits and its untracked files. Where that
# comparison cannot be made (no origin/main, no merge base, git fails) it exits
# 0: the suite is never skipped on doubt.
#
# scripts/check.sh asks this in a run with no parts named, unless the run stands
# in for CI. `sh scripts/check.sh ustabasi` runs the suite whatever this says,
# and CI runs it on every push.

ROOT="${1:-$(cd "$(dirname "$0")/.." && pwd)}"

# What the suite reads, in one place. Change this list when the queue starts to
# load or read something from outside ustabasi/; scripts/test_ustabasi_affected.py
# finds the files its code and tests read and fails on one missing here.
reaches() {
  case "$1" in
    # The suite itself and the code it tests.
    ustabasi/*) return 0 ;;
    # The part that runs it, and this list.
    scripts/check.sh|scripts/ustabasi-affected.sh) return 0 ;;
    # What ustabasi/bin/divan_push.py loads from the daemon, which its tests
    # run: the config, the push sender and the language packs, with the
    # modules those import.
    daemon/divan/__init__.py|daemon/divan/config.py|daemon/divan/legacy.py) return 0 ;;
    daemon/divan/push.py|daemon/divan/secret_values.py|daemon/divan/lang.py) return 0 ;;
    # The launchd label of the daemon, which ustabasi/bin/deliver-divan-daemon.py
    # reads out of the daemon's own source, as its test does.
    daemon/divan/__main__.py) return 0 ;;
    # The guide to the queue, which its tests hold to the settings they add.
    docs/ustabasi.md) return 0 ;;
  esac
  return 1
}

git() { command git -C "$ROOT" -c core.quotePath=false "$@"; }

if ! git rev-parse --verify -q origin/main > /dev/null 2>&1; then
  echo "no origin/main to compare with: the suite runs"
  exit 0
fi
if ! base=$(git merge-base HEAD origin/main 2> /dev/null); then
  echo "no merge base with origin/main: the suite runs"
  exit 0
fi
if ! changed=$(git diff --name-only --no-renames "$base" -- && git ls-files --others --exclude-standard); then
  echo "git could not list what changed: the suite runs"
  exit 0
fi

hit=$(printf '%s\n' "$changed" | while IFS= read -r path; do
  if [ -n "$path" ] && reaches "$path"; then echo "$path"; break; fi
done)
if [ -n "$hit" ]; then
  echo "$hit changed: the suite runs"
  exit 0
fi
echo "nothing the suite reads changed since $(git rev-parse --short "$base")"
exit 1
