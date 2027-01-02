"""Process-group leader for one stage run.

The supervisor exits after every pass, so it cannot wait() on children. This wrapper
starts the real command, waits for it, and leaves `exit.code` in the run directory.
Everything the child prints goes to stdout.log / stderr.log next to it.

It also dies loudly rather than quietly: the supervisor kills a stuck run by signalling
this process group, and a child that was forked a microsecond after that signal never
saw it — the leader dies, the child keeps running with no parent left to kill it. So a
terminating signal is caught and passed on to the group before this process exits, when
the child certainly exists.

A Claude run gets its prompt through a FIFO rather than a file, because a FIFO stays
open: `ustabasi say` can drop another user message into a session that is still working
(and the supervisor uses the same door to ask for a wrap-up when the runtime ceiling is
reached). The cost is that `--input-format stream-json` never ends by itself, so this
wrapper watches stdout for the run's `result` message and closes the write end then —
that EOF is what lets the child exit normally.

Writing `exit.code` is not the end of it: this process is also the first thing in the
system that knows the stage is over, so it knocks on the supervisor's door instead of
leaving the queue to discover it on the next timer. See `_nudge`.
"""
from __future__ import annotations

import fcntl
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

STOP_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)

#: Worked out the same way `config.REPO_DIR` is, rather than imported, to keep this
#: wrapper on the standard library alone: it is the last thing standing between a run
#: and its exit code, and an import that fails here loses the run.
REPO_DIR = Path(__file__).resolve().parent.parent


class _Killed(Exception):
    def __init__(self, signum: int) -> None:
        self.signum = signum


def _install_relay() -> None:
    """Pass a terminating signal on to the whole group, then stop.

    Installed before the child is started: a signal that arrives while we are inside
    Popen is delivered to us afterwards, and by then the child is there to receive it.
    """
    def relay(signum, _frame):
        for s in STOP_SIGNALS:
            signal.signal(s, signal.SIG_IGN)   # our own broadcast must not re-enter
        try:
            os.killpg(os.getpgrp(), signum)
        except OSError:
            pass
        raise _Killed(signum)

    for s in STOP_SIGNALS:
        signal.signal(s, relay)


def _open_private(path: Path, mode: str = "ab", *, truncate: bool = False):
    flags = os.O_WRONLY | os.O_CREAT | (os.O_TRUNC if truncate else os.O_APPEND)
    fd = os.open(path, flags, 0o600)
    try:
        os.fchmod(fd, 0o600)
    except OSError:
        pass
    return os.fdopen(fd, mode)


def _write_private_text(path: Path, text: str) -> None:
    with _open_private(path, "w", truncate=True) as fh:
        fh.write(text)


def _nudge(argv: list[str] | None, run_dir: Path) -> subprocess.Popen | None:
    """Tell the supervisor the stage is over, rather than let it find out.

    Three properties, and the reasons are not interchangeable.

    *Its own session.* The supervisor kills a stuck run by signalling this wrapper's
    process group; a pass caught inside that group would be killed halfway through
    moving the queue on, which is worse than the delay it was meant to save.

    *No waiting.* This is the last thing before the run reports, and a pass can take
    seconds — long enough for the group-kill above to arrive while we are still here.

    *Never fatal.* The nudge is an optimisation on top of a timer that already works.
    A missing interpreter, a full disk, a queue mid-pass holding the lock — every one
    of those must leave the run exactly as it would have been without this call, which
    is why the exception is swallowed and only written down. The periodic sweep is what
    makes swallowing it safe: the worst case is the old five-minute behaviour, once.

    Returns the child so a test can wait on it. Nothing in the running system does: this
    process is about to exit and the pass outlives it.
    """
    if not argv:
        return None
    try:
        return subprocess.Popen(
            argv, cwd=str(REPO_DIR),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
            env=run_env({"env": {"PYTHONPATH": str(REPO_DIR)}}),
        )
    except Exception as e:  # noqa: BLE001
        # Not on stderr.log: that file is read back as the run's own output, and a
        # failure to ring a bell is not something the run did.
        try:
            _write_private_text(run_dir / "nudge.error", repr(e))
        except OSError:
            pass


def user_message(text: str) -> str:
    """One line of stream-json input: what `claude --input-format stream-json` reads."""
    return json.dumps({"type": "user", "message": {"role": "user", "content": text}},
                      ensure_ascii=False) + "\n"


def open_fifo(path: Path) -> tuple[int, int]:
    """(read end for the child, write end we keep) for a fresh FIFO.

    Opened read-first and non-blocking so neither open() waits for the other side; the
    flag is cleared again afterwards, because a non-blocking stdin is not what the child
    expects. The two ends are separate fds on purpose: EOF reaches the child only when
    every write end is closed, so the child must not inherit a writable one.
    """
    if path.exists():
        path.unlink()
    os.mkfifo(path, 0o600)
    rfd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    flags = fcntl.fcntl(rfd, fcntl.F_GETFL) & ~os.O_NONBLOCK
    fcntl.fcntl(rfd, fcntl.F_SETFL, flags)
    wfd = os.open(path, os.O_WRONLY)
    return rfd, wfd


EXIT_GRACE_SECONDS = 20


def is_own_result(line: bytes) -> bool:
    """Whether this stdout line is this run's own `result`, rather than a replayed one.

    `claude --resume` reprints the finished result of the session it is reopening, before
    the run has done anything. That line is a result in every respect but one: it describes
    no turns, so `num_turns` and `duration_api_ms` are both 0. Taking it at face value
    closes the input on a session that is only just starting, which this wrapper then kills
    twenty seconds later — an exit 0 with no report on disk, once per resume, which the
    supervisor can only read as a crash.

    A result that cannot be parsed still counts: the old behaviour is the safe one when the
    evidence is unreadable, because a run whose input is never closed hangs until the
    runtime ceiling.
    """
    if b'"result"' not in line:
        return False
    try:
        obj = json.loads(line)
    except ValueError:
        return b'"type":"result"' in line or b'"type": "result"' in line
    if isinstance(obj, dict) and obj.get("event") == "result":
        return True          # agy's closing event: it reprints nothing on a resume
    if not isinstance(obj, dict) or obj.get("type") != "result":
        return False
    if "num_turns" not in obj and "duration_api_ms" not in obj:
        return True
    return bool(obj.get("num_turns") or obj.get("duration_api_ms"))


def _has_followup_turn(stdout_path: Path, offset: int) -> bool:
    """Whether stdout grew past `offset` with a non-empty stream line that is not a result."""
    try:
        with open(stdout_path, "rb") as fh:
            fh.seek(offset)
            extra = fh.read()
    except OSError:
        return False
    return any(ln.strip() and not is_own_result(ln) for ln in extra.splitlines())


def _end_on_result(stdout_path: Path, wfd: int | None, proc: subprocess.Popen, state: dict,
                   fifo_path: Path | None = None) -> None:
    """End the run once it has reported: close the input, then make sure it really stops.

    A stream input has no end of its own, so the session would otherwise sit waiting for
    another message for ever. Unlinking the FIFO and closing the write end shuts the door on
    late `say` calls so they fall back to notes; if an earlier `say` was already buffered and
    starts a follow-up turn, the watch waits for that turn's result instead of cutting it off.
    """
    seen = 0
    tail = b""
    while proc.poll() is None:
        try:
            with open(stdout_path, "rb") as fh:
                fh.seek(seen)
                chunk = fh.read()
                seen += len(chunk)
        except OSError:
            chunk = b""
        # whole lines only: the discriminator is inside the JSON, so half a line decides
        # nothing and the remainder is carried into the next pass
        tail += chunk
        lines = tail.split(b"\n")
        tail = lines.pop()
        last_res = max((i for i, ln in enumerate(lines) if is_own_result(ln)), default=-1)
        if last_res >= 0:
            if fifo_path is not None:
                try:
                    fifo_path.unlink()
                except OSError:
                    pass
                fifo_path = None
            if any(ln.strip() for ln in lines[last_res + 1:]):
                try:
                    if wfd is not None:
                        os.close(wfd)
                        wfd = None
                except OSError:
                    wfd = None
                continue
            time.sleep(1.0)          # let the result line (or a buffered follow-up turn) flush
            try:
                if wfd is not None:
                    os.close(wfd)
                    wfd = None
            except OSError:
                wfd = None
            if _has_followup_turn(stdout_path, seen):
                continue
            state["reported"] = True
            restarted = False
            for _ in range(EXIT_GRACE_SECONDS):
                if proc.poll() is not None:
                    return
                if _has_followup_turn(stdout_path, seen):
                    state["reported"] = False
                    restarted = True
                    break
                time.sleep(1.0)
            if restarted:
                continue
            for stop in (proc.terminate, proc.kill):
                try:
                    stop()
                except OSError:
                    pass
                for _ in range(5):
                    if proc.poll() is not None:
                        return
                    time.sleep(1.0)
            return
        time.sleep(2.0)


def _stop_on(run_dir: Path, needles: list[str], proc: subprocess.Popen) -> None:
    """End a run that prints one of `needles` outside its JSON events: a CLI that waits for a
    sign-in nobody is there to give (agy) would otherwise wait until the runtime ceiling."""
    want = [n.encode() for n in needles]
    seen = {"stdout.log": 0, "stderr.log": 0}
    while proc.poll() is None:
        for name in seen:
            try:
                with open(run_dir / name, "rb") as fh:
                    fh.seek(seen[name])
                    chunk = fh.read()
            except OSError:
                continue
            seen[name] += len(chunk)
            for line in chunk.splitlines():
                if line.lstrip().startswith(b"{"):
                    continue          # an event: the model's own words, not the CLI's
                hit = next((n for n in want if n in line), None)
                if hit:
                    with _open_private(run_dir / "stderr.log", "ab") as err:
                        err.write(b"wrap: stopped, the run waits for a sign-in: " + line[:300] + b"\n")
                    for stop in (proc.terminate, proc.kill):
                        try:
                            stop()
                        except OSError:
                            pass
                        for _ in range(5):
                            if proc.poll() is not None:
                                return
                            time.sleep(1.0)
                    return
        time.sleep(2.0)


#: how often the wrapper looks for browsers among its descendants (#375)
BROWSER_WATCH_SECONDS = 5.0


def _watch_browsers(run_dir: Path, proc: subprocess.Popen, every: float) -> None:
    """While the run is under way, write down every browser among this wrapper's descendants
    (pid, start, command) in the run directory. Once the session ends, a browser it started is
    re-parented to launchd and is nobody's descendant any more; this record is how the run's end
    still knows it was this run's (supervisor.stop_run_browsers). Never fatal: the import is
    here, not at the top, a failed import ends the watching and a failed read skips one look."""
    try:
        sys.path.insert(0, str(REPO_DIR))
        from ustabasi import reap
    except Exception:  # noqa: BLE001
        return
    seen: dict[int, float] = {}       # pid -> start; `started` drifts by a second between reads
    path = run_dir / reap.BROWSERS_FILE
    # the first look one interval in, not at once: a run over in seconds (every stage of the
    # test suite's fake runs) never pays for reading the process table, and a browser that
    # lives less than that holds no memory worth chasing
    while True:
        time.sleep(every)
        if proc.poll() is not None:
            return
        try:
            procs = reap.snapshot(cwds=False)
            mine = reap.descendants(procs, [os.getpid()])
            new = [p for p in procs if p.pid in mine and reap.browser_name(p)
                   and abs(seen.get(p.pid, -1e9) - p.started) > 5]
            if new:
                with _open_private(path, "a") as fh:
                    for p in new:
                        seen[p.pid] = p.started
                        fh.write(json.dumps({"pid": p.pid, "started": p.started,
                                             "command": p.command[:300]}) + "\n")
        except Exception:  # noqa: BLE001
            pass                      # one bad read (ps timed out on a loaded Mac) is not the end


# A run's environment is built from a list of names, not from whatever started the pass.
# A tick, restart or note run from inside a Divan chat (or a worker's own Bash) used to hand
# the chat's session to the run: CLAUDE_CODE_DISABLE_AUTO_MEMORY, CLAUDE_CODE_MESSAGING_TOKEN,
# CLAUDE_EFFORT, DIVAN_CHAT_ID, its TMPDIR. A check that saw the first failed Divan's own
# tests (#12, three rounds on 6 Dec 2026). Only these come through, the same whether launchd
# or a chat ran the tick; everything else a run needs is in cmd.json's `env`.
#
#   KEEP       the login itself: who, where, which shell, which tools
#   KEEP_PREFIX the locale (LC_*) and the queue's own settings (USTABASI_*)
#   DIVAN_HOME the delivery stage restarts the daemon this names; a test points it at its own
#   SSH_AUTH_SOCK, __CF_USER_TEXT_ENCODING  what macOS gives every process of the login,
#              launchd's included: git over ssh and CoreFoundation's text encoding
KEEP = frozenset({"HOME", "PATH", "USER", "LOGNAME", "SHELL", "LANG", "DIVAN_HOME",
                  "SSH_AUTH_SOCK", "__CF_USER_TEXT_ENCODING"})
KEEP_PREFIX = ("LC_", "USTABASI_")
#: Extra names a caller lets through, comma-separated; a name ending in `*` is a prefix.
#: The test suite sets it to FAKE_* so its fake claude, gh and xcrun still get their knobs.
PASS_ENV = "USTABASI_PASS_ENV"


def _kept(name: str, extra: tuple[str, ...]) -> bool:
    if name in KEEP or name.startswith(KEEP_PREFIX):
        return True
    return any(name.startswith(e[:-1]) if e.endswith("*") else name == e for e in extra)


def run_env(spec: dict) -> dict:
    """The run's environment: the allowed part of this process's, plus cmd.json's `env`.

    A null in cmd.json unsets a name, e.g. CLAUDE_CONFIG_DIR on the default account.
    """
    extra = tuple(e.strip() for e in os.environ.get(PASS_ENV, "").split(",") if e.strip())
    env = {k: v for k, v in os.environ.items() if _kept(k, extra)}
    for k, v in spec.get("env", {}).items():
        if v is None:
            env.pop(k, None)
        else:
            env[k] = v
    return env


def main() -> int:
    run_dir = Path(sys.argv[1])
    spec = json.loads((run_dir / "cmd.json").read_text())
    env = run_env(spec)
    if env.get("USTABASI_KEYCHAIN_KEY"):
        # an API key or a `claude setup-token` token: read here, at exec time, and never written
        # to the run dir. The CLI refuses a token as an API key; it wants CLAUDE_CODE_OAUTH_TOKEN.
        key = subprocess.run(["security", "find-generic-password", "-s", env["USTABASI_KEYCHAIN_KEY"], "-w"],
                             capture_output=True, text=True).stdout.strip()
        if key:
            env["CLAUDE_CODE_OAUTH_TOKEN" if key.startswith("sk-ant-oat") else "ANTHROPIC_API_KEY"] = key
    _install_relay()
    with _open_private(run_dir / "stdout.log", "ab") as out, _open_private(run_dir / "stderr.log", "ab") as err:
        stdin = subprocess.DEVNULL
        rfd = wfd = None
        fifo_path = Path(spec["stdin_fifo"]) if spec.get("stdin_fifo") else None
        if fifo_path is not None:
            rfd, wfd = open_fifo(fifo_path)
            stdin = rfd
        elif spec.get("stdin_file"):
            stdin = open(spec["stdin_file"], "rb")
        proc = None
        state = {"reported": False}
        try:
            proc = subprocess.Popen(spec["argv"], cwd=spec["cwd"], env=env, stdin=stdin, stdout=out, stderr=err)
            try:
                _write_private_text(run_dir / "agent.pid", str(proc.pid))
            except OSError:
                pass
            if wfd is not None:
                if rfd is not None:
                    os.close(rfd)    # the child has its own copy; ours would delay EOF
                for text in spec.get("stdin_messages") or []:
                    os.write(wfd, user_message(text).encode())
            if wfd is not None or spec.get("stdin_file"):
                # a run fed from a file (agy) ends by itself, unless something it
                # started keeps it alive after it has reported: the same watch ends it then
                threading.Thread(target=_end_on_result, args=(run_dir / "stdout.log", wfd, proc, state, fifo_path),
                                 daemon=True).start()
            if spec.get("stop_on"):
                threading.Thread(target=_stop_on, args=(run_dir, list(spec["stop_on"]), proc), daemon=True).start()
            if spec.get("watch_browsers"):
                threading.Thread(target=_watch_browsers,
                                 args=(run_dir, proc, float(spec.get("browser_watch_seconds") or BROWSER_WATCH_SECONDS)),
                                 daemon=True).start()
            code = proc.wait()
            if state["reported"] and code != 0:
                # stopped by us, after it had reported: not a failure
                code = 0
        except _Killed as k:
            # Killed from outside, so the supervisor already knows and has counted it:
            # no exit.code, exactly as before — it only means "this run reported back".
            if fifo_path is not None:
                try:
                    fifo_path.unlink()
                except OSError:
                    pass
            if proc is not None:
                try:
                    proc.kill()
                except OSError:
                    pass
            err.write(f"wrap: killed by signal {k.signum}\n".encode())
            err.flush()
            os._exit(128 + k.signum)
        except Exception as e:  # noqa: BLE001
            err.write(f"wrap: failed to start: {e}\n".encode())
            code = 127
        finally:
            if fifo_path is not None:
                try:
                    fifo_path.unlink()
                except OSError:
                    pass
    # Order matters: the exit code is what a pass reads, so it has to be on disk before
    # anything is told to come and read it.
    _write_private_text(run_dir / "exit.code", str(code))
    _nudge(spec.get("nudge"), run_dir)
    return code


if __name__ == "__main__":
    sys.exit(main())
