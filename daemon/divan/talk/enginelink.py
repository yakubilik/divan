"""The daemon's end of the talk engine: find one, or start one, and open calls on it.

`talk_engine = "/path/to.sock"` in config.toml names an engine somebody else
runs (one for the whole computer, under launchd). Without it the daemon starts
its own as a child the first time somebody calls, on a socket in its home, and
stops it a quarter of an hour after the last call: the models are several
gigabytes that nobody needs loaded while nobody is talking.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import struct
import sys
import time
from pathlib import Path

from ..security import safe_socket
from . import wire

log = logging.getLogger("divan.talk.link")
KEEP_S = 900
WARM_BACKOFF_MIN_S = 120.0
WARM_BACKOFF_MAX_S = 900.0
OPEN_RETRY_GAP_S = 10.0


class _LoadFailed(RuntimeError):
    pass


class EngineCall:
    """One call's connection to the engine."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.reader, self.writer = reader, writer

    def op(self, op: str, **data) -> None:
        if not self.writer.is_closing():
            self.writer.write(wire.jframe({"op": op, **data}))

    def audio(self, t_ms: int, packet: bytes) -> None:
        if not self.writer.is_closing():
            self.writer.write(wire.frame(wire.A_UP, struct.pack(">I", t_ms & 0xFFFFFFFF) + packet))

    async def events(self):
        """Yield `(kind, value)`: a dict for an event, `(utt, packet)` for audio."""
        try:
            while True:
                kind, payload = await wire.read_frame(self.reader)
                if kind == wire.J:
                    yield "event", json.loads(payload)
                elif kind == wire.A_DOWN and len(payload) > 2:
                    yield "audio", (struct.unpack_from(">H", payload)[0], payload[2:])
        except (asyncio.IncompleteReadError, ConnectionError, OSError):
            return

    def close(self) -> None:
        try:
            self.op("close")
            self.writer.close()
        except Exception:
            pass


class EngineLink:
    def __init__(self, home: Path, shared: str = ""):
        self.shared = shared.strip()
        self.own = str(home / "talk" / "engine.sock")
        self.proc: asyncio.subprocess.Process | None = None
        self.calls = 0
        self._lock = asyncio.Lock()
        self._retired = False
        self.resident = False
        self._warm_backoff = WARM_BACKOFF_MIN_S
        self._warm_retry_at = 0.0
        self._open_retried_at = 0.0

    @property
    def path(self) -> str:
        return self.shared or self.own

    async def _connect(self) -> EngineCall | None:
        if not hasattr(asyncio, "open_unix_connection"):
            raise RuntimeError("calls need unix sockets, which this system does not have")
        if self.shared:
            why = safe_socket(self.shared)
            if why:
                raise RuntimeError(f"the engine socket {self.shared} is not used: {why}")
        try:
            r, w = await asyncio.open_unix_connection(self.path)
            return EngineCall(r, w)
        except (OSError, ConnectionError):
            return None

    async def _start(self) -> None:
        Path(self.own).parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        # A resident engine stays for as long as the daemon runs; one started
        # for a call leaves a quarter of an hour after the last.
        keep = 0 if self.resident else KEEP_S
        # The engine a daemon starts never downloads: models come from
        # `divan talk-engine --fetch`, which somebody ran on purpose. Without
        # them it says so and the caller is told.
        daemon_dir = str(Path(__file__).resolve().parents[2])
        kept_pp = [p for p in (os.environ.get("PYTHONPATH") or "").split(os.pathsep) if p and os.path.isabs(p)]
        env = {**os.environ, "HF_HUB_OFFLINE": "1",
               "PYTHONPATH": os.pathsep.join(dict.fromkeys([daemon_dir, *kept_pp]))}
        with open(Path(self.own).parent / "engine.log", "ab") as logf:
            self.proc = await asyncio.create_subprocess_exec(
                sys.executable, "-P", "-m", "divan.talk.engine", "--socket", self.own, "--idle-exit", str(keep),
                stdout=logf, stderr=logf, stdin=asyncio.subprocess.DEVNULL, start_new_session=True,
                cwd=str(Path(self.own).parent), env=env)
        self._pidfile().write_text(str(self.proc.pid))
        log.info("started a talk engine, pid %s", self.proc.pid)

    def _pidfile(self) -> Path:
        return Path(self.own).parent / "engine.pid"

    def _retire_own(self) -> bool:
        """Stop the engine an earlier run of this daemon started, by the pid
        written beside its socket in this daemon's own home: the one engine
        this daemon has the right to stop. A shared engine is never touched."""
        try:
            pid = int(self._pidfile().read_text().strip())
            os.kill(pid, signal.SIGTERM)
            return True
        except (OSError, ValueError):
            return False

    async def _retire_and_wait(self) -> bool:
        killed = self._retire_own()
        if self.proc is not None:
            await self.stop()
            killed = True
        if not killed:
            return False
        for _ in range(50):
            if not os.path.exists(self.own):
                break
            await asyncio.sleep(0.2)
        return True

    async def warm(self) -> str:
        """Have this daemon's own engine up, models loaded, before anybody
        needs it: dictation is opened by a tap and its first words must not
        wait seconds for Whisper to load (docs/TALK.md, "Dictation"). Returns
        what it did. A shared engine is somebody else's to run and is left alone;
        an engine of this daemon's from other code, with nobody on it, is
        replaced, so the first dictation after an update is not the one that
        finds out."""
        if self.shared or not hasattr(asyncio, "open_unix_connection"):
            return "shared"
        async with self._lock:
            stats = await self._stats()
            if stats is not None:
                busy = bool(stats.get("calls") or self.calls)
                same_build = stats.get("build") in (None, wire.build())
                if stats.get("ready") and not stats.get("error"):
                    self._warm_backoff = WARM_BACKOFF_MIN_S
                    self._warm_retry_at = 0.0
                if busy:
                    return "up"
                if stats.get("error"):
                    now = time.monotonic()
                    if self._warm_retry_at == 0.0:
                        self._warm_retry_at = now + self._warm_backoff
                        self._warm_backoff = min(WARM_BACKOFF_MAX_S, self._warm_backoff * 2)
                        return "backoff"
                    if now < self._warm_retry_at:
                        return "backoff"
                    self._warm_retry_at = now + self._warm_backoff
                    self._warm_backoff = min(WARM_BACKOFF_MAX_S, self._warm_backoff * 2)
                elif same_build:
                    return "up"
                if not await self._retire_and_wait():
                    return "up"
            if self.proc is not None and self.proc.returncode is None:
                return "starting"
            await self._start()
            return "started"

    async def _stats(self) -> dict | None:
        """The engine's own account of itself, or None when nothing answers."""
        call = await self._connect()
        if call is None:
            return None
        try:
            call.writer.write(wire.jframe({"op": "stats"}))
            async def first():
                async for kind, ev in call.events():
                    if kind == "event":
                        return ev
                return None
            return await asyncio.wait_for(first(), 5)
        except (asyncio.TimeoutError, OSError):
            return {}
        finally:
            try:
                call.writer.close()
            except Exception:
                pass

    async def open(self, cfg: dict, wait_s: float = 180.0, need: str = wire.CONFIRM_TIMELINE) -> EngineCall:
        """A call on the engine, ready to hear. Raises RuntimeError when no
        engine can be had: the caller is told, never left on a silent line.
        `need` is the capability the engine must say it has: the confirmation
        timeline for a call, dictation for a dictation."""
        try:
            return await self._open(cfg, wait_s, need=need)
        except _LoadFailed as exc:
            if not self.shared and self.calls == 0 and time.monotonic() - self._open_retried_at >= OPEN_RETRY_GAP_S:
                self._open_retried_at = time.monotonic()
                async with self._lock:
                    retired = self.calls == 0 and await self._retire_and_wait()
                if retired:
                    try:
                        return await self._open(cfg, wait_s, need=need)
                    except _LoadFailed as exc2:
                        raise RuntimeError(str(exc2)) from None
            raise RuntimeError(str(exc)) from None
        except RuntimeError as exc:
            if str(exc) not in ("build", "version"):
                raise
            mismatch = str(exc)
        if not self.shared and self.calls == 0 and not self._retired:
            async with self._lock:
                retired = self.calls == 0 and not self._retired and await self._retire_and_wait()
                if retired:
                    self._retired = True
            if retired:
                try:
                    return await self._open(cfg, wait_s, need=need)
                except _LoadFailed as exc:
                    raise RuntimeError(str(exc)) from None
                except RuntimeError as exc:
                    if str(exc) not in ("build", "version"):
                        raise
                    mismatch = str(exc)
        if mismatch == "version":
            # Another protocol: a call on it would hear and never answer.
            raise RuntimeError("the talk engine on this computer is of another version and has to be restarted "
                               "before it can take a call")
        # Other code of the same protocol: the files changed under this daemon
        # and it has not restarted yet, or the engine is the computer's shared
        # one. Neither is stopped; the two speak the same protocol, and a call
        # on mismatched code beats no call, as long as the ready handshake
        # below proves the confirmation timeline before any caller audio is
        # forwarded. It is logged, for whoever restarts things.
        log.warning("the talk engine runs other code than this daemon; checking call capabilities")
        return await self._open(cfg, wait_s, force=True, need=need)

    async def _open(self, cfg: dict, wait_s: float, force: bool = False,
                    need: str = wire.CONFIRM_TIMELINE) -> EngineCall:
        async with self._lock:
            call = await self._connect()
            starts, deadline = 0, time.monotonic() + 25
            while call is None and not self.shared and time.monotonic() < deadline:
                if self.proc is None or self.proc.returncode is not None:
                    if starts >= 2:
                        break
                    starts += 1
                    await self._start()
                await asyncio.sleep(0.2)
                call = await self._connect()
            if call is None:
                raise RuntimeError("the talk engine is not running")
        call.op("open", build=None if force else wire.build(), v=wire.ENGINE, **cfg)
        try:
            async def first():
                async for kind, ev in call.events():
                    if kind == "event":
                        return ev
                return {"ev": "error", "message": "the engine hung up"}
            ev = await asyncio.wait_for(first(), wait_s)
        except asyncio.TimeoutError:
            call.close()
            raise RuntimeError("the talk engine did not get ready in time")
        except BaseException:
            call.close()
            raise
        if ev.get("ev") != "ready":
            call.close()
            if ev.get("message") == "build":
                # An engine that does not say its protocol is of the first one.
                raise RuntimeError("build" if ev.get("v") == wire.ENGINE else "version")
            if ev.get("v") not in (None, wire.ENGINE):
                raise RuntimeError("version")
            msg = str(ev.get("message") or "the talk engine refused the call")
            if ev.get("load_failed"):
                raise _LoadFailed(msg)
            raise RuntimeError(msg)
        capabilities = ev.get("capabilities")
        if not isinstance(capabilities, list) or need not in capabilities:
            call.close()
            if need == wire.DICTATION:
                raise RuntimeError("the talk engine needs an update and restart before it can take dictation")
            raise RuntimeError("the talk engine needs an update and restart to support safe voice confirmations")
        self.calls += 1
        return call

    def done(self) -> None:
        self.calls = max(0, self.calls - 1)

    async def stop(self) -> None:
        p, self.proc = self.proc, None
        if p and p.returncode is None:
            p.terminate()
            try:
                await asyncio.wait_for(p.wait(), 10)
            except asyncio.TimeoutError:
                p.kill()
            log.info("stopped the talk engine, pid %s", p.pid)
