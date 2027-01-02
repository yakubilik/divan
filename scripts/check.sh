#!/bin/sh
# Every check CI runs, on this computer, side by side.
#
#     sh scripts/check.sh                 # all seven parts
#     sh scripts/check.sh daemon web      # only those
#
# The parts are the jobs of .github/workflows/ci.yml, command for command:
# audit, docs, daemon, ustabasi, app, web; and people, the multi-user tools of
# ops/people, which need macOS and so are checked here, not on CI. Each writes
# to a log of its own; the last lines printed say which passed, and a failed
# part's log tail is shown. The exit status is non-zero if any part failed.
#
# With no parts named, the ticket queue's suite (`ustabasi`) runs only when the
# change can reach it, as scripts/ustabasi-affected.sh decides and lists;
# otherwise its closing line says `skipped`, and CI runs it on every push.
# `sh scripts/check.sh ustabasi` always runs it, and so does a run the queue
# starts in place of CI (USTABASI_LOCAL_CI=1).
#
# This is the check to wait for before a merge. GitHub runs the same jobs on
# Linux and on the two ends of the Python range, which this cannot; that run
# is a second opinion to read afterwards, not something to wait on.
#
# From a git worktree it borrows what the main checkout has installed: its
# daemon venv, and its node_modules when the lockfile is the same and was
# installed since it last changed (a link, removed again at the end: a pull
# that adds a dependency leaves the main checkout's install behind it until
# someone runs npm there). Otherwise it installs with `npm ci`. Set PYTHON
# to choose the interpreter. The web part builds the panel into this tree's
# daemon/divan/webui, as `npm run build` always does.
#
# It trusts what is installed. A node_modules already here is used as it is,
# and a new dependency in pyproject.toml is not installed for you; CI installs
# from nothing every time, on Node 22, and is where that difference shows.

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MAIN="$(dirname "$(git -C "$ROOT" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)")"
[ -d "$MAIN" ] || MAIN="$ROOT"

if [ -z "$PYTHON" ]; then
  for p in "$ROOT"/daemon/.venv*/bin/python "$MAIN"/daemon/.venv*/bin/python; do
    [ -x "$p" ] && { PYTHON="$p"; break; }
  done
fi
PYTHON="${PYTHON:-python3}"

# In /tmp, not $TMPDIR: inside a Divan chat $TMPDIR is a folder of the running
# daemon's home, and tests that ask "is this path inside the daemon's home?"
# then get yes for their own scratch files. Physical path: on macOS /tmp links
# to /private/tmp, and tests hold scratch paths against resolved ones.
LOGS="$(mktemp -d /tmp/divan-check.XXXXXX)"
LOGS="$(cd "$LOGS" && pwd -P)"
LINKED=""
# The links go whatever ends the run. A Ctrl-C also stops the parts: they run
# in the background, where the shell has them ignore the interrupt itself, so
# the whole process group is told to end.
unlink_modules() { for d in $LINKED; do rm -f "$ROOT/$d/node_modules"; done; LINKED=""; }
trap unlink_modules EXIT
trap 'unlink_modules; rm -rf "$LOGS"; trap - TERM; kill -TERM 0; exit 130' INT TERM

modules() {                       # modules <dir> <npm ci flags>
  [ -d "$ROOT/$1/node_modules" ] && return 0
  if [ "$MAIN" != "$ROOT" ] && [ -d "$MAIN/$1/node_modules" ] \
     && cmp -s "$ROOT/$1/package-lock.json" "$MAIN/$1/package-lock.json" \
     && [ ! "$MAIN/$1/package-lock.json" -nt "$MAIN/$1/node_modules/.package-lock.json" ]; then
    ln -s "$MAIN/$1/node_modules" "$ROOT/$1/node_modules" && LINKED="$LINKED $1"
  else
    (cd "$ROOT/$1" && npm ci $2)
  fi
}

part_audit() {
  cd "$ROOT" && "$PYTHON" scripts/test_audit.py && "$PYTHON" scripts/audit.py \
    && "$PYTHON" scripts/test_i18n_keys.py && "$PYTHON" scripts/test_required_checks.py \
    && "$PYTHON" scripts/test_no_old_name.py && "$PYTHON" scripts/test_async_blocking.py \
    && "$PYTHON" scripts/test_ustabasi_affected.py
}

part_docs() {
  cd "$ROOT" && "$PYTHON" scripts/test_check_links.py && "$PYTHON" scripts/check-links.py
}

part_daemon() {
  # A home of its own, whatever this shell was given: a chat's environment
  # names the running daemon's.
  DIVAN_HOME="$LOGS/home"; TMPDIR="$LOGS/tmp"; export DIVAN_HOME TMPDIR
  mkdir -p "$DIVAN_HOME" "$TMPDIR"
  # This tree's code, also for what a test starts as `python -m divan...` from
  # another folder: a borrowed venv's own `divan` is the main checkout's.
  PYTHONPATH="$ROOT/daemon"; export PYTHONPATH
  cd "$ROOT/daemon" && "$PYTHON" -c "import divan, divan.server" || return 1
  # ci.sh's two halves, the scripts and pytest, side by side: each runs one test
  # after another, and one after the other they were the longest part of the
  # check by far. Each run of ci.sh makes a scratch home of its own. A failed
  # half's output comes last, where the tail of this part's log is shown.
  PYTHON="$PYTHON" sh scripts/ci.sh --scripts > "$LOGS/daemon-scripts.log" 2>&1 &
  scripts=$!
  PYTHON="$PYTHON" sh scripts/ci.sh --pytest > "$LOGS/daemon-pytest.log" 2>&1
  pytest_rc=$?
  wait "$scripts"
  scripts_rc=$?
  if [ "$scripts_rc" -ne 0 ]; then
    cat "$LOGS/daemon-pytest.log" "$LOGS/daemon-scripts.log"
  else
    cat "$LOGS/daemon-scripts.log" "$LOGS/daemon-pytest.log"
  fi
  [ "$scripts_rc" -eq 0 ] && [ "$pytest_rc" -eq 0 ]
}

part_ustabasi() {
  # The ticket queue's own suite. scripts/test.sh gives its modules a Divan home
  # of their own; scratch files go here rather than under a chat's $TMPDIR, as
  # for the daemon part.
  TMPDIR="$LOGS/ustabasi-tmp"; export TMPDIR
  mkdir -p "$TMPDIR"
  sh "$ROOT/ustabasi/scripts/test.sh"
}

part_people() {
  # A daemon home of its own, as for the daemon part.
  DIVAN_HOME="$LOGS/people-home"; export DIVAN_HOME
  mkdir -p "$DIVAN_HOME"
  PYTHON="$PYTHON" sh "$ROOT/ops/people/tests/run.sh" \
    && bash "$ROOT/scripts/test_mac_audit.sh"
}

part_app() {
  cd "$ROOT/app" && npx tsc --noEmit \
    && PY="$PYTHON" npm test
}

part_web() {
  cd "$ROOT/web" && npm run build && PY="$PYTHON" npm test || return 1
  if [ -e ../daemon/divan/webui/dev-host.json ]; then
    echo "dev-host.json shipped in the panel build" >&2; return 1
  fi
  test -s ../daemon/divan/webui/build.json
}

PARTS="${*:-audit docs daemon ustabasi app web people}"
for part in $PARTS; do
  case "$part" in audit|docs|daemon|ustabasi|app|web|people) ;; *) echo "no such part: $part" >&2; exit 2 ;; esac
done
# The queue's suite is the longest part by CPU; in a run with no parts named it
# is left out when nothing it reads changed (exit 1, and only that: any other
# answer runs it). Not when this run stands in for CI, which then runs nothing.
SKIPPED=""
if [ $# -eq 0 ] && [ -z "${USTABASI_LOCAL_CI:-}" ]; then
  sh "$ROOT/scripts/ustabasi-affected.sh" "$ROOT" > "$LOGS/ustabasi.why" 2>&1
  [ $? -eq 1 ] && SKIPPED="ustabasi"
fi
# Installed before anything runs, and not side by side: two `npm ci` at once
# fight over the cache.
for part in $PARTS; do
  case "$part" in
    app) modules app --legacy-peer-deps > "$LOGS/app.install.log" 2>&1 || { echo "app: npm ci failed, see $LOGS/app.install.log"; exit 1; } ;;
    web) modules web "" > "$LOGS/web.install.log" 2>&1 || { echo "web: npm ci failed, see $LOGS/web.install.log"; exit 1; } ;;
  esac
done

for part in $PARTS; do
  [ "$part" = "$SKIPPED" ] && continue
  (
    began=$(date +%s)
    ( "part_$part" ) > "$LOGS/$part.log" 2>&1
    echo "$? $(( $(date +%s) - began ))" > "$LOGS/$part.rc"
  ) &
done
wait
unlink_modules

failed=""
for part in $PARTS; do
  if [ "$part" = "$SKIPPED" ]; then
    echo "skipped $part (nothing it tests changed; CI runs it)"
    continue
  fi
  rc="killed"; secs="?"
  [ -f "$LOGS/$part.rc" ] && read -r rc secs < "$LOGS/$part.rc"
  if [ "$rc" = "0" ]; then
    echo "ok      $part (${secs}s)"
  else
    echo "FAILED  $part (${secs}s), the end of $LOGS/$part.log:"
    tail -n 25 "$LOGS/$part.log" | sed 's/^/    /'
    failed="$failed $part"
  fi
done
echo "daemon tests ran on $("$PYTHON" -c 'import platform; print("Python", platform.python_version(), "on", platform.system())')"
if [ -n "$failed" ]; then
  echo "failed:$failed (logs kept in $LOGS)"
  exit 1
fi
rm -rf "$LOGS"
echo "all parts passed"
