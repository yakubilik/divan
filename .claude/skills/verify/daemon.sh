#!/bin/sh
# A daemon of this checkout's own code, to try a change on: its own home, its
# own port, a scripted agent that spends nothing, a sample product and a chat.
# It never touches the daemon the person uses.
#
#     sh .claude/skills/verify/daemon.sh start            builds the panel, starts it, prints its folder
#     sh .claude/skills/verify/daemon.sh restart FOLDER   the same home again, on the code as it is now
#     sh .claude/skills/verify/daemon.sh stop FOLDER      stops it and removes its folder
#
# In FOLDER: `link` opens the panel signed in, `serve.log` is the daemon's
# output, `home/` its home, `projects/` the folder its chats may work in.
# `REAL=1 ... start` answers with the computer's own sign-in instead of the
# script, which spends the plan's tokens.
set -eu
ROOT=$(cd "$(dirname "$0")/../../.." && pwd)
DO=${1:-}
H=${2:-}
PID=""

running() { [ -n "$PID" ] && kill -0 "$PID" 2>/dev/null; }
halt() {
  running || return 0
  kill "$PID" 2>/dev/null || true
  for _ in 1 2 3 4 5 6 7 8 9 10; do running || return 0; sleep 1; done
  kill -9 "$PID" 2>/dev/null || true
}
serve() {
  nohup "$PYTHON" -m divan serve --bind 127.0.0.1 >> "$H/serve.log" 2>&1 < /dev/null &
  PID=$!
  echo "$PID" > "$H/verify.pid"
  i=0
  until "$PYTHON" -c "import socket; socket.create_connection(('127.0.0.1', $DIVAN_PORT), 1)" 2>/dev/null; do
    i=$((i + 1))
    [ "$i" -lt 60 ] && running || { tail -20 "$H/serve.log" >&2; return 1; }
    sleep 1
  done
}

case "$DO" in
  start) ;;
  restart|stop)
    # Only a folder of this script's: what is killed and removed is read from it.
    case "$H" in /tmp/divan-verify.??????) ;; *) echo "not a folder this script made: $H" >&2; exit 2 ;; esac
    PID=$(cat "$H/verify.pid")
    halt
    [ "$DO" = restart ] || { rm -rf "$H"; exit 0; } ;;
  *) sed -n '2,14p' "$0" >&2; exit 2 ;;
esac

MAIN=$(dirname "$(git -C "$ROOT" rev-parse --path-format=absolute --git-common-dir)")
if [ -z "${PYTHON:-}" ]; then
  for p in "$ROOT"/daemon/.venv*/bin/python "$MAIN"/daemon/.venv*/bin/python; do
    [ -x "$p" ] && PYTHON=$p && break
  done
fi
[ -d "$ROOT/web/node_modules" ] || (cd "$ROOT/web" && npm ci --prefer-offline --no-audit --no-fund >&2)
(cd "$ROOT/web" && npm run build >&2)

# Nothing of the chat this runs in is passed on: its DIVAN_HOME is the live one.
for v in $(env | sed -n 's/^\(DIVAN_[A-Z_]*\)=.*/\1/p'); do unset "$v"; done
export PYTHONPATH="$ROOT/daemon"

if [ "$DO" = restart ]; then
  DIVAN_PORT=$(cat "$H/port")
  export DIVAN_HOME="$H/home" HERMES_HOME="$H/hermes" DIVAN_PORT
  serve
  exit
fi

H=$(mktemp -d /tmp/divan-verify.XXXXXX)          # short: a socket's path under it has to fit
trap 'halt; rm -rf "$H"' EXIT
DIVAN_PORT=$("$PYTHON" -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')
echo "$DIVAN_PORT" > "$H/port"
export DIVAN_HOME="$H/home" HERMES_HOME="$H/hermes" DIVAN_PORT
mkdir "$H/home" "$H/hermes" "$H/projects"
{
  [ "${REAL:-}" = 1 ] || echo 'demo = true'
  echo 'default_lang = "en"'                      # the names in the code are the names on the screen
  echo 'talk = false'
  echo 'auto_update = false'
  echo "allowed_roots = [\"$(cd "$H" && pwd -P)/projects\"]"
} > "$DIVAN_HOME/config.toml"
serve
[ "${REAL:-}" = 1 ] || "$PYTHON" -m divan demo-seed >&2
(umask 077; "$PYTHON" -m divan web --no-open 2>/dev/null | grep '^http' > "$H/link")
trap - EXIT
echo "$H"
