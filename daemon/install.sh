#!/usr/bin/env bash
# divan — set up the daemon on this computer.
#
#   ./install.sh        (from a clone: it installs the checkout it sits in)
#
# Installs into a venv next to this script, registers a login service
# (launchd on macOS, systemd --user on Linux) and prints a pairing link.
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NAME="divan"
HAS_PORT="${DIVAN_PORT:+1}"
PORT="${DIVAN_PORT:-8790}"
export DIVAN_HOME="${DIVAN_HOME:-$HOME/.divan}"

say() { printf "\033[1m→\033[0m %s\n" "$*"; }
die() { printf "\033[31m✗\033[0m %s\n" "$*" >&2; exit 1; }

# ── prerequisites ─────────────────────────────────────────────────────────────
HAVE_UV=0
command -v uv >/dev/null && HAVE_UV=1
if [ "$HAVE_UV" -eq 0 ]; then
  command -v python3 >/dev/null || die "python3 not found (install Python 3.11-3.13 or uv)"
  PYV=$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')
  python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' \
    || die "Python 3.11 or newer is required (found $PYV); install Python 3.11-3.13 or uv and re-run"
  case "$PYV" in 3.1[1-3]) ;; *) say "warning: python $PYV — 3.11-3.13 is what this is tested on";; esac
elif command -v python3 >/dev/null; then
  PYV=$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || true)
fi
ask() {                      # ask() "question" -> 0 yes, 1 no. DIVAN_YES=1 answers yes.
  [ "${DIVAN_YES:-}" = "1" ] && return 0
  [ -t 0 ] || return 1       # non-interactive: never assume yes
  printf "\033[1m?\033[0m %s [Y/n] " "$1" >&2
  read -r a </dev/tty || return 1
  case "$a" in [nN]*) return 1;; *) return 0;; esac
}

ensure_node() {
  command -v npm >/dev/null && return 0
  say "Node.js (npm) not found — it is needed to install the claude/codex CLIs"
  if command -v brew >/dev/null; then
    ask "install Node.js with Homebrew?" && brew install node && return 0
  elif command -v apt-get >/dev/null; then
    ask "install Node.js with apt (sudo)?" && sudo apt-get update -qq && sudo apt-get install -y nodejs npm && return 0
  elif command -v dnf >/dev/null; then
    ask "install Node.js with dnf (sudo)?" && sudo dnf install -y nodejs npm && return 0
  fi
  say "install Node.js yourself (nodejs.org), then re-run this script"
  return 1
}

ensure_cli() {               # ensure_cli <binary> <npm package>
  if command -v "$1" >/dev/null; then
    say "$1 already installed ($("$1" --version 2>&1 | head -1))"
    return 0
  fi
  ensure_node || return 1
  ask "install the $1 CLI (npm i -g $2)?" || { say "skipped $1 — those chats will fail until it is installed"; return 1; }
  npm install -g "$2" && say "$1 installed ($("$1" --version 2>&1 | head -1))"
}

if [ "${DIVAN_NO_CLIS:-}" != "1" ]; then
  ensure_cli claude @anthropic-ai/claude-code || true
  ensure_cli codex  @openai/codex || true
fi
command -v tailscale >/dev/null || [ -x /Applications/Tailscale.app/Contents/MacOS/Tailscale ] \
  || say "warning: Tailscale not found — the daemon only listens on the Tailscale address"

# ── venv + package ────────────────────────────────────────────────────────────
VENV="$DIR/.venv"
if [ -x "$VENV/bin/python" ] && ! "$VENV/bin/python" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1; then
  say "recreating venv at $VENV (requires Python 3.11 or newer)"
  rm -rf "$VENV"
elif [ -e "$VENV" ] && [ ! -x "$VENV/bin/python" ]; then
  rm -rf "$VENV"
fi
if [ ! -x "$VENV/bin/python" ]; then
  say "creating venv at $VENV"
  if [ "$HAVE_UV" -eq 1 ]; then uv --no-config venv -p 3.12 "$VENV" >/dev/null
  else python3 -m venv "$VENV"; fi
fi
say "installing the daemon"
if [ "$HAVE_UV" -eq 1 ]; then
  VIRTUAL_ENV="$VENV" uv --no-config pip install -q -e "$DIR"
else
  "$VENV/bin/pip" install -q -e "$DIR"
fi

# ── service ───────────────────────────────────────────────────────────────────
(umask 077 && mkdir -p "$DIVAN_HOME/logs") && chmod 700 "$DIVAN_HOME"
SUFFIX=$("$VENV/bin/python" -c 'import hashlib, os, pathlib; b = (pathlib.Path.home().expanduser().resolve() / ".divan"); t = pathlib.Path(os.environ["DIVAN_HOME"]).expanduser().resolve(); print("" if t == b else hashlib.sha256(str(t).encode("utf-8")).hexdigest()[:8])')
BIN="$VENV/bin/divan"
# The data home holds the chats' database and the logs: private from the start.
# (`mkdir -p -m` would give the mode to the last folder only, so it is made alone.)
if [ ! -d "$DIVAN_HOME" ]; then
  mkdir -p "$(dirname "$DIVAN_HOME")" && mkdir -m 700 "$DIVAN_HOME"
fi
case "$(uname -s)" in
  Darwin)
    LABEL="com.yakup.divan${SUFFIX:+.$SUFFIX}"
    PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
    mkdir -p "$HOME/Library/LaunchAgents"
    PORT_PLIST=""
    if [ -n "$HAS_PORT" ]; then
      PORT_PLIST="
    <key>DIVAN_PORT</key><string>$PORT</string>"
    fi
    cat > "$PLIST" <<PLIST_EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array><string>$BIN</string><string>serve</string></array>
  <key>EnvironmentVariables</key><dict>
    <key>DIVAN_HOME</key><string>$DIVAN_HOME</string>$PORT_PLIST
    <key>PATH</key><string>$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ProcessType</key><string>Interactive</string>
  <key>SoftResourceLimits</key><dict><key>NumberOfFiles</key><integer>8192</integer></dict>
  <key>StandardOutPath</key><string>$DIVAN_HOME/logs/stdout.log</string>
  <key>StandardErrorPath</key><string>$DIVAN_HOME/logs/stderr.log</string>
</dict></plist>
PLIST_EOF
    launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
    launchctl bootstrap "gui/$(id -u)" "$PLIST"
    say "service registered: $LABEL"
    ;;
  Linux)
    if ! command -v systemctl >/dev/null; then
      say "no systemd here — start it yourself with: $BIN serve   (or add it to your init system)"
      SKIP_SERVICE=1
    fi
    UNIT_NAME="$NAME${SUFFIX:+-$SUFFIX}"
    UNIT="$HOME/.config/systemd/user/$UNIT_NAME.service"
    mkdir -p "$(dirname "$UNIT")"
    PORT_UNIT=""
    if [ -n "$HAS_PORT" ]; then
      PORT_UNIT="
Environment=DIVAN_PORT=$PORT"
    fi
    cat > "$UNIT" <<UNIT_EOF
[Unit]
Description=divan daemon
After=network-online.target

[Service]
ExecStart=$BIN serve
Environment=DIVAN_HOME=$DIVAN_HOME$PORT_UNIT
Restart=always
RestartSec=3

[Install]
WantedBy=default.target
UNIT_EOF
    if [ "${SKIP_SERVICE:-}" = "1" ]; then
      "$BIN" serve >"$DIVAN_HOME/logs/daemon.log" 2>&1 &
      say "started in the background (pid $!)"
    else
      systemctl --user daemon-reload
      systemctl --user enable --now "$UNIT_NAME.service"
      loginctl enable-linger "$(id -un)" 2>/dev/null || say "note: run 'sudo loginctl enable-linger $(id -un)' to keep it running after logout"
      say "service registered: $UNIT_NAME.service"
    fi
    ;;
  *) die "unsupported OS: $(uname -s)";;
esac

# ── first pairing ─────────────────────────────────────────────────────────────
for _ in $(seq 1 20); do
  curl -s -m 1 "http://127.0.0.1:$PORT/health" >/dev/null 2>&1 && break
  sleep 1
done
echo
say "pair your phone (open this link on the phone, or scan the QR):"
echo
"$BIN" pair --name "$(hostname -s) phone"
