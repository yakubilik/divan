"""The daemon's side of the shared voice engine (voice_engine.py).

One connection per daemon, shared by every call on it and multiplexed by request
id. Nothing here is required: when the engine is not running, not ready, busy or
slow, each caller gets an `EngineDown` and does what it did before the engine
existed (whisper in process, the Claude CLI for the conversation).

The engine's socket is trusted only when a stranger cannot have put it there:
the socket and its directory must belong to this user, to root, or to a macOS
administrator, and the directory must not be writable by anybody else. Without
that check any account on a shared Mac could start a fake engine at the
well-known path first and hear everyone's calls.
"""
from __future__ import annotations

import asyncio
import base64
import grp
import itertools
import json
import logging
import os
import pwd
import stat
import time
from pathlib import Path
from typing import Any, AsyncIterator

from .voice_engine import SOCKET

log = logging.getLogger("rac.engine")

CONNECT_TIMEOUT_S = 1.0
RETRY_AFTER_S = 10.0          # after a failed connect, the in-process path for this long
HELLO_TTL_S = 5.0


class EngineDown(Exception):
    """The engine cannot do this one; take the old path."""


def _trusted_uid(uid: int) -> bool:
    if uid in (0, os.getuid()):
        return True
    try:
        name = pwd.getpwuid(uid).pw_name
        admin = grp.getgrnam("admin")
    except KeyError:
        return False
    return name in admin.gr_mem or pwd.getpwuid(uid).pw_gid == admin.gr_gid


def socket_ok(path: str) -> str | None:
    """Why the socket at `path` is not to be trusted, or None when it is."""
    p = Path(path)
    try:
        st = p.lstat()
        dst = p.parent.lstat()
    except OSError as exc:
        return f"no engine ({exc.strerror})"
    if not stat.S_ISSOCK(st.st_mode):
        return "not a socket"
    if stat.S_ISLNK(dst.st_mode) or not stat.S_ISDIR(dst.st_mode):
        return "its folder is not a plain folder"
    if not (_trusted_uid(st.st_uid) and _trusted_uid(dst.st_uid)):
        return f"owned by uid {st.st_uid}/{dst.st_uid}, not an administrator"
    if dst.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        return "its folder is writable by others"
    return None


class EngineClient:
    def __init__(self, path: str = SOCKET):
        self.path = path
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._pump: asyncio.Task | None = None
        self._waiting: dict[str, asyncio.Queue] = {}
        self._ids = itertools.count(1)
        self._down_until = 0.0
        self._lock = asyncio.Lock()
        self._hello: dict | None = None
        self._hello_at = 0.0
        self._told = ""

    # ── connection ──────────────────────────────────────────────────────────
    async def _connect(self) -> None:
        if self._writer is not None and not self._writer.is_closing():
            return
        if time.monotonic() < self._down_until:
            raise EngineDown("engine was unreachable a moment ago")
        async with self._lock:
            if self._writer is not None and not self._writer.is_closing():
                return
            why = socket_ok(self.path)
            if why is not None:
                self._down(why)
            try:
                self._reader, self._writer = await asyncio.wait_for(
                    asyncio.open_unix_connection(self.path, limit=8 << 20), CONNECT_TIMEOUT_S)
            except (OSError, asyncio.TimeoutError) as exc:
                self._down(f"cannot connect ({exc})")
            self._pump = asyncio.create_task(self._read())
            log.info("voice engine: connected at %s", self.path)
            self._told = ""

    def _down(self, why: str) -> None:
        self._down_until = time.monotonic() + RETRY_AFTER_S
        if why != self._told:
            log.info("voice engine not used: %s", why)
            self._told = why
        raise EngineDown(why)

    async def _read(self) -> None:
        reader = self._reader
        try:
            while True:
                line = await reader.readline()
                if not line:
                    break
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                q = self._waiting.get(str(msg.get("id") or ""))
                if q is not None:
                    q.put_nowait(msg)
        except Exception as exc:
            log.info("voice engine: connection lost (%s)", exc)
        finally:
            writer, self._writer, self._reader = self._writer, None, None
            if writer is not None:
                writer.close()
            for q in self._waiting.values():
                q.put_nowait({"ev": "error", "error": "connection lost"})

    async def _send(self, req: dict) -> asyncio.Queue:
        await self._connect()
        rid = req.setdefault("id", f"r{next(self._ids)}")
        q: asyncio.Queue = asyncio.Queue()
        self._waiting[rid] = q
        try:
            self._writer.write(json.dumps(req, ensure_ascii=False).encode() + b"\n")
            await self._writer.drain()
        except Exception as exc:
            self._waiting.pop(rid, None)
            raise EngineDown(f"send failed ({exc})") from exc
        return q

    def _done(self, rid: str) -> None:
        self._waiting.pop(rid, None)

    async def close(self) -> None:
        if self._writer is not None:
            self._writer.close()
        if self._pump is not None:
            self._pump.cancel()

    # ── requests ────────────────────────────────────────────────────────────
    async def _one(self, req: dict, timeout: float) -> dict:
        q = await self._send(req)
        try:
            msg = await asyncio.wait_for(q.get(), timeout)
        except asyncio.TimeoutError as exc:
            await self.cancel(req["id"])
            if req.get("op") == "hello":
                # Connected but not answering: drop the connection too, so the
                # next try after the pause starts clean.
                if self._writer is not None:
                    self._writer.close()
                self._down(f"no answer to hello in {timeout:.0f} s")
            raise EngineDown(f"{req.get('op')} timed out") from exc
        finally:
            self._done(req["id"])
        if msg.get("ev") == "error":
            raise EngineDown(str(msg.get("error")))
        return msg

    async def hello(self) -> dict:
        """What the engine has loaded; cached for a few seconds."""
        if self._hello is not None and time.monotonic() - self._hello_at < HELLO_TTL_S:
            return self._hello
        if time.monotonic() < self._down_until:
            raise EngineDown("engine did not answer a moment ago")
        self._hello = await self._one({"op": "hello"}, 2.0)
        self._hello_at = time.monotonic()
        return self._hello

    async def status(self) -> dict:
        """What a call can use: {"stt", "turn", "llm"}, all false without an engine."""
        try:
            h = await self.hello()
        except EngineDown:
            return {"stt": False, "turn": False, "llm": False}
        ready = h.get("ready") or {}
        stt = bool(ready.get("fast_stt") and ready.get("final_stt"))
        return {"stt": stt, "turn": stt and bool(h.get("turn")), "llm": bool(ready.get("llm"))}

    async def stt(self, pcm: bytes, final: bool, language: str | None, prompt: str | None,
                  timeout: float) -> str:
        msg = await self._one({"op": "stt", "pcm": base64.b64encode(pcm).decode(), "final": final,
                               "language": language, "prompt": prompt}, timeout)
        return str(msg.get("text") or "")

    async def turn(self, pcm: bytes, timeout: float = 0.5) -> float:
        msg = await self._one({"op": "turn", "pcm": base64.b64encode(pcm).decode()}, timeout)
        return float(msg.get("p") or 0.0)

    async def prefill(self, session: str, messages: list, tools: list | None, *, open_end: bool = False,
                      timeout: float = 30.0) -> dict:
        """Compute the start of the next prompt now. `open_end`: the last
        message is the beginning of the next one (the question is appended)."""
        return await self._one({"op": "prefill", "session": session, "messages": messages,
                                "tools": tools, "open_end": open_end}, timeout)

    async def chat(self, session: str, messages: list, tools: list | None, *, max_tokens: int = 160,
                   temperature: float = 0.5, first_timeout: float = 4.0,
                   timeout: float = 20.0) -> AsyncIterator[dict]:
        """The answer's events: `delta` (text), then one `done`. EngineDown before the first event means nothing was said;
        cancelling the iterator cancels the generation."""
        rid = f"c{next(self._ids)}"
        q = await self._send({"op": "chat", "id": rid, "session": session, "messages": messages,
                              "tools": tools, "max_tokens": max_tokens, "temperature": temperature})
        first = True
        finished = False
        try:
            while True:
                try:
                    msg = await asyncio.wait_for(q.get(), first_timeout if first else timeout)
                except asyncio.TimeoutError as exc:
                    raise EngineDown("the engine's answer stalled") from exc
                ev = msg.get("ev")
                if ev == "error":
                    raise EngineDown(str(msg.get("error")))
                if ev == "progress":
                    continue         # a long prompt is moving: the clock starts again
                first = False
                yield msg
                if ev == "done":
                    finished = True
                    return
        finally:
            self._done(rid)
            if not finished:
                await self.cancel(rid)

    async def cancel(self, rid: str) -> None:
        try:
            if self._writer is not None and not self._writer.is_closing():
                self._writer.write(json.dumps({"op": "cancel", "id": rid}).encode() + b"\n")
        except Exception:
            pass

    async def drop(self, session: str) -> None:
        try:
            if self._writer is not None and not self._writer.is_closing():
                self._writer.write(json.dumps({"op": "drop", "session": session}).encode() + b"\n")
        except Exception:
            pass


_client: EngineClient | None = None


def client() -> EngineClient:
    """The daemon's one connection (made on first use)."""
    global _client
    if _client is None:
        _client = EngineClient(os.environ.get("DIVAN_VOICE_ENGINE", "").strip() or SOCKET)
    return _client


def set_client(c: EngineClient | None) -> None:
    """Tests point the daemon at an engine of their own."""
    global _client
    _client = c
