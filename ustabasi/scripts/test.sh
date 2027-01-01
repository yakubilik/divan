#!/bin/sh
# The one way to run ustabasi's tests: every tests/test_*.py module in its own process,
# USTABASI_TEST_JOBS (6) at a time. One module after another took past the check stage's
# 45-minute ceiling (night watch A23, 16 Oct 2026: seven checks killed with no failing
# test, #301 reported FAILED for correct code).
#
#   scripts/test.sh                       every module
#   scripts/test.sh test_loop.py ...      only these
#
# A passing module prints one `ok` line. A failing one prints `FAIL <module>` and its whole
# output the moment it finishes, not at the end, so a run killed at the ceiling still shows
# what had already failed. Exits 1 when any module failed.
#
# Each `ok`/`FAIL` line ends with the module's wall-clock seconds, and the run ends with
# the five slowest modules: the suite took 37-40 min on a loaded Mac and was killed at the
# check ceiling on #344 and #345 with nobody knowing which modules were slow (19 Oct 2026).
#
# The modules run with a Divan home (DIVAN_HOME) and scratch folder (TMPDIR) of their own,
# resolved to physical paths so macOS's /tmp and /var symlinks match Path.resolve(): the
# delivery stage restarts the daemon that DIVAN_HOME names, and a chat's environment names
# the running one.
set -u
root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root" || exit 2
jobs=${USTABASI_TEST_JOBS:-6}
py=${PYTHON:-python3}
raw=$(mktemp -d "${TMPDIR:-/tmp}/ustabasi-test.XXXXXX") || exit 2
out="$raw"
trap 'rm -rf "$out"' EXIT
trap 'exit 130' INT TERM
out=$(cd "$raw" && pwd -P) || { out="$raw"; exit 2; }
DIVAN_HOME="$out/divan-home"
TMPDIR="$out/tmp"
mkdir -p "$DIVAN_HOME" "$TMPDIR" || exit 2
export DIVAN_HOME TMPDIR

if [ $# -gt 0 ]; then
    printf '%s\n' "$@"
else
    ls tests | grep -E '^test_.*\.py$'
fi > "$out/modules"
[ -s "$out/modules" ] || { echo "no test modules found" >&2; exit 2; }

# one module: run it, keep its output, and on failure print it under a lock so two
# failures finishing together do not interleave
export out py
xargs -P "$jobs" -I{} sh -c '
    m=$1
    t0=$(date +%s)
    "$py" -m unittest discover -s tests -p "$m" > "$out/$m.log" 2>&1
    rc=$?
    secs=$(( $(date +%s) - t0 ))
    echo "$secs $m" > "$out/$m.secs"
    if [ "$rc" -eq 0 ]; then
        echo "ok   $m ${secs}s"
    else
        touch "$out/$m.failed"
        until mkdir "$out/print.lock" 2>/dev/null; do sleep 0.1; done
        echo "FAIL $m ${secs}s"
        cat "$out/$m.log"
        echo
        rmdir "$out/print.lock"
    fi
' sh {} < "$out/modules"

# the five slowest, printed on every way out below
slowest() {
    ls "$out" | grep -q '\.secs$' || return 0
    echo "slowest modules:"
    cat "$out"/*.secs | sort -rn | head -5 | while read -r secs m; do
        printf '  %5ss  %s\n' "$secs" "$m"
    done
}

total=$(wc -l < "$out/modules" | tr -d " ")
failed=$(ls "$out" | grep -c '\.failed$')
if [ "$failed" -gt 0 ]; then
    echo "FAILED: $failed of $total test modules:"
    ls "$out" | grep '\.failed$' | sed 's/\.failed$//; s/^/  /'
    slowest
    exit 1
fi
# a module that never ran (xargs killed, a name that does not exist) is no pass
ran=$(ls "$out" | grep -c '\.log$')
if [ "$ran" -ne "$total" ]; then
    echo "only $ran of $total test modules ran" >&2
    slowest
    exit 1
fi
echo "OK: $total test modules"
slowest
