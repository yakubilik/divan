"""The call's answering model: Claude, one warm process for the whole call.

A call starts its own `claude` when it opens, on the sign-in a chat would use,
with nothing loaded (no settings, hooks, tools, MCP servers or CLAUDE.md: the
same as `naming.call`), and speaks stream-json to it both ways until it ends.
The conversation is the process's own, so a turn sends only what is new (the
caller's words, and the state of the computer when it changed) and the prompt
cache stays warm: measured on this computer, the first words of an answer come
in about 0.55 s this way (docs/TALK.md, "Answering").

The process starts when the call opens and is asked one throwaway question
then, while the greeting plays, so the caller's first question does not pay
for starting a program and writing the cache.

Turns are taken one at a time, and a turn is over only when its own answer
has come back: an answer that is late is interrupted and waited out (or the
process is stopped), so it can never be taken for the answer to the next
question, where a DO line would act on words it was not written for.

A turn can replace the one before it: the caller paused, was asked about,
and went on (`engine.py`, the hold). Each turn's message carries an id, and
the replaced one is cut out of the conversation (`rewind_conversation`, which
also takes whatever was written after it) before the whole of what was said
goes in as one message: the model never sees the half sentence on its own.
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
# An answer that has not come in this long is not coming in a phone call's
# time: the caller is told, and the call goes on. A whole answer takes 0.6 to
# 2 s; the first words about 0.55 s.
TIMEOUT_S = 10.0
# The first question, while the greeting plays, also waits for the program to
# start and the cache to be written: on a cold computer, more than ten seconds.
WARM_S = 45.0
# How long an interrupted answer is waited out before the process is stopped.
DRAIN_S = 3.0
# How long a process whose output has ended is given to exit by itself
# before it is stopped. Its exit comes in milliseconds when it is coming.
EXIT_S = 1.0
# A process that dies is started again, but not more often than this: one
# that dies on every start is not started all call long.
RESTART_EVERY_S = 60.0
# How long a rewind is waited for. One that does not come leaves the earlier
# message where it was, and the turn says it replaces it.
REWIND_S = 2.0
REPLACES = "NOTE: the caller was not done; this SAID is the whole of the previous one, which is void."


class Talker:
    def __init__(self, system: str, env: dict[str, str], model: str = MODEL):
        self.system, self.env, self.model = system, env, model
        self.proc: asyncio.subprocess.Process | None = None
        self.dir: str | None = None
        self.lock = asyncio.Lock()
        self.busy = False
        self.error: str | None = None        # why the last turn had no answer: timeout, limit, exited, error
        self.generation = 0                  # bumped on every start: a new process knows nothing of the call
        self.restarted_at = 0.0
        self.closed = False
        self._reader: asyncio.Task | None = None
        self._text = ""
        self._on_text = None
        self._done: asyncio.Future | None = None
        self._controls: dict[str, asyncio.Future] = {}
        self.last_key = None                 # the turn whose message is the conversation's last
        self.last_uuid: str | None = None
        self.rewinds = 0
        self.sent: list = []                 # keys of the turns written to this process
        self.on_limits = None                # called with each plan report the process sends

    async def start(self) -> None:
        cli = await tools.find_cli_async("claude")
        if not cli:
            raise RuntimeError("calls are answered by Claude Code, which is not installed on this computer")
        # An empty folder to run in: a project's CLAUDE.md is no part of a call.
        self.dir = self.dir or tempfile.mkdtemp(prefix="divan-talk-")
        proc = await asyncio.create_subprocess_exec(
            cli, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
            "--include-partial-messages", "--model", self.model, "--system-prompt", self.system,
            "--setting-sources", "", "--strict-mcp-config", "--tools", "", "--disable-slash-commands",
            "--no-session-persistence",
            # No thinking: a spoken answer that is thought about first is a silence.
            cwd=self.dir, env={**self.env, "MAX_THINKING_TOKENS": "0"},
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            limit=1 << 22)
        if self.closed:                      # the call ended while it was starting
            await self._stop(proc)
            return
        self.proc = proc
        self.generation += 1
        self.last_key, self.last_uuid, self.sent = None, None, []
        self._reader = asyncio.ensure_future(self._read(proc))

    async def switch(self, env: dict[str, str]) -> None:
        """Go on on another sign-in: the process is started again with `env`,
        and the next turn sends the state again (`generation`)."""
        async with self.lock:
            self.env = env
            await self._stop(self.proc)
            if not self.closed:
                await self.start()

    def alive(self) -> bool:
        """Running, and still heard. A process whose output has ended is
        gone, though its exit may not have been heard of yet: Python 3.11
        hears of it from a thread, some loop turns after the output ends,
        and a turn that took it for alive meanwhile wrote to nobody and
        waited out its whole time instead of starting it again."""
        return (self.proc is not None and self.proc.returncode is None
                and self._reader is not None and not self._reader.done())

    async def _revive(self) -> bool:
        """Start the process again: it died, and with it the conversation,
        which the turn's text brings back (`generation`). Called with the turn
        lock held, so that two turns finding it dead start one process, and
        not more often than RESTART_EVERY_S."""
        if self.closed or time.monotonic() - self.restarted_at < RESTART_EVERY_S:
            return False
        self.restarted_at = time.monotonic()
        log.warning("the call's answering model stopped; starting it again")
        await self._stop(self.proc)
        try:
            await self.start()
        except (OSError, RuntimeError) as exc:
            log.warning("could not start it again: %s", exc)
            return False
        return self.alive()

    async def _read(self, proc: asyncio.subprocess.Process) -> None:
        while True:
            try:
                raw = await proc.stdout.readline()
            except (ValueError, OSError):    # a line past the limit, or the pipe gone
                break
            if not raw:
                break
            try:
                ev = json.loads(raw)
            except ValueError:
                continue
            kind = ev.get("type")
            if kind == "control_response":
                r = ev.get("response") or {}
                fut = self._controls.pop(r.get("request_id"), None)
                if fut and not fut.done():
                    fut.set_result(r.get("response") or {} if r.get("subtype") == "success" else {})
                continue
            if kind == "stream_event":
                e = ev.get("event") or {}
                delta = e.get("delta") or {}
                if e.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
                    self._text += delta.get("text") or ""
                    if self._on_text:
                        self._on_text(self._text)
            elif kind == "rate_limit_event" and self.on_limits:
                from claude_agent_sdk._internal.message_parser import parse_message
                from ..providers.claude import ClaudeProvider
                try:
                    self.on_limits(ClaudeProvider._limits(parse_message(ev).rate_limit_info))
                except Exception as exc:
                    log.warning("could not read the plan report: %s", exc)
            elif kind == "result" and self._done and not self._done.done():
                if not ev.get("is_error") and ev.get("subtype") == "success":
                    self._done.set_result(str(ev.get("result") or self._text))
                else:
                    said = f'{ev.get("result") or ""} {ev.get("subtype") or ""}'.lower()
                    self.error = "limit" if "limit" in said else "error"
                    self._done.set_result(None)
        if self._done and not self._done.done():
            self.error = "exited"
            self._done.set_result(None)

    async def ask(self, text, on_text=None, timeout: float | None = None, key=None,
                  replaces=None) -> tuple[str | None, int | None]:
        """One turn: `on_text(so_far)` as the answer is written. Returns the
        answer, or None (and why, in `error`) when there is none, and the ms
        to its first words. `text` may be a function, called when the turn's
        time comes (after a process that died was started again); one that
        returns None drops the turn. `key` names the turn; `replaces`, the
        key of an earlier turn whose message this one takes the place of."""
        async with self.lock:
            if not self.alive() and not await self._revive():
                self.error = "exited"
                return None, None
            if callable(text):
                text = text()
            if text is None:                 # not wanted any more by the time it came to it
                self.error = "unwanted"
                return None, None
            if replaces is not None and replaces == self.last_key and self.last_uuid:
                # Only the conversation's last message is cut: anything after it would go too.
                if not await self._rewind(self.last_uuid):
                    text = REPLACES + "\n" + text
                self.last_key = self.last_uuid = None
            elif replaces is not None and replaces in self.sent:
                text = REPLACES + "\n" + text
            loop = asyncio.get_running_loop()
            self._text, self._done, self.busy, self.error = "", loop.create_future(), True, None
            t0, first = time.monotonic(), [None]

            def seen(so_far: str) -> None:
                if first[0] is None:
                    first[0] = int((time.monotonic() - t0) * 1000)
                if on_text:
                    on_text(so_far)
            self._on_text = seen
            try:
                mid = str(uuid.uuid4())
                self._write({"type": "user", "uuid": mid, "message": {"role": "user", "content": text}})
                self.last_key, self.last_uuid = key, mid
                if key is not None:
                    self.sent = (self.sent + [key])[-32:]
                try:
                    return await asyncio.wait_for(asyncio.shield(self._done), timeout or TIMEOUT_S), first[0]
                except asyncio.TimeoutError:
                    log.warning("the call's answering model did not answer in %.0f s", timeout or TIMEOUT_S)
                    self._on_text = None
                    self.interrupt()
                    try:
                        await asyncio.wait_for(asyncio.shield(self._done), DRAIN_S)
                    except asyncio.TimeoutError:
                        # Still writing: nothing it says later may be taken for the next turn's answer.
                        await self._stop(self.proc)
                    self.error = "timeout"
                    return None, first[0]
            finally:
                self._on_text, self.busy = None, False

    async def _rewind(self, mid: str) -> bool:
        """Cut the message `mid` and all after it out of the conversation."""
        rid = uuid.uuid4().hex
        fut = asyncio.get_running_loop().create_future()
        self._controls[rid] = fut
        self._write({"type": "control_request", "request_id": rid,
                     "request": {"subtype": "rewind_conversation", "target_message_uuid": mid,
                                 "interrupt_if_running": True}})
        try:
            res = await asyncio.wait_for(fut, REWIND_S)
        except asyncio.TimeoutError:
            res = None
        finally:
            self._controls.pop(rid, None)
        if res and res.get("rewound"):
            self.rewinds += 1
            return True
        log.warning("the replaced turn could not be taken out of the conversation (%s)",
                    (res or {}).get("reason") or "no answer")
        return False

    def interrupt(self) -> None:
        """Stop the answer being written: the caller has said something new."""
        if self.busy:
            self._write({"type": "control_request", "request_id": uuid.uuid4().hex,
                         "request": {"subtype": "interrupt"}})

    def _write(self, msg: dict) -> None:
        p = self.proc
        if p and p.stdin and not p.stdin.is_closing():
            p.stdin.write((json.dumps(msg, ensure_ascii=False) + "\n").encode())

    async def _stop(self, p: asyncio.subprocess.Process | None) -> None:
        reader, self._reader = self._reader, None
        if reader:
            reader.cancel()
        if p is self.proc:
            self.proc = None
        if p and p.returncode is None and reader and reader.done():
            # Its output has ended: it is exiting, and its exit is on the way.
            # Signalled now, it can be reaped before asyncio's watcher thread
            # sees it, which then logs it as a child process it does not know.
            try:
                await asyncio.wait_for(p.wait(), EXIT_S)
            except asyncio.TimeoutError:
                pass                         # still there: stopped below
        if p and p.returncode is None:
            p.terminate()
            try:
                await asyncio.wait_for(p.wait(), 5)
            except asyncio.TimeoutError:
                p.kill()
        if self._done and not self._done.done():
            self._done.set_result(None)

    async def close(self) -> None:
        self.closed = True
        await self._stop(self.proc)
        if self.dir:
            shutil.rmtree(self.dir, ignore_errors=True)
            self.dir = None
