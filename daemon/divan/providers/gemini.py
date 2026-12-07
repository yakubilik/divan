"""Gemini provider via `gemini --acp`: the Agent Client Protocol, JSON-RPC 2.0
over stdio, one process per chat. The same shape as Codex's app-server.

Read off @google/gemini-cli 0.72.1: the client asks `initialize`, then
`session/new` {cwd, mcpServers} -> {sessionId}, or `session/load` with a
sessionId, which streams the old conversation back as updates before it
answers. `session/prompt` {sessionId, prompt} answers {stopReason, usage} when
the turn has ended; meanwhile the agent sends `session/update` notifications
(text, thoughts, tool calls) and asks before a tool with the request
`session/request_permission`. `session/cancel` is a notification.

Not yet run against a signed-in Google account: the shapes are the CLI's own
code, the tests drive a scripted stand-in (tests/fake_gemini.py).
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import mimetypes
import os
import tempfile
import time
from pathlib import Path
from typing import Any

from ..errors import Err
from ..security import asked, destructive_reason, prints_secret, redact
from .. import accounts as acct, legacy, tools, widgets
from .base import Provider, ProviderConfig, TurnResult

log = logging.getLogger("rac.gemini")

# perm_mode -> the CLI's --approval-mode. Divan's own names, so the pickers
# label them as they do Claude's. Bypass keeps "default", so every command
# still comes to the daemon, which answers it itself unless it is on the
# destructive list — as Codex's bypass does. The CLI's own "yolo" would run
# that list unasked.
PERM_MODES: dict[str, str] = {"ask": "default", "accept-edits": "auto_edit",
                              "plan": "plan", "bypass": "default"}
# Only reached when `gemini models list` cannot be asked: the CLI's own
# router, which is also what it picks when nobody chose.
FALLBACK_MODELS = [{"id": "auto", "label": "Auto", "hint": "default"}]
_live_models: list[dict] | None = None

# A spent plan reaches the client as code 429 ("Rate limit exceeded. Try
# again later."): the CLI has already retried, and it says the same for a day's
# quota and a minute's. It is held as spent for an hour, or until midnight
# Pacific time, when Google's daily quotas come back, if that is sooner; one
# refused request an hour is the price of not knowing which it was.
QUOTA_HOLD_S = 3600


def _quota_resets(now: float) -> float:
    try:
        from datetime import datetime, timedelta
        from zoneinfo import ZoneInfo
        t = datetime.fromtimestamp(now, ZoneInfo("America/Los_Angeles"))
        midnight = (t.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)).timestamp()
    except Exception:
        midnight = now + QUOTA_HOLD_S
    return min(midnight, now + QUOTA_HOLD_S)


class GeminiError(RuntimeError):
    def __init__(self, error: dict):
        super().__init__(error.get("message") or "Gemini request failed")
        self.code = error.get("code")
        # -32000 is the protocol's "authentication required", the answer to a
        # session opened on a sign-in that is gone.
        self.auth_failed = self.code in (-32000, 401, 403)
        message = str(error.get("message") or "").lower()
        self.quota = self.code == 429 or "quota" in message or "resource_exhausted" in message


# The CLI's answer when it has no Google token it can use: it stops to ask for
# a sign-in code, on its input, which is the protocol's.
SIGNIN_WALL = b"authorize the application"
SIGNED_OUT = {"code": -32000, "message": "this Gemini account's Google sign-in is gone; sign it in again"}


def _auth_failed(error) -> bool:
    return bool(getattr(error, "auth_failed", False)) or (
        error.__cause__ is not None and _auth_failed(error.__cause__))


def _default_model() -> str:
    return FALLBACK_MODELS[0]["id"]


async def live_models(env: dict[str, str] | None = None, timeout: float = 20) -> list[dict] | None:
    """`gemini models list` in JSON: no model turn, and what a signed-in plan
    has (preview models) when `env` is a signed-in account's. None if the CLI
    is missing or slow."""
    global _live_models
    cli = await tools.find_cli_async("gemini")
    if not cli:
        return None
    proc = await asyncio.create_subprocess_exec(
        cli, "models", "list", "--output-format", "json",
        # A folder that is the same every time: the CLI files each one it runs in.
        cwd=tempfile.gettempdir(), env={**(env or os.environ), "NO_BROWSER": "true"},
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
        rows = json.loads(out.decode("utf-8", "replace") or "[]")
        models = [{"id": m["id"], "label": m.get("displayName") or m["id"],
                   "hint": "default" if m["id"] == "auto" else (m.get("description") or "")[:40]}
                  for m in rows if isinstance(m, dict) and isinstance(m.get("id"), str)]
        if models:
            _live_models = models
        return models or None
    except Exception as exc:
        log.warning("gemini models list failed: %s", exc)
        return None
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


def _text_of(content) -> str:
    """What a tool call's content says, as text: its output, and a file it
    changed by name."""
    out = []
    for c in content or []:
        if not isinstance(c, dict):
            continue
        if c.get("type") == "content":
            inner = c.get("content") or {}
            if inner.get("type") == "text" and inner.get("text"):
                out.append(str(inner["text"]))
        elif c.get("type") == "diff":
            out.append(f"{c.get('path') or 'a file'} changed")
    return "\n".join(out)


def _tool_of(u: dict) -> tuple[str, dict]:
    """A tool call as the clients draw Claude Code's: the CLI says what kind
    of tool it is and gives a title, which for a shell is the command."""
    kind, title = u.get("kind"), str(u.get("title") or "")
    path = next((loc.get("path") for loc in u.get("locations") or []
                 if isinstance(loc, dict) and loc.get("path")), None)
    if kind == "execute":
        return "Bash", {"command": title}
    if kind in ("edit", "delete", "move"):
        diff = next((c for c in u.get("content") or [] if isinstance(c, dict) and c.get("type") == "diff"), None)
        args = {"file_path": path or title}
        if diff:
            args["diff"] = (f"--- {diff.get('path')}\n-{diff.get('oldText') or ''}\n+{diff.get('newText') or ''}")[:3000]
        return "Edit", args
    if kind == "read":
        return "Read", {"file_path": path or title}
    if kind == "search":
        return "Grep", {"pattern": title}
    if kind == "fetch":
        return "WebFetch", {"url": title}
    return (title.split(" (", 1)[0] or "Tool")[:80], {"description": title}


def _answer(options: list, decision: str) -> dict:
    """The option the CLI offered that says what was decided, by its kind."""
    want = {"allow": ("allow_once", "allow_always"),
            "allow_session": ("allow_always", "allow_once")}.get(decision, ("reject_once", "reject_always"))
    for kind in want:
        for o in options or []:
            if isinstance(o, dict) and o.get("kind") == kind and o.get("optionId"):
                return {"outcome": {"outcome": "selected", "optionId": o["optionId"]}}
    return {"outcome": {"outcome": "cancelled"}}


class GeminiProvider(Provider):
    name = "gemini"

    def __init__(self, cfg: ProviderConfig, emit, approval):
        super().__init__(cfg, emit, approval)
        self._proc: asyncio.subprocess.Process | None = None
        self._reader: asyncio.Task | None = None
        self._stderr_reader: asyncio.Task | None = None
        self._stderr_tail = ""
        self._requests: set[asyncio.Task] = set()
        self._rid = 0
        self._pending: dict[int, asyncio.Future] = {}
        self._session_id: str | None = cfg.session_id
        # This provider opened the session, so its first prompt is where the
        # preamble goes: the protocol has no system prompt to put it in.
        self._fresh = False
        self._unasked: set[tuple[str, str]] = set()
        self._session_allow_cmds = False
        # Updates outside a turn are the history `session/load` replays.
        self._in_turn = False
        self._segment = 0
        self._seg_text: list[str] = []
        self._started: set[str] = set()
        self._finished: set[str] = set()

    @staticmethod
    def catalog() -> dict:
        # Bypass by default, the same as Claude and Codex. No effort levels:
        # the CLI has no setting for one.
        return {"models": list(_live_models or FALLBACK_MODELS), "efforts": [],
                "perm_modes": list(PERM_MODES.keys()), "default_perm_mode": "bypass"}

    # ── process / rpc ──────────────────────────────────────────────────────
    def _env(self) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTHROPIC"))}
        env.pop("GEMINI_CLI_HOME", None)
        env.update({k: v for k, v in self.cfg.account_env.items()
                    if not k.startswith(("CLAUDE", "ANTHROPIC"))})
        if self.cfg.account_home:
            env["GEMINI_CLI_HOME"] = self.cfg.account_home
        # The chat's folder is the person's choice, as it is for the other
        # tools; a sign-in that is gone fails instead of opening a browser.
        env.update({"GEMINI_CLI_TRUST_WORKSPACE": "true", "NO_BROWSER": "true"})
        if self.cfg.chat_id:
            env["DIVAN_CHAT_ID"] = self.cfg.chat_id
            env.update(legacy.chat_env(self.cfg.chat_id))
            env["TMPDIR"] = self.scratch_dir()
        env.update(self.cfg.extra_env or {})
        return env

    async def _ensure(self) -> None:
        if self._proc is not None and self._proc.returncode is None:
            return
        # DIVAN_GEMINI_CLI names another agent (the tests' scripted one).
        cli = os.environ.get("DIVAN_GEMINI_CLI") or await tools.find_cli_async("gemini")
        if not cli:
            raise Err("cli_missing", "the gemini CLI is not installed")
        env = self._env()
        folder = Path(env.get("GEMINI_CLI_HOME") or Path.home()) / ".gemini"
        auth = (acct._read_json(folder / "settings.json").get("security") or {}).get("auth") or {}
        if (isinstance(auth, dict) and auth.get("selectedType") == acct.GOOGLE_LOGIN
                and not acct._read_json(folder / "oauth_creds.json").get("refresh_token")):
            # Started like this, the CLI would read the first request as that code.
            raise GeminiError(SIGNED_OUT)
        self._unasked = set(await self.attach_agent())
        # Not the widgets: the protocol shows a tool's title and never its
        # arguments, and a card is drawn from its arguments.
        servers = [{"name": name, "command": srv["command"], "args": list(srv.get("args") or []),
                    "env": [{"name": k, "value": str(v)} for k, v in (srv.get("env") or {}).items()]}
                   for name, srv in self.cfg.mcp_servers.items() if name != widgets.SERVER]
        argv = [cli, "--acp", "--approval-mode", PERM_MODES.get(self.cfg.perm_mode, "default")]
        if self.cfg.model:
            argv += ["-m", self.cfg.model]
        if self.cfg.chat_id:
            # The CLI's file tools see only the workspace. The chat's own
            # TMPDIR is where it puts a file to show the person (preamble), and
            # where a move from another tool leaves that tool's transcript
            # (`session.handoff_note`).
            argv += ["--include-directories", self.scratch_dir()]
        self._proc = await asyncio.create_subprocess_exec(
            *argv, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, env=env, cwd=self.cfg.cwd,
            # A resumed session's history arrives as updates of any size.
            limit=32 * 1024 * 1024)
        self._stderr_tail = ""
        self._stderr_reader = asyncio.create_task(self._read_stderr())
        self._reader = asyncio.create_task(self._read_loop())
        await self._call("initialize", {"protocolVersion": 1, "clientCapabilities": {}})
        base = {"cwd": self.cfg.cwd, "mcpServers": servers}
        if self._session_id:
            try:
                await self._call("session/load", {"sessionId": self._session_id, **base}, timeout=180)
                log.info("gemini resumed session %s", self._session_id)
                return
            except Exception as exc:
                # A new session here would silently forget the visible chat.
                raise RuntimeError("Gemini could not resume this chat; its history was preserved. "
                                   "Retry, or explicitly start a new chat. " + redact(str(exc))) from exc
        r = await self._call("session/new", base, timeout=180)
        self._session_id = r["sessionId"]
        self._fresh = True
        log.info("gemini started session %s cwd=%s model=%s", self._session_id, self.cfg.cwd, self.cfg.model)

    async def _read_stderr(self) -> None:
        assert self._proc and self._proc.stderr
        while chunk := await self._proc.stderr.read(4096):
            self._stderr_tail = (self._stderr_tail + chunk.decode(errors="replace"))[-8192:]

    def _error_detail(self, message: str) -> str:
        detail = redact(self._stderr_tail).strip()[-2000:]
        return redact(message) + (f"\nGemini diagnostic: {detail}" if detail else "")

    async def _send(self, msg: dict) -> None:
        assert self._proc and self._proc.stdin
        self._proc.stdin.write((json.dumps({"jsonrpc": "2.0", **msg}) + "\n").encode())
        await self._proc.stdin.drain()

    async def _call(self, method: str, params: dict, timeout: float | None = 60) -> Any:
        self._rid += 1
        rid = self._rid
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        try:
            await self._send({"id": rid, "method": method, "params": params})
            if method == "session/prompt":
                self.submitted_delivery_id = self.delivery_id
            return await asyncio.wait_for(fut, timeout=timeout)
        except asyncio.TimeoutError:
            raise RuntimeError(f"Gemini {method} timed out after {timeout:g}s") from None
        finally:
            self._pending.pop(rid, None)

    async def _read_loop(self) -> None:
        assert self._proc and self._proc.stdout
        error: str | Exception = "gemini exited"
        try:
            while line := await self._proc.stdout.readline():
                try:
                    m = json.loads(line)
                except json.JSONDecodeError:
                    if SIGNIN_WALL in line:
                        # A token Google no longer takes: the CLI would wait
                        # there for minutes, on a code nobody can type.
                        error = GeminiError(SIGNED_OUT)
                        break
                    continue
                try:
                    await self._handle(m)
                except Exception:
                    log.exception("gemini message handling failed")
        except Exception as exc:
            error = f"Gemini response reader failed: {redact(str(exc))}"
            log.warning("%s", error)
        finally:
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(error if isinstance(error, Exception) else RuntimeError(error))

    async def _handle(self, m: dict) -> None:
        if "id" in m and "method" not in m:
            fut = self._pending.get(m["id"])
            if fut and not fut.done():
                if "error" in m:
                    fut.set_exception(GeminiError(m["error"] or {}))
                else:
                    fut.set_result(m.get("result"))
            return
        method, params = m.get("method", ""), m.get("params") or {}
        if "id" in m:
            task = asyncio.create_task(self._server_request(m["id"], method, params))
            self._requests.add(task)
            task.add_done_callback(self._requests.discard)
            return
        if method == "session/update" and self._in_turn:
            await self._update(params.get("update") or {})

    # ── approvals ──────────────────────────────────────────────────────────
    async def _server_request(self, rid: Any, method: str, params: dict) -> None:
        if method != "session/request_permission":
            # No file system or terminal was offered in `initialize`.
            await self._send({"id": rid, "error": {"code": -32601,
                              "message": "Divan does not support this Gemini request: " + method}})
            return
        try:
            decision = await self._decide(params.get("toolCall") or {})
        except Exception as exc:
            log.warning("approval handling failed: %s", exc)
            decision = "deny"
        await self._send({"id": rid, "result": _answer(params.get("options") or [], decision)})

    async def _decide(self, call: dict) -> str:
        bypass = self.cfg.perm_mode == "bypass"
        mcp = ((call.get("_meta") or {}).get("gemini-cli") or {}).get("mcp") or {}
        if mcp:
            server, tool = mcp.get("server_name"), mcp.get("tool_name")
            if bypass or (server, tool) in self._unasked:
                return "allow"
            return await self.approval(f"mcp__{server}__{tool}", {"description": call.get("title")}, None)
        if call.get("kind") == "execute":
            cmd = str(call.get("title") or "")
            hazard = destructive_reason(cmd, self.cfg.cwd, None, self.scratch_dir())
            reason = asked(hazard, self.cfg.ask_for)
            if bypass and not self.cfg.bypass_asks:
                reason = None
            # Bypass answers everything itself except the destructive list,
            # which goes to the phone in every mode.
            if prints_secret(cmd):
                return "deny"       # a printed key is at the provider already
            if reason is None and (bypass or self._session_allow_cmds):
                return "allow"
            decision = await self.approve("Bash", {"command": cmd, "cwd": self.cfg.cwd}, reason, hazard)
            if decision == "allow_session" and reason is None:
                self._session_allow_cmds = True
            return decision
        if bypass:
            return "allow"
        tool, args = _tool_of(call)
        return await self.approval(tool, args, None)

    # ── updates → events ───────────────────────────────────────────────────
    async def _flush(self) -> None:
        text = "".join(self._seg_text).strip()
        if text:
            await self.emit("message.assistant", {"segment": self._segment, "text": redact(text)}, True)
        self._segment += 1
        self._seg_text = []

    async def _update(self, u: dict) -> None:
        kind = u.get("sessionUpdate")
        text = (u.get("content") or {}).get("text") if isinstance(u.get("content"), dict) else None
        if kind == "agent_message_chunk" and text:
            if text.startswith("[MODE_UPDATE]"):
                return          # the CLI telling itself its approval mode changed
            if (u.get("_meta") or {}).get("reset"):
                self._seg_text = []     # a retried answer starts again
            self._seg_text.append(text)
            await self.emit("text.delta", {"segment": self._segment, "text": text}, False)
        elif kind == "agent_thought_chunk" and text:
            await self.emit("thinking.delta", {"text": text}, False)
        elif kind in ("tool_call", "tool_call_update"):
            tid = str(u.get("toolCallId") or "")
            if tid and tid not in self._started and (kind == "tool_call" or u.get("title")):
                self._started.add(tid)
                await self._flush()
                tool, args = _tool_of(u)
                await self.emit("tool.use", {"id": tid, "tool": tool, "input": args}, True)
            if tid in self._started and tid not in self._finished and u.get("status") in ("completed", "failed"):
                self._finished.add(tid)
                await self.emit("tool.result", {"id": tid, "output": redact(_text_of(u.get("content")))[:4000],
                                                "is_error": u.get("status") == "failed"}, True)

    # ── Provider API ───────────────────────────────────────────────────────
    async def run(self, prompt: str, attachments: list[dict] | None = None) -> TurnResult:
        started = time.monotonic()
        try:
            await self._ensure()
        except Exception as exc:
            await self.close()
            return TurnResult(self._session_id, None, None, None, None, True,
                              self._error_detail(f"gemini could not start: {exc}"), auth_failed=_auth_failed(exc))
        if self.stop_event is not None and self.stop_event.is_set():
            return TurnResult(self._session_id, None, None, None, None, stop_reason="interrupted")
        instructions = "\n\n".join(p for p in (self.cfg.preamble, self.cfg.agent_prompt) if p)
        text = f"{instructions}\n\n---\n\n{prompt}" if self._fresh and instructions else prompt
        blocks: list[dict] = [{"type": "text", "text": text}]
        for a in attachments or []:
            if not a.get("path"):
                continue
            path = Path(a["path"]).expanduser().resolve()
            if not path.is_file():
                raise ValueError("An attachment is no longer available.")
            if a.get("kind") == "image":
                blocks.append({"type": "image", "mimeType": mimetypes.guess_type(path.name)[0] or "image/png",
                               "data": base64.b64encode(path.read_bytes()).decode()})
            else:
                line = f"Attachment [{a.get('kind') or 'file'}]: {path}"
                if a.get("transcript"):
                    line += "\nTranscript: " + a["transcript"]
                blocks.append({"type": "text", "text": line})
        self._segment, self._seg_text = 0, []
        self._started, self._finished = set(), set()
        self._in_turn = True
        try:
            r = await self._call("session/prompt", {"sessionId": self._session_id, "prompt": blocks}, timeout=None)
            self._fresh = False
        except Exception as exc:
            return await self._failed(exc, started)
        finally:
            self._in_turn = False
        await self._flush()
        usage = (r or {}).get("usage") or {}
        stop = (r or {}).get("stopReason")
        return TurnResult(session_id=self._session_id, cost_usd=None,
                          usage={"input_tokens": usage.get("inputTokens"), "output_tokens": usage.get("outputTokens"),
                                 "total_tokens": usage.get("totalTokens")} if usage else None,
                          duration_ms=int((time.monotonic() - started) * 1000), num_turns=None,
                          stop_reason="interrupted" if stop == "cancelled" else stop)

    async def _failed(self, exc: Exception, started: float) -> TurnResult:
        await self._flush()
        message = str(exc)
        if getattr(exc, "quota", False):
            # Filed as the sign-in's plan running out, so the pool moves this
            # chat and the others on it; and said in the words the session
            # reads a plan limit by (LIMIT_BLIP_RE).
            now = time.time()
            await self.emit("limits", {"window": "daily", "status": "rejected", "utilization": 1.0,
                                       "resets_at": _quota_resets(now)}, False)
            message = f"Gemini usage limit reached: {message}"
        return TurnResult(self._session_id, None, None, int((time.monotonic() - started) * 1000), None, True,
                          self._error_detail(message), auth_failed=_auth_failed(exc))

    async def interrupt(self) -> None:
        if self._proc is None or self._proc.returncode is not None or not self._session_id:
            return
        try:
            await self._send({"method": "session/cancel", "params": {"sessionId": self._session_id}})
        except Exception as exc:
            log.warning("gemini interrupt failed: %s", exc)

    async def close(self) -> None:
        requests = list(self._requests)
        for task in requests:
            task.cancel()
        if requests:
            await asyncio.gather(*requests, return_exceptions=True)
        self._requests.clear()
        if self._reader:
            self._reader.cancel()
            await asyncio.gather(self._reader, return_exceptions=True)
            self._reader = None
        if self._proc and self._proc.returncode is None:
            try:
                self._proc.terminate()
                await asyncio.wait_for(self._proc.wait(), timeout=5)
            except Exception:
                try:
                    self._proc.kill()
                    await self._proc.wait()
                except Exception:
                    pass
        self._proc = None
        if self._stderr_reader:
            self._stderr_reader.cancel()
            await asyncio.gather(self._stderr_reader, return_exceptions=True)
            self._stderr_reader = None
