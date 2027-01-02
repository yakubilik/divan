#!/bin/bash
# Keep the company repos' mirrors fresh (repos.conf of the site pack), and the
# shared code everybody else's daemon runs (paths.code) on the commit the
# admin's own checkout is on, and the shared Hermes Agent (paths.hermes) on the
# commit the admin's own Hermes is on; restart their daemons when either moved.
# Then say, once, when the root helpers installed on this computer are no
# longer the ones in the checkout (they are installed by a sudo the admin
# types: `divan-people install`; nothing here ever runs as root but through
# `sudo -n divan-person`).
#
# The admin's checkout follows origin/main by itself (the daemon's updater).
# This follows that checkout rather than GitHub, so people only ever run a
# commit the admin's daemon has already pulled.
#
#   update-people.sh            everything
#   update-people.sh mirrors    the mirrors only
set -euo pipefail
export PATH=/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin

. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"
load_site
if [ -n "${DIVAN_PEOPLE_CONF:-}" ] && [ "$(id -u)" != 0 ]; then
  HELPER=${DIVAN_PEOPLE_HELPER:-$HELPER}
  [ -z "${DIVAN_PEOPLE_PATH:-}" ] || export PATH="$DIVAN_PEOPLE_PATH:$PATH"
fi
HELPER_TIMEOUT=${UPDATE_PEOPLE_TIMEOUT:-300}
SRC=$CHECKOUT
DST=$CODE
LOG=${UPDATE_PEOPLE_LOG:-$STATE/update-people.log}
say() { echo "$(stamp) $*" >> "$LOG"; }

# Run a helper call in its own process group with a hard time limit, so one
# person's hung process never holds up updates for everybody else. When the
# caller is non-root and the child is setuid sudo, kill returns EPERM: WNOHANG
# and owned output pipes ensure the caller still moves on with exit 124.
TIMED_PERL='
  use POSIX qw(:sys_wait_h);
  my $limit = shift @ARGV;
  pipe(my $or, my $ow) or die "pipe: $!";
  pipe(my $er, my $ew) or die "pipe: $!";
  my $p = fork();
  die "fork: $!" unless defined $p;
  if ($p == 0) {
    POSIX::setsid() >= 0 or die "setsid: $!";
    close $or; close $er;
    open(STDOUT, ">&", $ow) or POSIX::_exit(126);
    open(STDERR, ">&", $ew) or POSIX::_exit(126);
    close $ow; close $ew;
    exec @ARGV or POSIX::_exit(127);
  }
  close $ow; close $ew;
  if ($limit > 0) {
    $SIG{ALRM} = sub {
      kill "TERM", -$p;
      kill "CONT", -$p;
      select(undef, undef, undef, 0.2);
      kill "KILL", -$p;
      for (1..6) {
        last if waitpid($p, WNOHANG) != 0;
        select(undef, undef, undef, 0.05);
      }
      POSIX::_exit(124);
    };
    alarm($limit);
  }
  my %open = (fileno($or) => [$or, \*STDOUT], fileno($er) => [$er, \*STDERR]);
  my ($reaped, $status) = (0, 0);
  while (keys %open) {
    my $rin = "";
    for my $fd (keys %open) { vec($rin, $fd, 1) = 1; }
    my $n = select(my $rout = $rin, undef, undef, $reaped ? 0 : 0.1);
    if ($n > 0) {
      for my $fd (keys %open) {
        next unless vec($rout, $fd, 1);
        my $buf = "";
        my $r = sysread($open{$fd}[0], $buf, 4096);
        if (!$r) {
          close $open{$fd}[0];
          delete $open{$fd};
        } else {
          my $off = 0;
          while ($off < $r) {
            my $w = syswrite($open{$fd}[1], $buf, $r - $off, $off);
            last unless defined $w && $w > 0;
            $off += $w;
          }
        }
      }
    } elsif ($reaped) {
      for my $fd (keys %open) { close $open{$fd}[0]; }
      %open = ();
    }
    if (!$reaped && waitpid($p, WNOHANG) > 0) {
      $reaped = 1;
      $status = $?;
    }
  }
  if (!$reaped) {
    while (waitpid($p, 0) < 0) {}
    $status = $?;
  }
  alarm(0);
  exit(($status & 127) ? (128 + ($status & 127)) : ($status >> 8));
'
run_timed() {
  local limit=$1; shift
  /usr/bin/perl -e "$TIMED_PERL" "$limit" "$@"
}

# The root helpers and site.conf, against what the checkout would install:
# one log line when that changes, none while it stays the same.
root_drift() {
  local now was="" f="$STATE/update-people.drift"
  now=$(/usr/bin/python3 -I "$PEOPLE_DIR/divan-people" install --check --brief 2>&1 | head -20 || true)
  [ -f "$f" ] && was=$(cat "$f")
  [ "$now" = "$was" ] && return 0
  printf '%s' "$now" > "$f"
  if [ -n "$now" ]; then
    say "root helpers differ from the checkout; run: sudo python3 $PEOPLE_DIR/divan-people install"
    printf '%s\n' "$now" | sed 's/^/    /' >> "$LOG"
  else
    say "root helpers match the checkout"
  fi
}

# Company repos: a bare mirror of every repo in repos.conf at
# <paths.repos>/<name>.git, which people's agents clone and fetch from to build
# prototypes. The admin owns them; people (the people's group, inherited from
# the mirrors' folder, which divan-people install made) may read, never write,
# so nobody but the admin can push. Directories are 2750 and files 0640; where
# the system will not keep the setgid bit, directories are 0750 (a folder's
# group comes from its parent on macOS either way). GitHub is reached with the
# admin's own git credentials (gh's credential helper); nothing secret is
# written in a mirror.
#
# A new repo is cloned beside its place and moved in only when complete. An
# existing one is fetched atomically: a failed fetch moves no ref, and is one
# line in the log. Nothing here ends the run: the steps below still owe
# their updates.
REPOS=${DIVAN_REPOS:-$REPOS}
REPOS_CONF=${DIVAN_REPOS_CONF:-$SITE/repos.conf}
mirror_modes() {
  local dirmode=0750
  chmod 2750 "$1" 2>/dev/null && [ -g "$1" ] && dirmode=2750
  find "$1" -type d ! -perm "$dirmode" -exec chmod "$dirmode" {} + 2>/dev/null &&
    find "$1" -type f ! -perm 0640 -exec chmod 0640 {} + 2>/dev/null
}
first_line() { tr '\n' ' ' < "$1" | cut -c1-300; }
mirrors() (
  umask 027
  export GIT_TERMINAL_PROMPT=0
  [ -f "$REPOS_CONF" ] && [ -d "$REPOS" ] && [ -w "$REPOS" ] || exit 0
  err=$(mktemp) || exit 1
  trap 'rm -f "$err"' EXIT
  while read -r -u 3 name url rest; do
    case "$name" in ''|'#'*) continue ;; esac
    if ! [[ "$name" =~ ^[a-z0-9][a-z0-9_-]{0,62}$ ]] || [ -n "$rest" ] ||
       ! [[ "$url" =~ ^(https://github\.com/[A-Za-z0-9._-]+/[A-Za-z0-9._-]+|file:///[A-Za-z0-9._/-]+)$ ]]; then
      say "mirrors: '$name $url' in repos.conf is not NAME URL (a GitHub https address); skipped"
      continue
    fi
    m="$REPOS/$name.git"
    if [ -L "$m" ] || { [ -e "$m" ] && [ ! -d "$m" ]; }; then
      say "mirrors: $m is not a folder; skipped"
    elif [ -d "$m" ]; then
      if git -C "$m" fetch -q --prune --atomic --no-write-fetch-head "$url" \
           '+refs/heads/*:refs/heads/*' '+refs/tags/*:refs/tags/*' 2>"$err" </dev/null; then
        if [ "$(git -C "$m" config --get remote.origin.url 2>/dev/null)" != "$url" ]; then
          git -C "$m" config remote.origin.url "$url" 2>/dev/null || true
        fi
        mirror_modes "$m" || say "mirrors: could not set the modes of $m"
      else
        say "mirrors: fetching $name failed; the mirror stays as it was: $(first_line "$err")"
      fi
    else
      tmp="$REPOS/.$name.git.new"
      rm -rf "$tmp"
      if git clone -q --bare "$url" "$tmp" 2>"$err" </dev/null &&
         git -C "$tmp" config remote.origin.fetch '+refs/heads/*:refs/heads/*' &&
         git -C "$tmp" config --add remote.origin.fetch '+refs/tags/*:refs/tags/*' &&
         mirror_modes "$tmp" && mv "$tmp" "$m"; then
        say "mirrors: $name created from $url"
      else
        rm -rf "$tmp"
        say "mirrors: cloning $name failed; no mirror yet: $(first_line "$err")"
      fi
    fi
  done 3< "$REPOS_CONF"
)
mirrors || say "mirrors: the step did not finish"
# Everyone's clones of them (divan-person repos), so a product is in their
# projects folder from the day it is mirrored, and stays current. A person's
# clone runs their own git configuration, so each one goes on beside the
# update rather than in its way, one at a time per person, with a few lines of
# the log, and nothing is asked of a helper installed before it knew
# the command (root_drift says when to install).
helper_usage=$(run_timed "$HELPER_TIMEOUT" sudo -n "$HELPER" 2>&1 || true)
if [ "${1:-}" != mirrors ] && [[ "$helper_usage" == *"repos NAME"* ]]; then
  for name in $(run_timed "$HELPER_TIMEOUT" sudo -n "$HELPER" list 2>/dev/null | awk '{print $1}' || true); do
    [[ "$name" =~ ^[a-z][a-z0-9]{1,14}$ ]] || continue
    lock="$STATE/repos-$name.lock"
    find "$lock" -maxdepth 0 -mmin +60 -exec rmdir {} \; 2>/dev/null || true
    mkdir "$lock" 2>/dev/null || continue           # their last one is still going
    # A session of its own: launchd ends what is left in the job's group.
    /usr/bin/perl -e 'use POSIX; POSIX::setsid(); exec @ARGV or die' /bin/sh -c '
      { /usr/bin/perl -e "$6" "$5" sudo -n "$1" repos "$2" 2>&1 || echo "repos of $2 not refreshed"; } |
        head -c 2000 | sed "s/^/$(date "+%Y-%m-%d %H:%M:%S") /" >>"$3"
      rmdir "$4"' sh "$HELPER" "$name" "$LOG" "$lock" "$HELPER_TIMEOUT" "$TIMED_PERL" </dev/null >/dev/null 2>&1 &
  done
fi
[ "${1:-}" = mirrors ] && exit 0

cd "$DST"
old=$(git rev-parse HEAD)
new=$(git -C "$SRC" rev-parse HEAD)
AHEAD_FILE="$STATE/update-people.ahead"
DEPS_OWED="$STATE/update-people.deps-owed"
divan_moved=0
ahead=0
if [ "$old" != "$new" ]; then
  if [ -n "$(git status --porcelain)" ]; then say "$DST has local changes; not updating"; root_drift; exit 1; fi
  git fetch -q "$SRC" HEAD 2>>"$LOG" || git fetch -q "$SRC" main 2>>"$LOG" || true
  if git merge-base --is-ancestor "$new" "$old" 2>/dev/null; then
    ahead=1
    pair="$old $new"
    was_ahead=""
    [ -f "$AHEAD_FILE" ] && was_ahead=$(cat "$AHEAD_FILE")
    if [ "$was_ahead" != "$pair" ]; then
      printf '%s' "$pair" > "$AHEAD_FILE"
      say "shared code (${old:0:8}) is ahead of checkout (${new:0:8}); waiting for checkout to catch up"
    fi
  else
    if ! git merge-base --is-ancestor "$old" "$new" 2>/dev/null; then
      say "cannot fast-forward $old -> $new"
      root_drift
      exit 1
    fi
    if git diff --name-only "$old" "$new" | grep -q -x 'daemon/pyproject.toml'; then
      : > "$DEPS_OWED"
    fi
    if ! git merge -q --ff-only "$new" 2>>"$LOG"; then
      say "cannot fast-forward $old -> $new"
      root_drift
      exit 1
    fi
    after=$(git rev-parse HEAD)
    if [ "$after" != "$old" ]; then
      rm -f "$AHEAD_FILE"
      say "updated ${old:0:8} -> ${after:0:8}"
      divan_moved=1
    fi
  fi
else
  rm -f "$AHEAD_FILE"
fi

# The panel is build output, not in git: always the one the admin's daemon built,
# unless the admin's checkout moved back behind the shared copy.
if [ "$ahead" = 0 ] && [ -d "$SRC/daemon/divan/webui" ]; then
  mkdir -p "$DST/daemon/divan/webui"
  rsync -a --delete "$SRC/daemon/divan/webui/" "$DST/daemon/divan/webui/"
fi

if [ -f "$DEPS_OWED" ]; then
  if daemon/.venv/bin/pip install -q -e daemon >>"$LOG" 2>&1; then
    rm -f "$DEPS_OWED"
    say "dependencies installed"
    divan_moved=1
  else
    say "pip install failed; holding restarts until dependencies install"
  fi
fi

# The agent SDK carries the Claude CLI every chat runs, and with it the model
# each alias resolves to. The admin's daemon moves it to the newest release once
# a day (updater.py, REFRESHED), outside any commit; people follow the version
# the admin runs, never one ahead. A version that would not install is tried
# again after six hours, or as soon as the admin's moves on.
sdk_version() { "$1/daemon/.venv/bin/python" -c 'import importlib.metadata as m; print(m.version("claude-agent-sdk"))' 2>/dev/null || true; }
want=$(sdk_version "$SRC")
have=$(sdk_version "$DST")
HELD_SDK="$STATE/update-people.sdk-failed"
held_v="" held_at=0 now=$(date +%s)
if [ -f "$HELD_SDK" ]; then read -r held_v held_at < "$HELD_SDK" || true; fi
[[ "${held_at:-}" =~ ^[0-9]+$ ]] || held_at=0
if [[ "$want" =~ ^[0-9A-Za-z.+!-]+$ ]] && [ "$want" != "$have" ] \
   && { [ "$held_v" != "$want" ] || [ $((now - held_at)) -ge 21600 ]; }; then
  if daemon/.venv/bin/pip install -q "claude-agent-sdk==$want" >>"$LOG" 2>&1; then
    rm -f "$HELD_SDK" || true
    say "claude-agent-sdk ${have:-none} -> $want"
    divan_moved=1
  else
    echo "$want $now" > "$HELD_SDK" 2>/dev/null || true
    say "claude-agent-sdk $want did not install; people keep ${have:-none}; next try in six hours"
  fi
fi

# Hermes Agent: the shared install follows the admin's own install, pinned to its
# commit, so people run the Hermes the admin runs (never one ahead of it). The
# installer is run with HOME elsewhere: its shell-rc and ~/.local/bin steps are
# for the home it is given, and the admin's own `hermes` must keep pointing at
# the admin's install.
#
# An install is done when the installer wrote its completion marker, not when
# the checkout moved: it checks the commit out before it builds, so a failed
# run leaves HEAD on the new commit. The commit is installed from the branch
# that has it (the installer refuses one that is not on the branch it is
# given). A commit that failed is tried again after six hours, or as soon as
# the admin's own Hermes moves on. Nothing here may end the script before the
# restarts below: a restart may be owed for the shared code.
HSRC=$HERMES_SOURCE
HDST=$HERMES
HELD="$STATE/update-people.hermes-failed"
hermes_moved=0
if [ -d "$HSRC/.git" ] && [ -d "$HDST" ] && [ -w "$HDST" ]; then
  want=$(git -C "$HSRC" rev-parse HEAD 2>/dev/null || true)
  have=$(sed -n 's/.*"pinnedCommit": *"\([0-9a-f]*\)".*/\1/p' "$HDST/hermes-agent/.hermes-bootstrap-complete" 2>/dev/null || true)
  held_sha="" held_at=0 now=$(date +%s)
  if [ -f "$HELD" ]; then read -r held_sha held_at < "$HELD" || true; fi
  [[ "${held_at:-}" =~ ^[0-9]+$ ]] || held_at=0
  if [ -n "$want" ] && [ "$want" != "$have" ] \
     && { [ "$held_sha" != "$want" ] || [ $((now - held_at)) -ge 21600 ]; }; then
    # Which branch has it, as GitHub has them now: fetched into the shared
    # checkout (never the admin's), which the installer fetches into anyway.
    branch=main
    if [ -d "$HDST/hermes-agent/.git" ]; then
      git -C "$HDST/hermes-agent" fetch -q origin '+refs/heads/main:refs/remotes/origin/main' \
        '+refs/heads/release/*:refs/remotes/origin/release/*' >>"$LOG" 2>&1 || true
      if ! git -C "$HDST/hermes-agent" merge-base --is-ancestor "$want" origin/main 2>/dev/null; then
        b=$(git -C "$HDST/hermes-agent" branch -r --contains "$want" 2>/dev/null | sed -n 's#^ *origin/\(release/[^ ]*\)$#\1#p' | head -1 || true)
        if [ -n "$b" ]; then branch=$b; fi
      fi
    fi
    was=${have:0:8}
    say "hermes: ${was:-nothing} -> ${want:0:8} ($branch)"
    fake=$(mktemp -d 2>/dev/null || true)
    if [ -n "$fake" ] && HOME="$fake" UV_CACHE_DIR="$ADMIN_HOME/.cache/uv" HERMES_HOME="$HDST" \
         bash "$HSRC/scripts/install.sh" --dir "$HDST/hermes-agent" --hermes-home "$HDST" --branch "$branch" \
           --commit "$want" --non-interactive --skip-browser --skip-computer-use >>"$LOG" 2>&1; then
      py=$("$DST/daemon/.venv/bin/python" -c 'import pathlib, sys; from divan import hermes; print(hermes.shared_python(pathlib.Path(sys.argv[1])) or "")' "$HDST" 2>/dev/null || true)
      if [ -n "$py" ]; then
        "$py" -m compileall -q "$HDST/hermes-agent" "$(dirname "$(dirname "$(dirname "$py")")")" >>"$LOG" 2>&1 || true
      fi
      rm -f "$HELD" || true
      hermes_moved=1
      say "hermes: installed ${want:0:8}"
    else
      echo "$want $now" > "$HELD" 2>/dev/null || true
      say "hermes: install of ${want:0:8} failed; people keep ${was:-the skill pack}; next try in six hours, or when the admin's Hermes moves"
    fi
    if [ -n "$fake" ]; then rm -rf "$fake" || true; fi
  fi
fi

# People may read the install, never write it. Hermes closes its home (700)
# and writes its records (facts.json, install-stamp.json) for the owner only,
# and any Hermes process on that home may close it again after an install
# (until the next run, people's chats stay on the skill pack), so this
# reopens it on every run; only entries that are wrong are touched. The
# home's own folders (memories, sessions, logs, .env) are left as Hermes
# keeps them: closed.
if [ -d "$HDST/hermes-agent" ] && [ -w "$HDST" ]; then
  chmod 755 "$HDST" 2>/dev/null || true
  find "$HDST/hermes-agent" "$HDST/tools" "$HDST/installs" ! -type l \
    \( -perm -o+w -o -perm -g+w -o ! -perm -o+r -o \( -type d ! -perm -o+x \) \) \
    -exec chmod go-w,go+rX {} + 2>/dev/null || true
fi

root_drift

OWED_RESTART="$STATE/owed-restart"
OWED_HERMES="$STATE/owed-hermes"
mkdir -p "$OWED_RESTART" "$OWED_HERMES"

has_owed() {
  local f
  for f in "$OWED_HERMES"/* "$OWED_RESTART"/* "$STATE/update-people.hermes-owed-all" "$STATE/update-people.restart-owed-all"; do
    [ -f "$f" ] && return 0
  done
  return 1
}

[ "$divan_moved" = 1 ] || [ "$hermes_moved" = 1 ] || has_owed || exit 0

people_names=""
list_ok=0
if raw_list=$(run_timed "$HELPER_TIMEOUT" sudo -n "$HELPER" list 2>>"$LOG"); then
  list_ok=1
  people_names=$(printf '%s\n' "$raw_list" | awk '{print $1}')
else
  say "could not list people"
fi

if [ "$divan_moved" = 1 ] || [ "$hermes_moved" = 1 ]; then
  if [ "$list_ok" = 1 ]; then
    for name in $people_names; do
      [[ "$name" =~ ^[a-z][a-z0-9]{1,14}$ ]] || continue
      [ "$hermes_moved" = 1 ] && : > "$OWED_HERMES/$name"
      : > "$OWED_RESTART/$name"
    done
  else
    [ "$hermes_moved" = 1 ] && : > "$STATE/update-people.hermes-owed-all"
    : > "$STATE/update-people.restart-owed-all"
  fi
fi

if [ "$list_ok" = 1 ]; then
  if [ -f "$STATE/update-people.hermes-owed-all" ] || [ -f "$STATE/update-people.restart-owed-all" ]; then
    for name in $people_names; do
      [[ "$name" =~ ^[a-z][a-z0-9]{1,14}$ ]] || continue
      [ -f "$STATE/update-people.hermes-owed-all" ] && : > "$OWED_HERMES/$name"
      [ -f "$STATE/update-people.restart-owed-all" ] && : > "$OWED_RESTART/$name"
    done
    rm -f "$STATE/update-people.hermes-owed-all" "$STATE/update-people.restart-owed-all"
  fi
  active=" $(printf '%s\n' $people_names | tr '\n' ' ') "
  for dir in "$OWED_HERMES" "$OWED_RESTART"; do
    for f in "$dir"/*; do
      [ -f "$f" ] || continue
      name=$(basename "$f")
      case "$active" in *" $name "*) ;; *) rm -f "$f" ;; esac
    done
  done
fi

for f in "$OWED_HERMES"/*; do
  [ -f "$f" ] || continue
  name=$(basename "$f")
  [[ "$name" =~ ^[a-z][a-z0-9]{1,14}$ ]] || { rm -f "$f"; continue; }
  if run_timed "$HELPER_TIMEOUT" sudo -n "$HELPER" hermes "$name" >>"$LOG" 2>&1; then
    rm -f "$f"
  else
    say "hermes home of $name not refreshed"
  fi
done

if [ -f "$DEPS_OWED" ]; then
  exit 0
fi

for f in "$OWED_RESTART"/*; do
  [ -f "$f" ] || continue
  name=$(basename "$f")
  [[ "$name" =~ ^[a-z][a-z0-9]{1,14}$ ]] || { rm -f "$f"; continue; }
  if run_timed "$HELPER_TIMEOUT" sudo -n "$HELPER" restart "$name" >>"$LOG" 2>&1; then
    rm -f "$f"
  else
    say "could not restart $name"
  fi
done
