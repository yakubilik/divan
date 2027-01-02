"""One heavy build at a time on this Mac: `ustabasi build-lock -- <cmd>`.

On 9 Oct 2026 #176 and #185 each ran a full Release `xcodebuild` of the Divan app from
their own worktree at the same moment. The load reached 73 on 8 cores and the phone's
connection to the daemon dropped every few minutes. Builds are the one kind of work two
tickets must not do at once, so every xcodebuild, gradle and eas build — the workers' and
the delivery stage's alike — goes through this lock. Slots are untouched: tickets still
run side by side, only their builds queue up.

The lock is an flock on one file in the state directory. The kernel releases it when this
process ends however it ends, so a killed build never leaves it held. The command itself
does not inherit the lock's descriptor: a gradle or Xcode build service that outlives its
build would otherwise keep the lock for ever.
"""
from __future__ import annotations

import fcntl
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from . import config

STOP_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)


def lock_path() -> Path:
    return config.paths()["build_lock"]


def holder_of(path: Path) -> dict | None:
    """Who holds `path` right now, as written down by the holder; None when it is free."""
    if not path.exists():
        return None
    with open(path, "a+") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            f.seek(0)
            try:
                return json.loads(f.read() or "{}")
            except ValueError:
                return {}
        fcntl.flock(f, fcntl.LOCK_UN)
    return None


def holder() -> dict | None:
    """Who holds the lock right now, as written down by the holder; None when it is free."""
    return holder_of(lock_path())


#: what `run(..., wait=False)` returns when another build holds the lock
BUSY_EXIT = 75

#: how often a build holding the lock looks again for a running check
CHECK_POLL_SECONDS = 15


def acquire_lock(path: Path, *, label: str, busy_line: str, got_noun: str, err, wait: bool = True):
    """Open and lock `path`, printing wait diagnostics on `err`; returns None on `--no-wait` busy."""
    config.ensure_dirs()
    f = open(path, "a+")             # never truncated before it is ours: the holder's line is in it
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        f.seek(0)
        who = f.read().strip() or "unknown"
        msg = busy_line.format(who=who)
        if not wait:
            err.write(f"{label}: {msg}; not waiting\n")
            f.close()
            return None
        err.write(f"{label}: {msg}; waiting\n")
        err.flush()
        start = time.time()
        fcntl.flock(f, fcntl.LOCK_EX)
        err.write(f"{label}: got the {got_noun} after {int(time.time() - start)}s\n")
        err.flush()
    return f


def write_holder(f, record: dict) -> None:
    f.seek(0)
    f.truncate()
    f.write(json.dumps(record))
    f.flush()


def run_locked_child(argv: list[str], *, label: str, err) -> int:
    proc = None

    def relay(signum, _frame):
        if proc is not None and proc.poll() is None:
            proc.send_signal(signum)

    for s in STOP_SIGNALS:
        signal.signal(s, relay)
    try:
        proc = subprocess.Popen(argv)
    except OSError as e:
        err.write(f"{label}: cannot start {argv[0]}: {e}\n")
        return 127
    while True:
        try:
            return proc.wait()
        except InterruptedError:
            continue


def running_checks() -> list[int]:
    """The tickets whose mechanical check (a whole test suite) is running right now."""
    from . import db, supervisor
    try:
        with db.tx() as conn:
            return [t["id"] for t in supervisor.check_lock_holders(conn)]
    except Exception:       # no queue database, a locked one: never stop a build over it
        return []


def wait_for_checks(err, max_minutes: float | None = None) -> None:
    """Hold the build, lock already taken, while a check runs; at most `build_waits_for_check_minutes`.

    A build and a suite side by side push each other past their ceilings (25 Oct 2026: load
    36 on 8 cores, checks killed with no red test). Holding the lock while waiting keeps new
    checks from starting meanwhile (supervisor.build_lock_wait), so the build goes next. A
    build run by a check's own verify_cmd does not wait for its own check."""
    if max_minutes is None:
        max_minutes = float(config.load().get("build_waits_for_check_minutes", 60) or 0)
    if max_minutes <= 0:
        return
    own = os.environ.get("USTABASI_CHECK_TICKET")
    start = time.time()
    told = None
    while time.time() - start < max_minutes * 60:
        ids = [i for i in running_checks() if str(i) != own]
        if not ids:
            if told is not None:
                err.write(f"build-lock: the check finished after {int(time.time() - start)}s; building\n")
                err.flush()
            return
        if ids != told:
            err.write(f"build-lock: waiting for the test suite of {', '.join(f'#{i}' for i in ids)} to finish "
                      f"(at most {max_minutes:g} min)\n")
            err.flush()
            told = ids
        time.sleep(CHECK_POLL_SECONDS)
    err.write(f"build-lock: a check still runs after {max_minutes:g} min; building anyway\n")
    err.flush()


def run(argv: list[str], err=None, wait: bool = True) -> int:
    """Wait for the lock, run `argv` holding it, and return its exit code. With wait=False
    a lock someone else holds is not waited for: nothing runs and BUSY_EXIT comes back."""
    err = err or sys.stderr
    if not argv:
        err.write("build-lock: no command given (usage: ustabasi build-lock -- <cmd> ...)\n")
        return 2
    f = acquire_lock(lock_path(), label="build-lock",
                     busy_line="another build holds the lock ({who})",
                     got_noun="lock", err=err, wait=wait)
    if f is None:
        return BUSY_EXIT
    write_holder(f, {"pid": os.getpid(), "since": time.time(), "cwd": os.getcwd(),
                     "cmd": " ".join(argv)[:300]})
    wait_for_checks(err)
    return run_locked_child(argv, label="build-lock", err=err)
