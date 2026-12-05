#!/bin/sh
# Offline daemon tests, shared by local checks, CI and release. Loopback peers
# and fake CLIs are fixtures; no signed-in daemon or model turn is needed.
# scripts/e2e.py and scripts/smoke.py are manual live checks, outside discovery.
#
#     PYTHON=.venv312/bin/python sh scripts/ci.sh
#     sh scripts/ci.sh --list                 # discover without executing

cd "$(dirname "$0")/.." || exit 2
PYTHON="${PYTHON:-python}"
case "${1:-}" in ""|--list) ;; *) echo "usage: ci.sh [--list]" >&2; exit 2 ;; esac

# Tests requiring a real account or desktop stay manual, by name.
# test_ask_for_live.py is an offline config fixture despite its name.
TESTS=""
for t in scripts/test_*.py; do
  [ -f "$t" ] || continue
  case "$t" in
    scripts/test_live.py) continue ;; # Real Claude CLI, real account, paid turns.
    scripts/test_screen.py) continue ;; # Reads/writes the real OS clipboard; needs a desktop.
  esac
  TESTS="$TESTS $t"
done
[ -n "$TESTS" ] || { echo "no standalone daemon tests found" >&2; exit 1; }
if [ "${1:-}" = --list ]; then
  for t in $TESTS; do echo "$t"; done
  echo "pytest: tests/"
  exit 0
fi

# Direct invocations get the same isolation as scripts/check.sh. Keep socket
# paths short on macOS, and make subprocess imports use this checkout too.
SCRATCH="$(mktemp -d /tmp/divan-ci.XXXXXX)" || exit 1
trap 'rm -rf "$SCRATCH"' EXIT
trap 'exit 130' INT TERM
export DIVAN_HOME="$SCRATCH/home" TMPDIR="$SCRATCH/tmp"
# Hermes Agent's home as well: an agent's chat may start an installed Hermes
# (agent_memory.py), and the person's own ~/.hermes is not the tests'.
export HERMES_HOME="$SCRATCH/hermes"
unset DIVAN_KEYCHAIN   # a person daemon's keychain file (divan/keychain.py) is not the tests'
export DIVAN_LANG_DIR="$SCRATCH/lang" DIVAN_SHARED_LANG_DIR="$SCRATCH/shared-lang"
export DIVAN_BRAND_DIR="$SCRATCH/brand" DIVAN_SHARED_BRAND_DIR="$SCRATCH/shared-brand"
export PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}"
mkdir -p "$DIVAN_HOME" "$TMPDIR" "$HERMES_HOME"

failed=""
for t in $TESTS; do
  echo "── $t"
  if ! "$PYTHON" "$t"; then
    echo "── $t FAILED"
    failed="$failed $t"
  fi
done
if ! "$PYTHON" -m pytest -q tests; then
  failed="$failed pytest"
fi

if [ -n "$failed" ]; then
  echo "failed:$failed"
  exit 1
fi
echo "all passed"
