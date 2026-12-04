"""The call's answering model: Claude, one warm process for the whole call.

A call starts its own `claude` when it opens, on the computer's own sign-in,
with nothing loaded (no settings, hooks, tools, MCP servers or CLAUDE.md: the
same as `naming.call`), and speaks stream-json to it both ways until it ends.
The conversation is the process's own, so a turn sends only what is new (the
caller's words, and the state of the computer when it changed) and the prompt
cache stays warm: measured on this computer, the first words of an answer come
in about 0.55 s this way (docs/TALK.md, "Answering").

The process starts when the call opens and is asked one throwaway question
then, while the greeting plays, so the caller's first question does not pay
for starting a program and writing the cache.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import tempfile
import time
import uuid

from .. import tools

log = logging.getLogger("divan.talk.talker")

# Haiku unless Sonnet answers within about 300 ms of it (owner, 4 Dec 2026):
# measured, Sonnet came first (docs/TALK.md), so it is Sonnet.
MODEL = os.environ.get("DIVAN_TALK_MODEL", "sonnet")
TIMEOUT_S = 60


class Talker:
    def __init__(self, system: str, env: dict[str, str], model: str = MODEL):
        self.system, self.env, self.model = system, env, model
        self.proc: asyncio.subprocess.Process | None = None
        self.dir: str | None = None
        self.lock = asyncio.Lock()
        self.busy = False
        self._reader: asyncio.Task | None = None
        self._text = ""
        self._on_text = None
        self._done: asyncio.Future | None = None

    async def start(self) -> None:
        cli = tools.find_cli("claude")
        if not cli:
            raise RuntimeError("calls are answered by Claude Code, which is not installed on this computer")
        # An empty folder to run in: a project's CLAUDE.md is no part of a call.
        self.dir = tempfile.mkdtemp(prefix="divan-talk-")
        self.proc = await asyncio.create_subprocess_exec(
            cli, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
            "--include-partial-messages", "--model", self.model, "--system-prompt", self.system,
            "--setting-sources", "", "--strict-mcp-config", "--tools", "", "--disable-slash-commands",
            "--no-session-persistence",
            # No thinking: a spoken answer that is thought about first is a silence.
            cwd=self.dir, env={**self.env, "MAX_THINKING_TOKENS": "0"},
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            limit=1 << 22)
        self._reader = asyncio.ensure_future(self._read())

    async def _read(self) -> None:
        while True:
            raw = await self.proc.stdout.readline()
            if not raw:
                break
            try:
                ev = json.loads(raw)
            except ValueError:
                continue
            kind = ev.get("type")
            if kind == "stream_event":
                e = ev.get("event") or {}
                delta = e.get("delta") or {}
                if e.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
                    self._text += delta.get("text") or ""
                    if self._on_text:
                        self._on_text(self._text)
            elif kind == "result" and self._done and not self._done.done():
                ok = not ev.get("is_error") and ev.get("subtype") == "success"
                self._done.set_result(str(ev.get("result") or self._text) if ok else None)
        if self._done and not self._done.done():
            self._done.set_result(None)

    async def ask(self, text: str, on_text=None) -> tuple[str | None, int | None]:
        """One turn: `on_text(so_far)` as the answer is written. Returns the
        answer (None when it failed or was interrupted) and the ms to its
        first words. Turns are taken one at a time, in order."""
        async with self.lock:
            if not self.proc or self.proc.returncode is not None:
                return None, None
            loop = asyncio.get_running_loop()
            self._text, self._done, self.busy = "", loop.create_future(), True
            t0, first = time.monotonic(), [None]

            def seen(so_far: str) -> None:
                if first[0] is None:
                    first[0] = int((time.monotonic() - t0) * 1000)
                if on_text:
                    on_text(so_far)
            self._on_text = seen
            try:
                self._write({"type": "user", "message": {"role": "user", "content": text}})
                return await asyncio.wait_for(self._done, TIMEOUT_S), first[0]
            except (asyncio.TimeoutError, OSError, ConnectionError):
                log.warning("the call's answering model did not answer")
                return None, first[0]
            finally:
                self._on_text, self.busy = None, False

    def interrupt(self) -> None:
        """Stop the answer being written: the caller has said something new."""
        if self.busy:
            self._write({"type": "control_request", "request_id": uuid.uuid4().hex,
                         "request": {"subtype": "interrupt"}})

    def _write(self, msg: dict) -> None:
        if self.proc and self.proc.stdin and not self.proc.stdin.is_closing():
            self.proc.stdin.write((json.dumps(msg, ensure_ascii=False) + "\n").encode())

    async def close(self) -> None:
        p, self.proc = self.proc, None
        if self._reader:
            self._reader.cancel()
        if p and p.returncode is None:
            p.terminate()
            try:
                await asyncio.wait_for(p.wait(), 5)
            except asyncio.TimeoutError:
                p.kill()
        if self.dir:
            shutil.rmtree(self.dir, ignore_errors=True)
