"""Agent processes that outlive the daemon.

The daemon is a bridge between a phone and the coding CLIs — it should be able
to stop and start without any chat noticing. It could not: every `claude` and
`codex app-server` was its child, wired to it by stdin/stdout pipes, and when
the daemon went the pipes went and the CLI with them. A restart cut every turn
in flight; the next process could only start the question again (7 Nov 2026).

So the CLI is no longer the daemon's child. Two small processes stand between:

* the **relay** is what the daemon starts in the CLI's place (`claude` via the
  SDK's `cli_path`, `codex app-server` directly). It is a dumb pipe: its stdin
  and stdout are the daemon's, its other end is a unix socket. It dies with the
  daemon, and that is fine;
* the **holder** is started by the first relay of a chat, in a session of its
  own (`setsid`), so nothing that stops the daemon reaches it. It runs the real
  CLI, keeps its output, and listens on `<held dir>/<chat id>.sock`.

A daemon that starts again finds the holders still there and connects a new
relay to each. The CLI never noticed: the turn it was in carries on, and what
it said meanwhile is handed over. Three things make that reconnection clean,
all done here, in the holder, where the whole stream passes:

* **the handshake is not repeated.** Both protocols open with `initialize`
  (and Codex with `thread/start|resume` after it). A running CLI must not see
  them twice, so the holder keeps its first answers and gives them again;
* **a question nobody answered is asked again.** A permission request the old
  daemon received and died holding would otherwise wait for ever. The holder
  keeps every request the CLI has open and re-sends it to the next relay;
* **an answer for the old daemon does not reach the new one.** A response to a
  request the previous process sent is dropped: the new one would match it to
  a request of its own with the same id.

What was delivered and not yet acted on is the one thing that can be lost: a
text block the old daemon was halfway through. So the holder rewinds to the
start of the open block (`content_block_start`, Codex's `item/started`), which
the daemon only writes down once it is whole.

Whether a relay going away means "the daemon is restarting, keep the CLI" or
"this chat is done with it, stop it" is the relay's to say. It says detach when
its daemon has written the detach marker (`mark_detaching`, at shutdown) or has
died under it; stop otherwise — the session closing the client on purpose.

A CLI that dies must end its turn, wherever the daemon is. The holder learns
of the exit from the CLI's output ending, and that is not enough: a reader that
is gone (4 Dec 2026, a full disk) or a pipe a child of the CLI still holds open
never ends it. On 6 Dec 2026 a holder kept a dead CLI's chat "running" for 21
hours: every returning daemon took it back mid-turn, the holder answered the
handshake from its cache, and it waited on an exit it would never see, deaf to
SIGTERM. So the holder also watches the process itself (`watch_cli`) and tells
its relay the CLI is gone, which ends the turn as a kill and the session picks
it up again; a holder found keeping a dead CLI it never saw exit is not taken
back but stopped, by signal (`live_keys`); and SIGTERM ends a holder whatever
it was waiting on.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path

from .config import CONFIG_DIR

#: Lines a resumed thread or a big tool result can make.
LIMIT = 64 * 1024 * 1024
#: A holder whose daemon has not come back for this long stops its CLI — unless
#: a turn is in flight, which gets until ORPHAN_HARD_S.
ORPHAN_S = 6 * 3600
ORPHAN_HARD_S = 24 * 3600
#: How long a returning daemon gets to send its `initialize` before the replay
#: starts anyway.
HANDSHAKE_S = 10
#: How long the tail of a CLI that exited waits for a daemon to collect it.
EXITED_KEEP_S = 3600
#: How long a CLI's output may stay silent after its process has exited before
#: the holder records the exit without waiting for the output to end.
EXIT_DRAIN_S = 2.0
#: How long a holder told to stop by SIGTERM has before it leaves regardless.
TERM_S = 15.0
#: Environment the provider sets for the relay; none of it reaches the CLI.
ENV_KEY, ENV_DIALECT, ENV_CLI = "DIVAN_HELD_KEY", "DIVAN_HELD_DIALECT", "DIVAN_HELD_CLI"
#: …and where the holders are: the daemon's own, named outright, so a relay and
#: its holder can never look in another home than the daemon that started them.
ENV_DIR = "DIVAN_HELD_DIR"
#: …and whether the daemon wants a CLI that is still running, not the tail of one
#: that exited: it is starting a turn, not taking back what a restart left.
ENV_FRESH = "DIVAN_HELD_FRESH"
ENV_PERM = "DIVAN_HELD_PERM"
ENV_ORIG_PP = "DIVAN_HELD_ORIG_PYTHONPATH"
_PP_UNSET = "__DIVAN_UNSET__"
_DAEMON_DIR = str(Path(__file__).resolve().parents[1])
_OURS = (ENV_KEY, ENV_DIALECT, ENV_CLI, ENV_DIR, ENV_FRESH, ENV_PERM, ENV_ORIG_PP)
_PERM_RANK = {
    "plan": 0,
    "suggest": 1,
    "ask": 1,
    "accept-edits": 2,
    "auto-edit": 2,
    "full-auto": 3,
    "bypass": 4,
}


def perm_stricter(want: str | None, have: str | None) -> bool:
    """Whether `want` grants fewer automatic actions than `have`."""
    if not want or not have or want == have:
        return False
    w = _PERM_RANK.get(want)
    h = _PERM_RANK.get(have)
    if w is None or h is None:
        return True
    return w < h


def _safe_pythonpath(existing: str | None) -> str:
    kept = [p for p in (existing or "").split(os.pathsep) if p and os.path.isabs(p)]
    return os.pathsep.join(dict.fromkeys([_DAEMON_DIR, *kept]))


def _cli_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in _OURS}
    if ENV_ORIG_PP in os.environ:
        orig = os.environ[ENV_ORIG_PP]
        if orig == _PP_UNSET:
            env.pop("PYTHONPATH", None)
        else:
            env["PYTHONPATH"] = orig
    return env


def enabled() -> bool:
    """Off on Windows (no unix sockets, no setsid) and when DIVAN_HELD=0."""
    return os.name != "nt" and os.environ.get("DIVAN_HELD", "1") != "0"


def held_dir() -> Path:
    d = Path(os.environ[ENV_DIR]) if os.environ.get(ENV_DIR) else CONFIG_DIR / "held"
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    return d


def sock_path(key: str) -> Path:
    return held_dir() / f"{key}.sock"


def state_path(key: str) -> Path:
    return held_dir() / f"{key}.json"


def marker_path() -> Path:
    return held_dir() / "DETACH"


def _alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def note(key: str, what: str) -> None:
    """One line in `events.log`, which outlives the holder: a CLI was stopped
    in a restart on 1 Dec 2026 and nothing left said who asked for it."""
    try:
        p = held_dir() / "events.log"
        if p.exists() and p.stat().st_size > 1_000_000:
            p.replace(p.with_suffix(".log.1"))
        with p.open("a") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {key} pid={os.getpid()} {what}\n")
    except Exception:
        pass


def read_state(key: str) -> dict | None:
    try:
        return json.loads(state_path(key).read_text())
    except Exception:
        return None


def live_keys() -> list[str]:
    """The chats whose CLI a holder is still keeping, oldest first.

    A holder whose CLI is dead and was never seen to exit keeps nothing: it is
    stopped here (`reap`) and left out, so its chat is recovered as one whose
    CLI was killed rather than taken back onto a CLI that is gone. One whose
    CLI exited and was recorded is still here: it has the tail to hand over.

    It may wait a few seconds on such a holder: call it off the event loop.
    """
    out = []
    for p in sorted(held_dir().glob("*.json"), key=lambda p: p.stat().st_mtime):
        st = read_state(p.stem)
        if not (st and _alive(st.get("pid")) and sock_path(p.stem).exists()):
            continue
        if cli_lost(st) and reap(p.stem, st):
            continue
        out.append(p.stem)
    return out


def cli_lost(st: dict) -> bool:
    """The holder's CLI is dead, and the holder has not recorded its exit."""
    cli = st.get("cli_pid")
    return st.get("exit") is None and bool(cli) and not _alive(cli)


def _is_holder(pid: int, key: str) -> bool:
    """Whether `pid` is still the holder of `key`, not a process that took its
    number: it is about to be signalled."""
    try:
        r = subprocess.run(["ps", "-ww", "-o", "args=", "-p", str(pid)],
                           capture_output=True, text=True, timeout=5)
    except Exception:
        return False
    args = r.stdout.split()
    return "divan.held" in r.stdout and "hold" in args and key in args


def reap(key: str, st: dict) -> bool:
    """Stop a holder whose CLI died without it noticing; True once it is gone.

    A holder that is only a moment late — its CLI has just exited — records the
    exit within EXIT_DRAIN_S and is left alone (False): its tail is still the
    daemon's to collect. One that does not is stopped by signal, never over
    its socket: the one of 6 Dec 2026 answered a stop by waiting for good, and
    took SIGTERM no better; only SIGKILL ended it.
    """
    pid = st.get("pid")
    end = time.time() + EXIT_DRAIN_S + 1
    while True:
        now = read_state(key)
        if not now or not _alive(pid):
            return True
        if now.get("pid") != pid:
            return False                        # a new holder has the chat now
        if not cli_lost(now):
            return False
        if time.time() >= end:
            break
        time.sleep(0.1)
    if not _is_holder(pid, key):
        return True                             # its number went to another process
    note(key, f"holder {pid} keeps a dead CLI ({st.get('cli_pid')}) it never saw exit; stopping it")
    for sig, wait in ((signal.SIGTERM, 3.0), (signal.SIGKILL, 2.0)):
        try:
            os.kill(pid, sig)
        except OSError:
            break
        until = time.time() + wait
        while time.time() < until and _alive(pid):
            time.sleep(0.05)
        if not _alive(pid):
            break
    # A holder that was killed leaves its socket and state behind.
    if (read_state(key) or {}).get("pid") == pid:
        for p in (state_path(key), sock_path(key)):
            try:
                p.unlink()
            except FileNotFoundError:
                pass
    note(key, f"holder {pid} " + ("still there after SIGKILL" if _alive(pid) else "stopped"))
    return True


def mark_detaching() -> None:
    """Said by a daemon about to stop: the relays going away now are a restart."""
    marker_path().write_text(json.dumps({"pid": os.getpid(), "at": time.time()}))


def clear_detaching() -> None:
    try:
        marker_path().unlink()
    except FileNotFoundError:
        pass


def is_detaching(pid: int | None = None) -> bool:
    try:
        return json.loads(marker_path().read_text()).get("pid") == (os.getpid() if pid is None else pid)
    except Exception:
        return False


def command(*args: str) -> list[str]:
    """This module run by this interpreter: the relay and the holder start in
    the chat's folder, and `-P` keeps that folder off the import path, so a
    `divan` package a repository carries is never the one that runs."""
    return [sys.executable, "-P", "-m", "divan.held", *args]


def relay_script() -> str:
    """An executable that is the relay, for the SDK's `cli_path` (which takes a
    program, not a program and arguments)."""
    d = held_dir() / "bin"
    d.mkdir(exist_ok=True)
    p = d / "relay"
    body = f'#!/bin/sh\nexec {shlex.join(command("relay"))} "$@"\n'
    try:
        if p.read_text() == body:
            return str(p)
    except FileNotFoundError:
        pass
    tmp = p.with_suffix(".tmp")
    tmp.write_text(body)
    tmp.chmod(0o755)
    tmp.replace(p)
    return str(p)


def relay_env(key: str, dialect: str, cli: str, fresh: bool = False,
              perm_mode: str = "") -> dict[str, str]:
    orig = os.environ.get("PYTHONPATH")
    return {ENV_KEY: key, ENV_DIALECT: dialect, ENV_CLI: cli, ENV_DIR: str(held_dir()),
            ENV_FRESH: "1" if fresh else "",
            ENV_PERM: perm_mode or "",
            ENV_ORIG_PP: _PP_UNSET if orig is None else orig,
            "PYTHONPATH": _safe_pythonpath(orig)}


def fingerprint(cli: str, args: list[str], cwd: str, env: dict) -> str:
    """Which CLI process this is, for handing it to a new daemon: the tool, the
    folder and the sign-in.

    Not the model, effort or permission mode: a daemon that has just started
    names the model before its catalog has loaded (`opus`, not the full id) and
    would take its own chat's CLI for a stranger and stop it mid-turn (7 Nov
    2026). A change of those is the session's to act on — it closes the client,
    which stops the CLI — and never reaches here. Not the system prompt, which
    differs on every start, nor `--resume`.
    """
    home = env.get("CLAUDE_CONFIG_DIR") or env.get("CODEX_HOME") or ""
    raw = json.dumps([os.path.realpath(cli), os.path.realpath(cwd), home])
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


async def stop(key: str, timeout: float = 15) -> bool:
    """Stop a holder and its CLI, for a chat that no longer exists."""
    try:
        r, w = await asyncio.wait_for(asyncio.open_unix_connection(str(sock_path(key)), limit=LIMIT), 3)
    except Exception:
        return False
    try:
        w.write(b'{"stop":1}\n')
        await w.drain()
        end = time.time() + timeout
        while time.time() < end:
            line = await asyncio.wait_for(r.readline(), max(0.1, end - time.time()))
            if not line:
                break
        # EOF acknowledges the CLI exit, not the holder's socket/state
        # cleanup. A replacement must not race that cleanup under the same key.
        while sock_path(key).exists():
            if time.time() >= end:
                return False
            await asyncio.sleep(0.05)
        return True
    except Exception:
        return False
    finally:
        w.close()
        try:
            await w.wait_closed()
        except OSError:
            pass


# ── the holder ──────────────────────────────────────────────────────────────

def _obj(line: str) -> dict | None:
    if not line.startswith("{"):
        return None
    try:
        o = json.loads(line)
    except ValueError:
        return None
    return o if isinstance(o, dict) else None


class Holder:
    def __init__(self, key: str, dialect: str, fp: str, argv: list[str]):
        self.key, self.dialect, self.fp, self.argv = key, dialect, fp, argv
        self.perm_mode: str | None = os.environ.get(ENV_PERM) or None
        self.lines: list[str | None] = []    # the CLI's output; None is a line dropped
        self.base = 0                        # offset of lines[0]
        self.delivered = 0                   # next offset to hand a relay
        self.open_req: dict = {}             # request id the CLI is waiting on -> offset
        self.unit_start: int | None = None   # offset of the block being written
        self.in_turn = False
        self.turn_id: str | None = None
        self.delivery_ids: list[str] = []
        self.completed_delivery_ids: list[str] = []
        self._result_costs: dict[int, float] = {}
        self.delivered_cost_usd: float = 0.0
        self.attached_cost_usd: float = 0.0
        self.init_resp = None
        self.init_req_id = None
        self.thread_resp = None
        self.thread_req_id = None
        self.client_ids: set = set()
        self.handshook = False               # this client's `initialize` answered from the cache
        self.gated = False                   # a client is attaching: hand nothing over yet
        self.writer: asyncio.StreamWriter | None = None
        self.attaches = 0
        self.last_client = time.time()
        self.exit_code: int | None = None
        self.spent = False                   # its CLI exited and a relay wants a new one
        self.proc: asyncio.subprocess.Process | None = None
        self.done = asyncio.Event()
        self._stopping = False
        self._exiting = False                # the exit is being recorded (`_exited`)
        self._read = 0                       # lines read from the CLI so far
        self._reader: asyncio.Task | None = None
        # One hand-over at a time: the CLI's reader and a relay's replay both
        # deliver, and two of them walking `delivered` would send a line twice.
        self.pump = asyncio.Lock()

    # offsets
    def _end(self) -> int:
        return self.base + len(self.lines)

    def _line(self, off: int) -> str | None:
        return self.lines[off - self.base]

    def _trim(self) -> None:
        keep = self.delivered
        if self.unit_start is not None:
            keep = min(keep, self.unit_start)
        if self.open_req:
            keep = min(keep, min(self.open_req.values()))
        cut = keep - self.base
        if cut > 256:
            del self.lines[:cut]
            self.base = keep

    def _save(self) -> None:
        st = {"pid": os.getpid(), "cli_pid": self.proc.pid if self.proc else None,
              "dialect": self.dialect, "fp": self.fp, "perm_mode": self.perm_mode,
              "in_turn": self.in_turn,
              "turn_id": self.turn_id, "attaches": self.attaches,
              "delivery_ids": self.delivery_ids, "completed_delivery_ids": self.completed_delivery_ids,
              "cost_usd": self.delivered_cost_usd, "cost_baseline_usd": self.attached_cost_usd,
              "exit": self.exit_code, "at": time.time()}
        # A state file not written is logged, never raised: on 4 Dec 2026 a
        # full disk killed the CLI's reader here and its holder hung for a day.
        try:
            tmp = state_path(self.key).with_suffix(".tmp")
            tmp.write_text(json.dumps(st))
            tmp.replace(state_path(self.key))
        except Exception as e:
            note(self.key, f"state not saved: {e!r}")

    # what the CLI says
    def _complete_delivery(self) -> None:
        self.in_turn = False
        if self.delivery_ids:
            self.completed_delivery_ids, self.delivery_ids = self.delivery_ids, []
        self._save()

    def _classify_out(self, off: int, o: dict) -> bool:
        """Book-keep one line of the CLI's; False drops it."""
        keep = True
        if self.dialect == "claude":
            t = o.get("type")
            if t == "control_response":
                rid = (o.get("response") or {}).get("request_id")
                if rid is not None and rid == self.init_req_id:
                    self.init_resp = (o.get("response") or {}).get("response")
                    self.init_req_id = None
                if rid not in self.client_ids:
                    keep = False
                self.client_ids.discard(rid)
            elif t == "control_request":
                self.open_req[o.get("request_id")] = off
            elif t == "control_cancel_request":
                self.open_req.pop(o.get("request_id"), None)
            elif t == "result":
                raw_cost = o.get("total_cost_usd")
                if isinstance(raw_cost, (int, float)) and not isinstance(raw_cost, bool):
                    self._result_costs[off] = float(raw_cost)
                self._complete_delivery()
            elif t == "stream_event" and not o.get("parent_tool_use_id"):
                et = (o.get("event") or {}).get("type")
                if et == "content_block_start":
                    self.unit_start = off
                elif et in ("content_block_stop", "message_stop"):
                    self.unit_start = None
        else:
            if "id" in o and "method" not in o:
                rid = o["id"]
                if o.get("error") and rid in self.delivery_ids:
                    self._complete_delivery()
                if rid == self.init_req_id:
                    self.init_resp, self.init_req_id = o.get("result"), None
                elif rid == self.thread_req_id:
                    self.thread_resp, self.thread_req_id = o.get("result"), None
                if rid not in self.client_ids:
                    keep = False
                self.client_ids.discard(rid)
            elif "id" in o:
                self.open_req[o["id"]] = off
            else:
                m, p = o.get("method"), o.get("params") or {}
                if m == "turn/started":
                    self.in_turn, self.turn_id = True, (p.get("turn") or {}).get("id")
                    self._save()
                elif m == "turn/completed":
                    self._complete_delivery()
                elif m == "item/started" and (p.get("item") or {}).get("type") == "agentMessage":
                    self.unit_start = off
                elif m == "item/completed" and (p.get("item") or {}).get("type") == "agentMessage":
                    self.unit_start = None
        return keep

    async def _send(self, frame: dict) -> bool:
        w = self.writer
        if w is None:
            return False
        try:
            w.write((json.dumps(frame) + "\n").encode())
            await w.drain()
            return True
        except Exception:
            self._drop_client(w)
            return False

    def _drop_client(self, w) -> None:
        if self.writer is w:
            self.writer = None
            self.last_client = time.time()
        try:
            w.close()
        except Exception:
            pass

    async def _pump_out(self) -> None:
        """Hand every line not yet handed over, in order."""
        async with self.pump:
            await self._pump_locked()

    async def _pump_locked(self) -> None:
        if self.gated:
            return
        while self.writer is not None and self.delivered < self._end():
            line = self._line(self.delivered)
            if line is not None and not await self._send({"l": line}):
                return
            cost = self._result_costs.pop(self.delivered, None)
            if cost is not None:
                self.delivered_cost_usd = cost
                self._save()
            self.delivered += 1
        self._trim()

    async def read_cli(self) -> None:
        assert self.proc and self.proc.stdout
        try:
            while True:
                raw = await self.proc.stdout.readline()
                if not raw:
                    break
                self._read += 1
                line = raw.decode(errors="replace").rstrip("\n")
                off = self._end()
                o = _obj(line)
                try:
                    keep = self._classify_out(off, o) if o is not None else True
                except Exception as e:
                    note(self.key, f"bookkeeping failed: {e!r}")
                    keep = True
                self.lines.append(line if keep else None)
                await self._pump_out()
        except Exception as e:
            note(self.key, f"reading the cli failed: {e!r}")
        # Whatever went wrong above, the exit is recorded and `done` is set:
        # stop() and run() wait on it.
        await self._exited()

    async def _exited(self) -> None:
        """Record the CLI's exit and tell the relay attached, once, by whichever
        sees it first: the reader at the end of the output, or `watch_cli`
        when the output does not end. `done` is set whatever fails."""
        if self._exiting:
            return
        self._exiting = True
        try:
            self.exit_code = await self._cli_exit()
            note(self.key, f"cli exited {self.exit_code}" + (" (stopped)" if self._stopping else ""))
            self._save()
            # A client still attaching is told by `serve_client`, after its replay.
            if self.writer is not None and not self.gated:
                await self._pump_out()
                await self._send({"x": self.exit_code})
        finally:
            self.done.set()

    async def _cli_exit(self, every: float = 0.05) -> int:
        """The CLI's exit status, once it has exited.

        Not `proc.wait()`: on Python 3.12, which the daemon runs, that returns
        only once every pipe of the CLI has closed as well (CPython gh-119710,
        changed in later versions), and a child the CLI left behind — a
        background job — can hold one open for good. The status is there as
        soon as the process is reaped.
        """
        assert self.proc
        while self.proc.returncode is None:
            await asyncio.sleep(every)
        return self.proc.returncode

    async def watch_cli(self) -> None:
        """Notice the CLI's exit from the process, not from its output.

        The output normally ends with the process, and the reader records the
        exit. When it does not — the reader is gone, or a child the CLI left
        behind still holds the pipe — nothing else would: the holder waited
        on it for 21 hours on 6 Dec 2026. So once the process has exited and
        its output has gone quiet for EXIT_DRAIN_S, the exit is recorded here,
        what was read is handed over, and the relay is told.
        """
        await self._cli_exit(every=0.5)
        seen = -1
        while not self.done.is_set() and not self._exiting and self._read != seen:
            seen = self._read
            try:
                await asyncio.wait_for(self.done.wait(), EXIT_DRAIN_S)
            except asyncio.TimeoutError:
                pass
        if self.done.is_set() or self._exiting:
            return
        note(self.key, "the cli exited but its output did not end; recording the exit without it")
        if self._reader is not None and not self._reader.done():
            # Nothing it reads now may reach the relay after the exit.
            self._reader.cancel()
            await asyncio.gather(self._reader, return_exceptions=True)
        await self._exited()

    async def read_err(self) -> None:
        assert self.proc and self.proc.stderr
        log = open(held_dir() / f"{self.key}.err", "ab")
        try:
            while chunk := await self.proc.stderr.read(8192):
                log.write(chunk)
                log.flush()
                await self._send({"e": chunk.decode(errors="replace")})
        finally:
            log.close()

    # what the daemon says
    async def _write_cli(self, line: str, *, user: bool = False, delivery_id=None) -> None:
        if self.proc is None or self.proc.stdin is None or self.exit_code is not None:
            return
        try:
            self.proc.stdin.write((line + "\n").encode())
            if user:
                # No await between the pipe write and its receipt. A daemon
                # restart can therefore distinguish this request from the
                # previous idle turn, even before turn/started arrives.
                self.in_turn = True
                if self.dialect == "codex":
                    self.turn_id = None
                if isinstance(delivery_id, str) and delivery_id not in self.delivery_ids:
                    self.delivery_ids.append(delivery_id)
                self._save()
            await self.proc.stdin.drain()
        except Exception:
            pass

    async def _from_client(self, line: str) -> None:
        o = _obj(line)
        if o is None:
            return await self._write_cli(line)
        user, delivery_id = False, None
        if self.dialect == "claude":
            t = o.get("type")
            if t == "control_request":
                rid = o.get("request_id")
                if (o.get("request") or {}).get("subtype") == "initialize":
                    if self.init_resp is not None:
                        await self._send({"l": json.dumps({"type": "control_response", "response": {
                            "subtype": "success", "request_id": rid, "response": self.init_resp}})})
                        self.handshook = True
                        return
                    self.init_req_id = rid
                self.client_ids.add(rid)
            elif t == "control_response":
                self.open_req.pop((o.get("response") or {}).get("request_id"), None)
            elif t == "user" and not o.get("parent_tool_use_id"):
                user, delivery_id = True, o.get("uuid")
        else:
            if "method" in o and "id" in o:
                m, rid = o["method"], o["id"]
                if m == "turn/start":
                    user, delivery_id = True, rid
                if m == "initialize":
                    if self.init_resp is not None:
                        await self._send({"l": json.dumps({"id": rid, "result": self.init_resp})})
                        self.handshook = True
                        return
                    self.init_req_id = rid
                elif m in ("thread/start", "thread/resume"):
                    if self.thread_resp is not None:
                        await self._send({"l": json.dumps({"id": rid, "result": self.thread_resp})})
                        return
                    self.thread_req_id = rid
                self.client_ids.add(rid)
            elif "method" in o:
                if o["method"] == "initialized" and self.attaches > 1:
                    return
            elif "id" in o:
                self.open_req.pop(o["id"], None)
        await self._write_cli(line, user=user, delivery_id=delivery_id)

    async def serve_client(self, r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        try:
            first = await asyncio.wait_for(r.readline(), 10)
        except Exception:
            w.close()
            return
        hello = _obj(first.decode(errors="replace")) or {}
        if hello.get("stop"):
            await self.stop("asked by a stop hello")
            w.write(b'{"x":0}\n')
            w.close()
            return
        if hello.get("fresh") and self.exit_code is not None:
            # A turn picked up again after its CLI was killed reached this
            # holder while it was still going away, and read the old exit back
            # each time (1 Dec 2026). It wants a CLI, and this one is gone.
            self.spent = True
            note(self.key, "spent: a relay wanted a running CLI")
            w.write(b'{"gone":1}\n')
            await w.drain()
            w.close()
            return
        hello_perm = hello.get("perm_mode")
        if hello.get("fp") != self.fp or (
            self.perm_mode
            and hello_perm
            and hello_perm != self.perm_mode
            and (
                hello.get("fresh")
                or not self.in_turn
                or perm_stricter(hello_perm, self.perm_mode)
            )
        ):
            w.write(b'{"mismatch":1}\n')
            await w.drain()
            w.close()
            return
        if self.writer is not None:
            self._drop_client(self.writer)
        self.writer = w
        self.attaches += 1
        self.client_ids = set()
        self.handshook = False
        self.gated = True
        self.attached_cost_usd = self.delivered_cost_usd
        self._save()
        await self._send({"ok": 1, "attached": self.attaches > 1, "in_turn": self.in_turn,
                          "turn_id": self.turn_id})
        # The handshake goes first, the replay after it. The SDK parks every
        # line but a control answer in a 100-deep buffer that nobody empties
        # until `connect` returns; a replay longer than that — a long Write
        # still being typed out — filled it ahead of the `initialize` answer,
        # and the new daemon gave up on the CLI after 60 s (7 Nov 2026).
        # Meanwhile the CLI's new lines are kept, not handed over (`gated`).
        try:
            if self.init_resp is not None:
                end = time.time() + HANDSHAKE_S
                while not self.handshook and time.time() < end:
                    try:
                        raw = await asyncio.wait_for(r.readline(), max(0.1, end - time.time()))
                    except asyncio.TimeoutError:
                        break
                    if not raw or await self._client_frame(raw) is False:
                        self._drop_client(w)
                        return
        except Exception:
            self._drop_client(w)
            return
        # Replay: the requests still open from before, then everything not yet
        # handed over — rewound to the start of the block being written.
        async with self.pump:
            self.gated = False
            start = self.delivered
            if self.unit_start is not None and self.unit_start < start:
                start = self.unit_start
            start = max(start, self.base)
            for rid, off in sorted(self.open_req.items(), key=lambda kv: kv[1]):
                if off < start and off >= self.base and self._line(off) is not None:
                    await self._send({"l": self._line(off)})
            self.delivered = start
            await self._pump_locked()
        if self.exit_code is not None:
            await self._send({"x": self.exit_code})
        try:
            while True:
                raw = await r.readline()
                if not raw or await self._client_frame(raw) is False:
                    break
        except Exception:
            pass
        finally:
            self._drop_client(w)

    async def _client_frame(self, raw: bytes) -> bool:
        """One frame from the relay; False when the client is leaving."""
        f = _obj(raw.decode(errors="replace"))
        if not f:
            return True
        if "w" in f:
            await self._from_client(f["w"])
        elif f.get("stop"):
            await self.stop("asked by its relay")
            await self._send({"x": self.exit_code if self.exit_code is not None else 0})
            return False
        elif f.get("detach"):
            return False
        return True

    async def stop(self, why: str = "") -> None:
        if self._stopping or self.proc is None:
            return
        note(self.key, f"stopping: {why}")
        self._stopping = True
        p = self.proc
        if p.returncode is None:
            try:
                if p.stdin:
                    p.stdin.close()
                await asyncio.wait_for(self._cli_exit(), 3)
            except Exception:
                try:
                    p.terminate()
                    await asyncio.wait_for(self._cli_exit(), 5)
                except Exception:
                    try:
                        p.kill()
                        await asyncio.wait_for(self._cli_exit(), 5)
                    except Exception:
                        pass
        # The CLI is gone; its exit is normally recorded by now or a moment
        # after. If nothing records it — the reader and the watcher both gone —
        # it is recorded here: a stop that waited on it for good is what kept
        # a holder through SIGTERM on 6 Dec 2026.
        try:
            await asyncio.wait_for(self.done.wait(), EXIT_DRAIN_S + 1)
        except asyncio.TimeoutError:
            note(self.key, "stopping: nothing recorded the cli's exit; recording it now")
            await self._exited()
            # …or a recorder already at it is stuck telling a relay that does
            # not read: the holder ends all the same.
            self.done.set()

    async def watch_orphan(self) -> None:
        while not self.done.is_set():
            await asyncio.sleep(60)
            if self.writer is not None:
                continue
            quiet = time.time() - self.last_client
            if quiet > ORPHAN_HARD_S or (quiet > ORPHAN_S and not self.in_turn):
                await self.stop("orphaned")

    async def run(self) -> int:
        env = _cli_env()
        self.proc = await asyncio.create_subprocess_exec(
            *self.argv, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, env=env, limit=LIMIT)
        sp = sock_path(self.key)
        try:
            sp.unlink()
        except FileNotFoundError:
            pass
        try:
            server = await asyncio.start_unix_server(self.serve_client, path=str(sp), limit=LIMIT)
        except BaseException:
            if self.proc.returncode is None:
                self.proc.kill()
            await self.proc.wait()
            raise
        os.chmod(sp, 0o600)
        self._save()
        self._reader = asyncio.create_task(self.read_cli())
        tasks = [self._reader, asyncio.create_task(self.read_err()),
                 asyncio.create_task(self.watch_cli()), asyncio.create_task(self.watch_orphan())]
        await self.done.wait()
        # The tail of a CLI that exited is kept for a daemon that is not here
        # to collect it, for a while.
        end = time.time() + EXITED_KEEP_S
        while self.writer is None and time.time() < end and not self._stopping and not self.spent:
            await asyncio.sleep(1)
        while self.writer is not None and time.time() < end and not self._stopping:
            await asyncio.sleep(0.2)
        server.close()
        if self.writer is not None:
            self._drop_client(self.writer)
        await server.wait_closed()
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._remove_files()
        return self.exit_code or 0

    def _remove_files(self) -> None:
        # Removing the socket last lets stop() wait for all keyed files to go.
        for p in (state_path(self.key), held_dir() / f"{self.key}.err",
                  held_dir() / f"{self.key}.log", sock_path(self.key)):
            try:
                p.unlink()
            except FileNotFoundError:
                pass

    def abandon(self) -> None:
        """Leave now: a SIGTERM was not enough to end this holder in TERM_S."""
        note(self.key, f"still here {TERM_S:.0f}s after SIGTERM; leaving")
        if self.proc is not None and self.proc.returncode is None:
            try:
                self.proc.kill()
            except Exception:
                pass
        if (read_state(self.key) or {}).get("pid") == os.getpid():
            self._remove_files()
        os._exit(1)


def hold_main(key: str, dialect: str, fp: str, argv: list[str]) -> int:
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    h = Holder(key, dialect, fp, argv)

    async def go() -> int:
        loop = asyncio.get_running_loop()
        deadline: list[asyncio.TimerHandle] = []

        def term() -> None:
            asyncio.ensure_future(h.stop("SIGTERM"))
            # Whatever the stop ends up waiting on, the holder goes: one that
            # stayed through SIGTERM kept a chat stuck for 21 hours (6 Dec 2026).
            if not deadline:
                deadline.append(loop.call_later(TERM_S, h.abandon))
        loop.add_signal_handler(signal.SIGTERM, term)
        return await h.run()
    return asyncio.run(go())


# ── the relay ───────────────────────────────────────────────────────────────

def _passthrough(dialect: str, args: list[str]) -> bool:
    """Calls that are not a session — `claude -v`, a codex subcommand — run the
    real CLI as they are."""
    if dialect == "claude":
        return "--input-format" not in args
    # `app-server` alone, or followed by nothing but `-c key=value` overrides
    # (an agent's own MCP server): a session either way. `app-server daemon`,
    # `app-server generate-ts` and the rest are subcommands.
    rest = args[1:]
    session = args[:1] == ["app-server"] and len(rest) % 2 == 0 and all(a == "-c" for a in rest[::2])
    return not session


def _detaching(parent: int) -> bool:
    if os.getppid() != parent:
        return True                         # the daemon died under us
    return is_detaching(parent)


async def _connect(key: str, fp: str, fresh: bool = False, perm_mode: str = ""):
    r, w = await asyncio.open_unix_connection(str(sock_path(key)), limit=LIMIT)
    w.write((json.dumps({"hello": 1, "fp": fp, "fresh": fresh, "perm_mode": perm_mode}) + "\n").encode())
    await w.drain()
    first = _obj((await asyncio.wait_for(r.readline(), 10)).decode(errors="replace")) or {}
    return r, w, first


async def _gone(key: str, timeout: float = 10) -> None:
    """Until a spent holder has cleared its socket and state away: a new one
    started before would have them deleted under it."""
    pid = (read_state(key) or {}).get("pid")
    end = time.time() + timeout
    while time.time() < end and _alive(pid) and sock_path(key).exists():
        await asyncio.sleep(0.05)


def _spawn_holder(key: str, dialect: str, fp: str, argv: list[str]) -> None:
    errlog = open(held_dir() / f"{key}.log", "ab")
    env = dict(os.environ)
    if ENV_ORIG_PP not in env:
        orig = env.get("PYTHONPATH")
        env[ENV_ORIG_PP] = _PP_UNSET if orig is None else orig
    env["PYTHONPATH"] = _safe_pythonpath(env.get("PYTHONPATH"))
    subprocess.Popen([*command("hold", key, dialect, fp, "--"), *argv],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=errlog,
                     cwd=os.getcwd(), env=env, start_new_session=True,
                     close_fds=True)
    errlog.close()


async def _attach(key: str, dialect: str, fp: str, argv: list[str], fresh: bool = False):
    st = read_state(key)
    if st and _alive(st.get("pid")) and cli_lost(st) and await asyncio.to_thread(reap, key, st):
        # A holder keeping a CLI that died unseen answers the handshake from
        # its cache and then nothing more. It is stopped; a turn being taken
        # back is not in any new CLI, so it is left to the daemon to resume.
        if not fresh:
            raise RuntimeError(f"the held CLI of {key} is gone")
    perm_mode = os.environ.get(ENV_PERM) or ""
    for attempt in range(2):
        try:
            r, w, first = await _connect(key, fp, fresh, perm_mode)
        except (FileNotFoundError, ConnectionRefusedError, OSError, asyncio.TimeoutError):
            first, r, w = None, None, None
        if first and first.get("ok"):
            return r, w
        if first and first.get("gone"):
            w.close()
            await _gone(key)
        elif first and first.get("mismatch"):
            # A different CLI under this chat's name (the model changed while we
            # were away): it is not ours to talk to, so it is stopped.
            w.close()
            await stop(key)
        elif w is not None:
            w.close()
        _spawn_holder(key, dialect, fp, argv)
        end = time.time() + 15
        while time.time() < end:
            await asyncio.sleep(0.05)
            try:
                r, w, first = await _connect(key, fp, perm_mode=perm_mode)
            except (FileNotFoundError, ConnectionRefusedError, OSError, asyncio.TimeoutError):
                continue
            if first.get("ok"):
                return r, w
            w.close()
    raise RuntimeError(f"could not start the holder for {key}")


async def relay(argv_in: list[str]) -> int:
    key = os.environ.get(ENV_KEY) or ""
    dialect = os.environ.get(ENV_DIALECT) or "claude"
    cli = os.environ.get(ENV_CLI) or ""
    argv = [cli, *argv_in]
    parent = os.getppid()
    fp = fingerprint(cli, argv_in, os.getcwd(), dict(os.environ))
    r, w = await _attach(key, dialect, fp, argv, fresh=os.environ.get(ENV_FRESH) == "1")
    loop = asyncio.get_running_loop()
    stdin = asyncio.StreamReader(limit=LIMIT)
    await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(stdin), sys.stdin)
    out = sys.stdout.buffer
    exit_code: list[int] = []
    leaving = asyncio.Event()

    async def leave() -> None:
        if leaving.is_set():
            return
        leaving.set()
        try:
            # A daemon killed outright closes this pipe a moment before the
            # system hands this process to launchd, so for that moment it looks
            # like a chat done with its CLI. 3 Dec 2026: a `kickstart -k` stopped
            # a turn mid-way that the holder was there to keep.
            detach = _detaching(parent)
            end = time.monotonic() + 0.5
            while not detach and time.monotonic() < end:
                await asyncio.sleep(0.02)
                detach = _detaching(parent)
            if detach:
                w.write(b'{"detach":1}\n')
            else:
                note(key, f"relay asks to stop (daemon {parent}, parent now {os.getppid()})")
                w.write(b'{"stop":1}\n')
            await w.drain()
        except Exception:
            pass

    async def down() -> None:
        try:
            while True:
                raw = await r.readline()
                if not raw:
                    break
                f = _obj(raw.decode(errors="replace"))
                if not f:
                    continue
                if "l" in f:
                    try:
                        out.write(f["l"].encode() + b"\n")
                        out.flush()
                    except (BrokenPipeError, ValueError):
                        await leave()
                        break
                elif "e" in f:
                    try:
                        sys.stderr.write(f["e"])
                        sys.stderr.flush()
                    except Exception:
                        pass
                elif "x" in f:
                    exit_code.append(int(f["x"] or 0))
                    break
        except Exception:
            pass

    async def up() -> None:
        while True:
            raw = await stdin.readline()
            if not raw:
                break
            w.write((json.dumps({"w": raw.decode(errors="replace").rstrip("\n")}) + "\n").encode())
            await w.drain()
        await leave()

    loop.add_signal_handler(signal.SIGTERM, lambda: asyncio.ensure_future(leave()))
    loop.add_signal_handler(signal.SIGHUP, lambda: asyncio.ensure_future(leave()))
    d = asyncio.create_task(down())
    u = asyncio.create_task(up())
    left = asyncio.create_task(leaving.wait())
    done, _ = await asyncio.wait({d, u, left}, return_when=asyncio.FIRST_COMPLETED)
    if d not in done:
        # Asked to stop: the CLI's exit status comes back; asked to detach:
        # nothing will, and there is nothing to wait for.
        await leaving.wait()
        try:
            await asyncio.wait_for(d, 0.5 if _detaching(parent) else 15)
        except Exception:
            pass
    for t in (u, left):
        t.cancel()
    try:
        w.close()
    except Exception:
        pass
    code = exit_code[0] if exit_code else 0
    # A CLI ended by a signal exits here as a shell reports it (SIGKILL: 137),
    # which is how the daemon tells a killed CLI from one that failed; a
    # negative status would leave the process as 256 minus it.
    return code if code >= 0 else 128 - code


def main(argv: list[str]) -> int:
    if not argv:
        print("usage: python -m divan.held relay|hold …", file=sys.stderr)
        return 2
    if argv[0] == "hold":
        key, dialect, fp = argv[1], argv[2], argv[3]
        rest = argv[argv.index("--") + 1:]
        return hold_main(key, dialect, fp, rest)
    if argv[0] == "relay":
        args = argv[1:]
        dialect = os.environ.get(ENV_DIALECT) or "claude"
        cli = os.environ.get(ENV_CLI) or ""
        if not os.environ.get(ENV_KEY) or not cli or _passthrough(dialect, args):
            env = _cli_env()
            os.execvpe(cli or "claude", [cli or "claude", *args], env)
        return asyncio.run(relay(args))
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
