"""One iOS simulator booted on this Mac at a time: `ustabasi sim -- <cmd>`.

On 17 Oct 2026 two Wordgame tickets (#318, #319) each had a simulator of their own booted at
the same moment, while disk and load were already tight. The owner's rule since then: never two.
A ticket that needs a simulator runs whatever boots and uses it under this lock, the way
builds run under the build lock (buildlock.py), and a second ticket waits for the first.

The lock is an flock on `sim.lock` in the state directory, so the kernel releases it however
the holder ends. When the command exits, the holder shuts down — never deletes, that is the
worktree cleanup's job (#268) — every booted simulator carrying its worktree's owner tag and
every one that was booted during its session, and only then lets the next ticket in. Each
supervisor tick enforces the rule from the outside too (supervisor._one_simulator).
"""
from __future__ import annotations

import fcntl
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from . import config

STOP_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)
#: what a release writes into the run directory ($USTABASI_RUN_DIR), one JSON line each
RECORD_FILE = "sim.jsonl"
SIMULATOR_APP = 'application id "com.apple.iphonesimulator"'
#: what `run(..., wait=False)` returns when another ticket holds the simulator
BUSY_EXIT = 75


def lock_path() -> Path:
    return config.paths()["sim_lock"]


def holder() -> dict | None:
    """Who holds the simulator right now, as written down by the holder; None when free."""
    p = lock_path()
    if not p.exists():
        return None
    with open(p, "a+") as f:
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


def _xcrun(cfg: dict) -> str | None:
    return shutil.which(str(cfg.get("xcrun_bin") or "xcrun"))


def booted(cfg: dict) -> list[dict] | None:
    """The booted simulators, flat; None when simctl could not be asked."""
    exe = _xcrun(cfg)
    if not exe:
        return None
    try:
        r = subprocess.run([exe, "simctl", "list", "devices", "booted", "--json"],
                           capture_output=True, text=True, timeout=120)
        if r.returncode != 0:
            return None
        devices = json.loads(r.stdout).get("devices") or {}
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return [d for ds in devices.values() for d in ds
            if isinstance(d, dict) and d.get("udid") and d.get("state") == "Booted"]


def _worktree_root(cwd: str) -> str:
    try:
        r = subprocess.run(["git", "-C", cwd, "rev-parse", "--show-toplevel"],
                           capture_output=True, text=True, timeout=30)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return cwd


def holder_tags(cwd: str) -> list[str]:
    """The owner tags a simulator of the holder carries: the worktree root's, as written and
    resolved, and the directory it was started in, in case that is not a git checkout."""
    from .supervisor import owner_tags
    root = _worktree_root(cwd)
    return sorted(owner_tags(root) | owner_tags(cwd))


def _shut_down_mine(cfg: dict, tags: list[str], before: set[str], err) -> None:
    from .supervisor import SIM_TAG_RE
    exe = _xcrun(cfg)
    for d in booted(cfg) or []:
        m = SIM_TAG_RE.search(d.get("name") or "")
        if (m and m.group(1) in tags) or d["udid"] not in before:
            try:
                subprocess.run([exe, "simctl", "shutdown", d["udid"]], capture_output=True, timeout=120)
                err.write(f"sim: shut down {d.get('name')!r} ({d['udid']})\n")
            except (OSError, subprocess.SubprocessError) as e:
                err.write(f"sim: could not shut down {d.get('name')!r}: {e!r}\n")
    err.flush()


# `simctl shutdown` stops the device but leaves Simulator.app open, with its windows and its
# memory (#375, 19 Oct 2026). So a release that leaves nothing booted also quits the app —
# only when it was not running when the lock was taken: an app that was open then is the owner's.

def _osascript(cfg: dict, script: str) -> str | None:
    exe = shutil.which(str(cfg.get("osascript_bin") or "osascript"))
    if not exe:
        return None
    try:
        r = subprocess.run([exe, "-e", script], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def app_running(cfg: dict) -> bool | None:
    """Is Simulator.app running? None when it cannot be asked. Asking does not launch it."""
    out = _osascript(cfg, f"{SIMULATOR_APP} is running")
    return None if out is None else out == "true"


def _quit_app_if_ours(cfg: dict, was_running: bool | None, err) -> bool:
    """Quit Simulator.app when it was not running when the lock was taken and no simulator is
    booted any more. True when it was asked to quit."""
    if was_running is not False:
        return False                 # the owner's, or unknown: left alone
    left = booted(cfg)
    if left is None or left:
        return False                 # something still booted (or simctl unreadable): the app stays
    if not app_running(cfg):
        return False
    if _osascript(cfg, f"tell {SIMULATOR_APP} to quit") is None:
        err.write("sim: could not quit Simulator.app\n")
        return False
    err.write("sim: quit Simulator.app (it was not open when the lock was taken)\n")
    _record({"quit_app": True, "ts": time.time()})
    return True


def _record(rec: dict) -> None:
    """Note what the release did in the run directory, for the ticket's `cleanup` event."""
    d = os.environ.get("USTABASI_RUN_DIR")
    if not d or not os.path.isdir(d):
        return
    try:
        with open(os.path.join(d, RECORD_FILE), "a") as fh:
            fh.write(json.dumps(rec) + "\n")
    except OSError:
        pass


def run(argv: list[str], err=None, wait: bool = True) -> int:
    """Wait for the simulator lock, run `argv` holding it, shut down the simulators this
    session booted, and return the command's exit code. With wait=False a lock someone else
    holds is not waited for: nothing runs and BUSY_EXIT comes back."""
    err = err or sys.stderr
    if not argv:
        err.write("sim: no command given (usage: ustabasi sim -- <cmd> ...)\n")
        return 2
    config.ensure_dirs()
    cfg = config.load()
    f = open(lock_path(), "a+")      # never truncated before it is ours: the holder's line is in it
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        f.seek(0)
        who = f.read().strip() or "unknown"
        if not wait:
            err.write(f"sim: another ticket holds the simulator ({who}); not waiting\n")
            f.close()
            return BUSY_EXIT
        err.write(f"sim: another ticket holds the simulator ({who}); waiting\n")
        err.flush()
        start = time.time()
        fcntl.flock(f, fcntl.LOCK_EX)
        err.write(f"sim: got the simulator after {int(time.time() - start)}s\n")
        err.flush()
    cwd = os.getcwd()
    tags = holder_tags(cwd)
    before = {d["udid"] for d in booted(cfg) or []}
    app_was_running = app_running(cfg)
    f.seek(0)
    f.truncate()
    f.write(json.dumps({"pid": os.getpid(), "since": time.time(), "cwd": cwd, "tags": tags,
                        "before": sorted(before), "cmd": " ".join(argv)[:300]}))
    f.flush()
    proc = None

    def relay(signum, _frame):
        if proc is not None and proc.poll() is None:
            proc.send_signal(signum)

    for s in STOP_SIGNALS:
        signal.signal(s, relay)
    try:
        try:
            proc = subprocess.Popen(argv)
        except OSError as e:
            err.write(f"sim: cannot start {argv[0]}: {e}\n")
            return 127
        while True:
            try:
                return proc.wait()
            except InterruptedError:
                continue
    finally:
        # before the lock goes: the next holder must never see this one's simulator booted
        _shut_down_mine(cfg, tags, before, err)
        _quit_app_if_ours(cfg, app_was_running, err)
        err.flush()
        f.close()
