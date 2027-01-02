#!/usr/bin/env bash
# Fixture tests for mac-security-audit.sh. Exit 0 on success.
set -eu
here="$(cd "$(dirname "$0")" && pwd)"
S="$here/mac-security-audit.sh"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
H="$T/home"
fail() { echo "FAIL: $*" >&2; exit 1; }

mkdir -p "$H/.divan" "$H/.ssh" "$H/projects/app/secrets" "$H/projects/repo"
echo 'X=1' > "$H/projects/app/.env"; chmod 644 "$H/projects/app/.env"
chmod 755 "$H/projects/app/secrets" "$H/.divan"
echo x > "$H/.divan/db.sqlite"; chmod 644 "$H/.divan/db.sqlite"
chmod 755 "$H/.ssh"
# tracked secret file + key-like string in a repo
git -C "$H/projects/repo" init -q
echo 'K=1' > "$H/projects/repo/.env"
fake="AKIA$(printf 'ABCDEFGHIJKLMNOP')"
fake_cf="cfpat-$(printf '0123456789abcdefghij')"
fake_tg="123456789:AA$(printf '0123456789abcdefghijklmnopqrstuvw')"
printf 'aws=%s\ncf=%s\ntg=%s\n' "$fake" "$fake_cf" "$fake_tg" > "$H/projects/repo/notes.txt"
git -C "$H/projects/repo" add -A
git -C "$H/projects/repo" -c user.email=a@b -c user.name=t commit -qm init

export AUDIT_HOME="$H" AUDIT_ROOTS="$H/projects" AUDIT_SYSTEM=0 AUDIT_REPORT="$T/report.md"
snap() { find "$H" -not -path '*/.git/*' -exec stat -f '%N %Lp' {} + | sort; }

# 1. read-only run changes no mode
snap > "$T/before"
out="$(bash "$S")"
snap > "$T/after"
cmp -s "$T/before" "$T/after" || fail "read-only run changed modes"
echo "$out" | grep -q 'wrong mode' || fail "read-only run did not report wrong modes"
echo "$out" | grep -q 'TRACKED in git' || fail "tracked .env not reported"
echo "$out" | grep -q 'aws' || fail "aws-like string not reported"
echo "$out" | grep -q 'cfpat' || fail "cfpat-like string not reported"
echo "$out" | grep -q 'telegram' || fail "telegram-like string not reported"

# 4. no secret values in output or report
for blob in "$out" "$(cat "$T/report.md")"; do
  echo "$blob" | grep -q "$fake" && fail "secret value leaked"
  echo "$blob" | grep -q "$fake_cf" && fail "cfpat value leaked"
  echo "$blob" | grep -q "$fake_tg" && fail "telegram value leaked"
  echo "$blob" | grep -q 'K=1' && fail ".env content leaked"
done

# 2. --fix repairs modes
bash "$S" --fix >/dev/null
[ "$(stat -f %Lp "$H/projects/app/.env")" = 600 ] || fail ".env not 600"
[ "$(stat -f %Lp "$H/projects/app/secrets")" = 700 ] || fail "secrets not 700"
[ "$(stat -f %Lp "$H/.divan")" = 700 ] || fail "rac dir not 700"
[ "$(stat -f %Lp "$H/.divan/db.sqlite")" = 600 ] || fail "db not 600"
[ "$(stat -f %Lp "$H/.ssh")" = 700 ] || fail ".ssh not 700"
grep -q 'Needs a person' "$T/report.md" || fail "report lacks needs section"

# 3. repository-configured commands (fsmonitor, hooks, embedded bare repo) never run
cat > "$T/monitor.sh" <<EOF
#!/bin/sh
: > "$T/monitor-ran"
exit 0
EOF
chmod +x "$T/monitor.sh"
git -C "$H/projects/repo" config core.fsmonitor "$T/monitor.sh"
mkdir -p "$H/projects/embedded"
git init -q --bare "$H/projects/embedded"
git -C "$H/projects/embedded" config core.fsmonitor "$T/monitor.sh"
echo 'E=1' > "$H/projects/embedded/.env"
bash "$S" >/dev/null
[ ! -e "$T/monitor-ran" ] || fail "repository-configured command ran during audit"

# 5. history scan timeout still reports keys already matched before the deadline
mkdir -p "$T/hist/repo" "$T/slowbin"
git -C "$T/hist/repo" init -q
hist_key="AKIA$(printf 'ZYXWVUTSRQPONMLK')"
echo "k=$hist_key" > "$T/hist/repo/history-only.txt"
git -C "$T/hist/repo" add history-only.txt
git -C "$T/hist/repo" -c user.email=a@b -c user.name=t commit -qm first
git -C "$T/hist/repo" rm -q history-only.txt
git -C "$T/hist/repo" -c user.email=a@b -c user.name=t commit -qm remove
REAL_GIT="$(command -v git)"
cat > "$T/slowbin/git" <<EOF
#!/bin/sh
"$REAL_GIT" "\$@"
rc=\$?
for a in "\$@"; do
  if [ "\$a" = "log" ]; then sleep 3; break; fi
done
exit \$rc
EOF
chmod +x "$T/slowbin/git"
hout="$(PATH="$T/slowbin:$PATH" AUDIT_ROOTS="$T/hist" AUDIT_HISTORY_TIMEOUT=1 bash "$S")"
echo "$hout" | grep -q 'aws — history-only.txt' || fail "timed-out history scan dropped earlier match"
echo "$hout" | grep -q 'scan timed out (partial)' || fail "timed-out history scan did not mark partial"
echo "$hout" | grep -q "$hist_key" && fail "timed-out history scan leaked secret value"

# 6. Screen Sharing checks the system daemon rather than user-domain agents
mkdir -p "$T/sysbin"
cat > "$T/sysbin/fdesetup" <<'EOF'
#!/bin/sh
echo "FileVault is On."
EOF
cat > "$T/sysbin/systemsetup" <<'EOF'
#!/bin/sh
echo "Remote Login: Off"
EOF
cat > "$T/sysbin/defaults" <<'EOF'
#!/bin/sh
exit 1
EOF
cat > "$T/sysbin/lsof" <<'EOF'
#!/bin/sh
exit 0
EOF
cat > "$T/sysbin/nc" <<'EOF'
#!/bin/sh
exit 1
EOF
cat > "$T/sysbin/launchctl" <<'EOF'
#!/bin/sh
case "$*" in
  list)
    printf -- "-\t0\tcom.apple.screensharing.agent\n-\t0\tcom.apple.screensharing.MessagesAgent\n"
    exit 0 ;;
  "print-disabled system")
    if [ "${FAKE_SS_ENABLED:-0}" = 1 ]; then
      printf '\t\t"com.apple.screensharing" => enabled\n'
    else
      printf '\t\t"com.apple.screensharing" => disabled\n'
    fi
    exit 0 ;;
  "print system/com.apple.screensharing")
    [ "${FAKE_SS_ENABLED:-0}" = 1 ] && exit 0 || exit 1 ;;
esac
exit 1
EOF
chmod +x "$T/sysbin/"*
sout_off="$(PATH="$T/sysbin:$PATH" AUDIT_ROOTS="$T/empty" AUDIT_SYSTEM=1 FAKE_SS_ENABLED=0 bash "$S")"
echo "$sout_off" | grep -q '^- Screen Sharing: off$' || fail "user screensharing agents reported Screen Sharing ON"
sout_on="$(PATH="$T/sysbin:$PATH" AUDIT_ROOTS="$T/empty" AUDIT_SYSTEM=1 FAKE_SS_ENABLED=1 bash "$S")"
echo "$sout_on" | grep -q '^- Screen Sharing: ON$' || fail "enabled system screensharing daemon not reported ON"

echo "ok"
