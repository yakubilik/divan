"""Codex provider via `codex app-server` (JSON-RPC-ish over stdio, one process per chat).

Verified against codex-cli 0.117: requests are {"id","method","params"}, responses
{"id","result"|"error"}, notifications {"method","params"}, and server→client
requests (approvals) carry an "id" we answer with {"id","result"}.
"""
from __future__ import annotations

import asyncio
from datetime import datetime
import json
import logging
import math
import os
import re
import shlex
import shutil
import signal
import time
import tomllib
from pathlib import Path
from typing import Any

from ..accounts import USAGE_LIMIT_RE
from ..errors import Err
from ..security import asked, destructive_reason, prints_secret, redact
from .. import held, hermes, legacy, tools, structured_approval, widgets
from .. import attachments as attachmod
from .base import QUOTA_HOLD_S, Provider, ProviderConfig, TurnResult
from .settings import model_effort
from .strength import version

log = logging.getLogger("rac.codex")


def _auth_failed(error) -> bool:
    """Only a structured authentication refusal triggers account recovery."""
    if isinstance(error, BaseException):
        return bool(getattr(error, "auth_failed", False)) or (
            error.__cause__ is not None and _auth_failed(error.__cause__))
    if not isinstance(error, dict):
        return False
    info = error.get("codexErrorInfo")
    if info == "unauthorized" or error.get("code") in (401, "unauthorized"):
        return True
    data = error.get("data")
    if isinstance(data, dict) and _auth_failed(data):
        return True
    return isinstance(info, dict) and any(
        isinstance(v, dict) and v.get("httpStatusCode") == 401 for v in info.values())


def _extract_reset_at(obj: object, *, now: float | None = None) -> float | None:
    if not isinstance(obj, dict):
        return None
    ts_now = time.time() if now is None else now
    for key in ("resetsAt", "resets_at", "resetAt", "reset_at"):
        val = obj.get(key)
        if isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val) and val > 0:
            ts = float(val) / 1000.0 if val > 10_000_000_000 else float(val)
            if ts > ts_now:
                return ts
        elif isinstance(val, str) and val.strip():
            raw = val.strip()
            try:
                num = float(raw)
                if math.isfinite(num) and num > 0:
                    ts = num / 1000.0 if num > 10_000_000_000 else num
                    if ts > ts_now:
                        return ts
            except ValueError:
                pass
            try:
                ts = datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
                if ts > ts_now:
                    return ts
            except ValueError:
                pass
    for key in ("resetsInSeconds", "resets_in_seconds", "retryAfterSeconds", "retry_after_seconds", "retry_after"):
        val = obj.get(key)
        if isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val) and val > 0:
            return ts_now + float(val)
    return None


def _quota_exceeded(error, *, now: float | None = None) -> tuple[bool, float | None]:
    """Whether `error` is a Codex plan/usage limit refusal, and any reset timestamp it carries."""
    if isinstance(error, BaseException):
        if getattr(error, "quota", False) or getattr(error, "usage_limited", False):
            return True, getattr(error, "resets_at", None)
        if error.__cause__ is not None:
            return _quota_exceeded(error.__cause__, now=now)
        return bool(USAGE_LIMIT_RE.search(str(error))), None
    if not isinstance(error, dict):
        return False, None
    info = error.get("codexErrorInfo")
    resets = _extract_reset_at(error, now=now)
    hit = False
    if info == "usageLimitExceeded":
        hit = True
    elif isinstance(info, dict) and "usageLimitExceeded" in info:
        hit = True
        resets = resets or _extract_reset_at(info.get("usageLimitExceeded"), now=now) or _extract_reset_at(info, now=now)
    data = error.get("data")
    if isinstance(data, dict):
        sub_hit, sub_reset = _quota_exceeded(data, now=now)
        hit = hit or sub_hit
        resets = resets or sub_reset
    if not hit and USAGE_LIMIT_RE.search(str(error.get("message") or "")):
        hit = True
    return hit, resets if hit else None


def _usage_limited(error) -> bool:
    """Whether Codex refused for the plan's usage limit."""
    return _quota_exceeded(error)[0]


async def _review_turn(argv: list[str], cwd: str, env: dict[str, str], fork: dict,
                       turn: dict) -> list[dict] | None:
    """One turn of a review on its own `codex app-server`: the thread forked
    with `fork`, asked `turn`, and every item that completed in it; None when
    it could not start, was refused or ran out of time. In a process group of
    its own, which goes when the review does, cancelled included: `codex` is
    a wrapper whose child would outlive a kill of the wrapper, and a review
    left running past a daemon restart would go on writing Hermes's memory
    with nobody to say so."""
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv, cwd=cwd, env=env, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            start_new_session=True, limit=32 * 1024 * 1024)
    except OSError as exc:
        log.warning("hermes review: could not start %s: %s", argv[0], exc)
        return None
    assert proc.stdin and proc.stdout
    items: list[dict] = []

    async def send(msg: dict) -> None:
        proc.stdin.write((json.dumps(msg) + "\n").encode())
        await proc.stdin.drain()

    async def until(done) -> dict:
        while True:
            line = await proc.stdout.readline()
            if not line:
                raise EOFError("codex app-server exited")
            try:
                m = json.loads(line)
            except ValueError:
                continue
            if not isinstance(m, dict):
                continue
            if "id" in m and "method" in m:
                # Nobody is there to answer a question in a review.
                await send({"id": m["id"], "error": {"code": -32000, "message": "A review asks nobody."}})
                continue
            if m.get("method") == "item/completed" and isinstance((m.get("params") or {}).get("item"), dict):
                items.append(m["params"]["item"])
            if done(m):
                return m

    async def call(rid: int, method: str, params: dict) -> dict:
        await send({"id": rid, "method": method, "params": params})
        r = await until(lambda m: m.get("id") == rid and "method" not in m)
        if "error" in r:
            raise CodexError(r["error"] if isinstance(r["error"], dict) else {"message": str(r["error"])})
        return r.get("result") or {}

    async def talk() -> None:
        await call(1, "initialize", {"clientInfo": {"name": "divan", "version": "0.1.0"}})
        await send({"method": "initialized"})
        thread = (await call(2, "thread/fork", fork)).get("thread") or {}
        await call(3, "turn/start", {"threadId": thread.get("id"), **turn})
        await until(lambda m: m.get("method") == "turn/completed")

    try:
        await asyncio.wait_for(talk(), hermes.REVIEW_TIMEOUT_S)
        return items
    except asyncio.TimeoutError:
        log.warning("hermes review ran out of time")
        return None
    except (EOFError, CodexError, OSError) as exc:
        log.warning("hermes review: %s", redact(str(exc)))
        return None
    finally:
        proc.stdin.close()
        if proc.returncode is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        await proc.wait()
        transport = getattr(proc, "_transport", None)
        if transport is not None:
            transport.close()


class CodexError(RuntimeError):
    def __init__(self, error: dict):
        super().__init__(error.get("message") or "Codex request failed")
        self.auth_failed = _auth_failed(error)
        self.quota, self.resets_at = _quota_exceeded(error)
        self.usage_limited = self.quota


# Codex's rate-limit windows by their length in minutes, as the windows Divan
# knows; one of another length is named by its place in the report.
CODEX_WINDOWS = {300: "five_hour", 10080: "seven_day"}

EFFORTS = ["low", "medium", "high", "xhigh"]
# perm_mode -> (approvalPolicy, sandbox)
PERM_MODES: dict[str, tuple[str, str]] = {
    "suggest":   ("untrusted",  "read-only"),
    "auto-edit": ("on-request", "workspace-write"),
    "full-auto": ("on-failure", "workspace-write"),
    # bypass: sandbox off, but keep "untrusted" so every command still passes
    # through the daemon, which auto-accepts everything except the destructive list.
    "bypass":    ("untrusted",  "danger-full-access"),
}
# Bundled Codex desktop-app plugins enabled in ~/.codex/config.toml: in Divan
# they emit desktop directives, raise per-app MCP elicitations, grab the
# person's browser window and add ~37K tokens of tool text per turn.
DISABLED_PLUGINS = (
    "browser@openai-bundled",
    "computer-use@openai-bundled",
    "unified-computer-use@openai-bundled",
    "codex-app-tools@openai-bundled",
    "visualize@openai-bundled",
)
# Codex splits `-c` override keys on dots literally without stripping quotes,
# so the plugin ids go unquoted (`plugins.browser@openai-bundled.enabled=false`).
PLUGIN_OVERRIDES = tuple(a for p in DISABLED_PLUGINS for a in ("-c", f"plugins.{p}.enabled=false"))
BYPASS_LINE = (
    "Approvals are handled by Divan, which auto-approves commands and edits here "
    "and asks the person itself only for destructive ones: reversible work they "
    "asked for never needs a second go, so run the commands and finish the work "
    "instead of asking to proceed."
)
# Only reached when `codex` cannot be asked (missing, or too slow to answer):
# live_models is the real list. Two models, because a fallback that guesses at
# the whole lineup is a list of names that may not exist any more.
FALLBACK_MODELS = [
    {"id": "gpt-6.1-sol", "label": "GPT-6.1-Sol", "hint": "default"},
    {"id": "gpt-6-luna", "label": "GPT-6-Luna", "hint": "fast"},
]
_live_models: list[dict] | None = None
# Codex's families, strongest first, for the pickers (`strength.py`). model/list
# says which is the default but not how they compare; its own descriptions do:
# Astra "most capable", Sol the "go-to", Terra "efficient", Luna "fast and
# affordable" (codex-cli 0.172). An id is `gpt-<version>-<family>`.
FAMILIES = ("astra", "sol", "terra", "luna")
_ID = re.compile(r"gpt-(\d+(?:\.\d+)*)-([a-z]+)")
_CUA_APP_PERMISSION = re.compile(r'Allow Computer Use to use "[^"\r\n]+"\?')


def _computer_use_app_permission(request: dict) -> bool:
    """Computer Use's per-app consent (`Allow Computer Use to use "<App>"?` on
    `cua_repl`) is an app-access permission rather than user input: bypass
    grants it, while real forms, URLs and other servers still ask."""
    schema = request.get("requestedSchema")
    return (request.get("kind") == "mcp_elicitation"
            and request.get("mode") == "form"
            and request.get("url") is None
            and request.get("serverName") == "cua_repl"
            and isinstance(request.get("message"), str)
            and _CUA_APP_PERMISSION.fullmatch(request["message"]) is not None
            and isinstance(schema, dict)
            and schema.get("type") == "object"
            and schema.get("properties") == {}
            and not schema.get("required"))


def _default_model() -> str:
    try:
        cfg = tomllib.loads((Path.home() / ".codex" / "config.toml").read_text())
        return str(cfg.get("model") or FALLBACK_MODELS[0]["id"])
    except Exception:
        return FALLBACK_MODELS[0]["id"]


async def live_models(timeout: float = 12) -> list[dict] | None:
    """Ask `codex app-server` for model/list. Returns None if codex is missing or slow."""
    global _live_models
    cli = await tools.find_cli_async("codex")
    if not cli:
        return None
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTHROPIC"))}
    env.pop("CODEX_HOME", None)
    proc = await asyncio.create_subprocess_exec(
        cli, "app-server", *PLUGIN_OVERRIDES,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, env=env)
    assert proc.stdin and proc.stdout

    async def go() -> list[dict] | None:
        proc.stdin.write((json.dumps({"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "divan", "version": "0.1.0"}}}) + "\n").encode())
        proc.stdin.write((json.dumps({"id": 2, "method": "model/list", "params": {}}) + "\n").encode())
        await proc.stdin.drain()
        while True:
            line = await proc.stdout.readline()
            if not line:
                return None
            try:
                m = json.loads(line)
            except json.JSONDecodeError:
                continue
            if m.get("id") == 2:
                out = []
                for md in (m.get("result") or {}).get("data") or []:
                    if md.get("hidden"):
                        continue
                    out.append({"id": md["id"], "label": md.get("displayName") or md["id"],
                                "hint": ("default · " if md.get("isDefault") else "") + (md.get("description") or "")[:40],
                                "efforts": [e["reasoningEffort"] for e in md.get("supportedReasoningEfforts") or []],
                                "default_effort": md.get("defaultReasoningEffort")})
                return out or None
    try:
        models = await asyncio.wait_for(go(), timeout=timeout)
        if models:
            _live_models = models
        return models
    except Exception as exc:
        log.warning("codex model/list failed: %s", exc)
        return None
    finally:
        await stop_process(proc)


async def stop_process(proc) -> None:
    """Reap even a helper that ignores termination, including cancellation."""
    if proc.returncode is None:
        try:
            proc.terminate()
            await asyncio.wait_for(proc.wait(), timeout=5)
        except (ProcessLookupError, asyncio.TimeoutError):
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
    await proc.wait()


class CodexProvider(Provider):
    name = "codex"

    def __init__(self, cfg: ProviderConfig, emit, approval):
        super().__init__(cfg, emit, approval)
        self._proc: asyncio.subprocess.Process | None = None
        self._held_key: str | None = None
        self._reader: asyncio.Task | None = None
        self._stderr_reader: asyncio.Task | None = None
        self._stderr_tail = ""
        self._requests: set[asyncio.Task] = set()
        self._rid = 0
        self._pending: dict[int | str, asyncio.Future] = {}
        self._thread_id: str | None = cfg.session_id
        self._turn_id: str | None = None
        self._turn_done: asyncio.Event | None = None
        self._turn_result: dict | None = None
        self._turn_error: str | None = None
        self._turn_auth_failed = False
        self._turn_usage_limited = False
        self._turn_resets_at: float | None = None
        # The windows of Codex's last rate-limit report (`_note_rate_limits`),
        # for when a turn is refused for the plan's usage.
        self._rate_windows: dict[str, dict] = {}
        self._usage: dict | None = None
        self._session_allow_cmds = False
        # per-turn streaming state
        self._segment = 0
        self._seg_text: list[str] = []
        self._streamed = 0
        self._started_items: set[str] = set()
        self._file_changes: dict[str, dict] = {}
        self._attached_turn = False
        self._attached_at = 0.0
        # A turn carried over a restart: a tool that finishes in it without
        # having started in this process started under the daemon before, which
        # already drew its card. Drawing it again on completion showed every
        # such command twice (7 Nov 2026).
        self._carried = False

    @staticmethod
    def catalog() -> dict:
        models = list(_live_models or FALLBACK_MODELS)
        if not _live_models:
            d = _default_model()
            if not any(m["id"] == d for m in models):
                models.insert(0, {"id": d, "label": d, "hint": "from config.toml"})
        # Bypass by default, the same as Claude: a chat opened from a phone is
        # meant to run on its own, and the picker is there for the exceptions.
        return {"models": models, "efforts": EFFORTS, "perm_modes": list(PERM_MODES.keys()),
                "default_perm_mode": "bypass"}

    @staticmethod
    def strength(model: dict) -> tuple | None:
        hit = _ID.fullmatch(str(model.get("id")))
        if not hit or hit[2] not in FAMILIES:
            return None
        return FAMILIES.index(hit[2]), version(hit[1])

    # ── process / rpc ──────────────────────────────────────────────────────
    def _env(self) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTHROPIC"))}
        env.pop("CODEX_HOME", None)
        env.update({k: v for k, v in self.cfg.account_env.items()
                    if not k.startswith(("CLAUDE", "ANTHROPIC"))})
        if self.cfg.account_home:
            env["CODEX_HOME"] = self.cfg.account_home
        if self.cfg.chat_id:
            env["DIVAN_CHAT_ID"] = self.cfg.chat_id
            env.update(legacy.chat_env(self.cfg.chat_id))
            # its own scratch folder: mktemp, tempfile and the tools land there, not in /tmp
            env["TMPDIR"] = self.scratch_dir()
        env.update(self.cfg.extra_env or {})
        return env

    def _own_servers(self) -> set[str]:
        """The MCP servers the person's Codex config and the folder's give a
        session, by name."""
        # The home the review's own process gets (`_env`), not the daemon's.
        home = Path(self._env().get("CODEX_HOME") or Path.home() / ".codex")
        names: set[str] = set()
        for f in (home / "config.toml", Path(self.cfg.cwd) / ".codex" / "config.toml"):
            try:
                servers = tomllib.loads(f.read_text(encoding="utf-8")).get("mcp_servers")
            except (OSError, ValueError):
                continue
            if isinstance(servers, dict):
                names |= {str(n) for n in servers}
        return names

    async def review(self, prompt: str, server: dict) -> list[dict] | None:
        """The chat's thread forked and not saved (`thread/fork`, ephemeral),
        asked `prompt` once with `server` beside it, in a read-only sandbox
        that asks nothing: what Hermes's review fork is, on Codex. Codex keeps
        its own shell; the sandbox is what keeps it from writing anywhere but
        through Hermes's tools. Its own `codex app-server`, told what the chat
        is told (`_developer_instructions`) over stdin as the chat's is: that
        text holds the owner's profile and the agent's memory, and a program's
        arguments are anyone's to read with `ps`. Not yet run against a
        signed-in Codex."""
        if not self._thread_id:
            return None
        cli = await tools.find_cli_async("codex")
        if not cli:
            return None
        # None of the person's own MCP servers: they are not the review's to
        # call. Codex merges an override into its config table by table, so
        # each is turned off by name. Their config otherwise stays, for the
        # folder's trust (which lets the Hermes server run outside the
        # sandbox); nobody is asked anything, and Hermes's tools are not
        # refused for want of an answer.
        # Codex splits an override's key at every dot, quotes or not: a
        # server whose name it cannot address cannot be turned off, and the
        # review is not run beside it.
        names = self._own_servers() - {hermes.SERVER}
        if any(not re.fullmatch(r"[A-Za-z0-9_-]+", n) for n in names):
            log.warning("hermes review: a Codex MCP server name cannot be turned off; no review")
            return None
        theirs = [a for name in sorted(names) for a in ("-c", f"mcp_servers.{name}.enabled=false")]
        argv = [cli, "app-server", *PLUGIN_OVERRIDES, *theirs,
                # as the chat runs (`_ensure`): one memory, and the same prompt
                *(["-c", "features.memories=false"] if getattr(getattr(self, "brain", None), "memory", False) else []),
                "-c", f'mcp_servers.{hermes.SERVER}.default_tools_approval_mode="approve"',
                *hermes.codex_overrides(hermes.SERVER, server)]
        fork: dict = {"threadId": self._thread_id, "ephemeral": True, "cwd": self.cfg.cwd,
                      "model": self.cfg.model, "sandbox": "read-only", "approvalPolicy": "never"}
        instructions = self._developer_instructions()
        if instructions:
            fork["developerInstructions"] = instructions
        turn: dict = {"input": [{"type": "text", "text": prompt, "text_elements": []}]}
        effort = model_effort(self.catalog(), self.cfg.model, self.cfg.effort)
        if effort:
            turn["effort"] = effort
        items = await _review_turn(argv, self.cfg.cwd, self._env(), fork, turn)
        if items is None:
            return None
        messages: list[dict] = []
        for item in items:
            if item.get("type") != "mcpToolCall" or item.get("server") != hermes.SERVER:
                continue
            content = (item.get("result") or {}).get("content") or []
            text = "".join(x.get("text", "") for x in content if isinstance(x, dict))
            messages += hermes.message_pair(str(item.get("id")), item.get("tool"),
                                            item.get("arguments"), text)
        return messages

    def _developer_instructions(self) -> str:
        bypass = BYPASS_LINE if self.cfg.perm_mode == "bypass" else None
        return "\n\n".join(p for p in (self.cfg.preamble, bypass, self.cfg.agent_prompt, self.cfg.style) if p)

    async def _ensure(self) -> None:
        if self._proc is not None and self._proc.returncode is None:
            return
        # DIVAN_CODEX_CLI names another app-server (the tests' scripted one).
        cli = os.environ.get("DIVAN_CODEX_CLI") or await tools.find_cli_async("codex")
        if not cli:
            raise Err("cli_missing", "the codex CLI is not installed")
        env = self._env()
        from .. import agent_memory
        digest = self.cfg.agent_name == agent_memory.DIGEST_ID
        # An agent's own servers go in as config overrides, which is how the
        # tool is given a server without writing into the person's config.toml.
        unasked = await self.attach_agent()
        servers = ({hermes.SERVER: self.cfg.mcp_servers[hermes.SERVER]}
                   if digest and hermes.SERVER in self.cfg.mcp_servers else self.cfg.mcp_servers)
        extra = [*PLUGIN_OVERRIDES,
                 *(a for name, srv in servers.items()
                   for a in hermes.codex_overrides(name, srv))]
        if digest:
            for name in sorted(self._own_servers() - {hermes.SERVER}):
                if re.fullmatch(r"[A-Za-z0-9_-]+", name):
                    extra += ["-c", f"mcp_servers.{name}.enabled=false"]
        else:
            # A widget only draws a card: Codex is not to ask the phone first.
            extra += ["-c", f'mcp_servers.{widgets.SERVER}.default_tools_approval_mode="approve"']
        if (hermes.SERVER, "memory") in unasked:
            # The memory digest's run: the daemon's own job, nobody to ask.
            extra += ["-c", f'mcp_servers.{hermes.SERVER}.default_tools_approval_mode="approve"']
        if getattr(getattr(self, "brain", None), "memory", False):
            # Hermes's memory is the chat's only one, as on Claude Code.
            extra += ["-c", "features.memories=false"]
        argv = [cli, "app-server", *extra]
        key = None
        # Held outside the daemon (`held.py`): the relay stands in for
        # `codex app-server`, and the app-server outlives a daemon restart.
        if self.cfg.chat_id and held.enabled():
            key = self.cfg.chat_id
            env.update(held.relay_env(self.cfg.chat_id, "codex", cli, perm_mode=self.cfg.perm_mode))
            argv = [*held.command("relay"), "app-server", *extra]
        self._proc = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, env=env, cwd=self.cfg.cwd,
            # A resumed thread includes history in one JSON line.
            limit=32 * 1024 * 1024,
        )
        self._held_key = key
        self._stderr_tail = ""
        self._stderr_reader = asyncio.create_task(self._read_stderr())
        self._reader = asyncio.create_task(self._read_loop())
        await self._call("initialize", {"clientInfo": {"name": "divan", "version": "0.1.0"}})
        await self._send({"method": "initialized"})
        policy, sandbox = (PERM_MODES["suggest"] if digest
                           else PERM_MODES.get(self.cfg.perm_mode, PERM_MODES["suggest"]))
        base = {"cwd": self.cfg.cwd, "approvalPolicy": policy, "sandbox": sandbox, "model": self.cfg.model}
        instructions = self._developer_instructions()
        if instructions:
            base["developerInstructions"] = instructions
        if self._thread_id:
            try:
                r = await self._call("thread/resume", {"threadId": self._thread_id, **base})
                self._thread_id = r["thread"]["id"]
                log.info("codex resumed thread %s", self._thread_id)
                return
            except Exception as exc:
                # A new thread here would silently forget the visible chat.
                raise RuntimeError("Codex could not resume this chat; its history was preserved. "
                                   "Retry, or explicitly start a new chat. " + redact(str(exc))) from exc
        r = await self._call("thread/start", base)
        self._thread_id = r["thread"]["id"]
        log.info("codex started thread %s cwd=%s model=%s", self._thread_id, self.cfg.cwd, self.cfg.model)

    async def _read_stderr(self) -> None:
        assert self._proc and self._proc.stderr
        while chunk := await self._proc.stderr.read(4096):
            self._stderr_tail = (self._stderr_tail + chunk.decode(errors="replace"))[-8192:]

    def _error_detail(self, message: str) -> str:
        # Keep diagnostics bounded and redact before exposing or logging them.
        detail = redact(self._stderr_tail).strip()[-2000:]
        return redact(message) + (f"\nCodex diagnostic: {detail}" if detail else "")

    async def _send(self, msg: dict) -> None:
        assert self._proc and self._proc.stdin
        self._proc.stdin.write((json.dumps(msg) + "\n").encode())
        await self._proc.stdin.drain()

    async def _call(self, method: str, params: dict, timeout: float = 60) -> Any:
        self._rid += 1
        rid = self.delivery_id if method == "turn/start" and self.delivery_id else self._rid
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        try:
            await self._send({"id": rid, "method": method, "params": params})
            if method == "turn/start":
                self.submitted_delivery_id = self.delivery_id
            return await asyncio.wait_for(fut, timeout=timeout)
        except asyncio.TimeoutError:
            raise RuntimeError(f"Codex {method} timed out after {timeout:g}s") from None
        finally:
            self._pending.pop(rid, None)

    async def _read_loop(self) -> None:
        assert self._proc and self._proc.stdout
        try:
            while True:
                line = await self._proc.stdout.readline()
                if not line:
                    break
                try:
                    m = json.loads(line)
                except json.JSONDecodeError:
                    continue
                try:
                    await self._handle(m)
                except Exception:
                    log.exception("codex message handling failed")
        except Exception as exc:
            self._turn_error = f"Codex response reader failed: {redact(str(exc))}"
            log.warning("%s", self._turn_error)
        finally:
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(RuntimeError(self._turn_error or "codex app-server exited"))
            if self._turn_done and not self._turn_done.is_set():
                self._turn_error = self._turn_error or "codex app-server exited"
                self._turn_done.set()

    async def _handle(self, m: dict) -> None:
        # response
        if "id" in m and "method" not in m:
            fut = self._pending.get(m["id"])
            if fut and not fut.done():
                if "error" in m:
                    fut.set_exception(CodexError(m["error"]))
                else:
                    fut.set_result(m.get("result"))
            return
        method = m.get("method", "")
        params = m.get("params") or {}
        # server → client request
        if "id" in m:
            task = asyncio.create_task(self._server_request(m["id"], method, params))
            self._requests.add(task)
            task.add_done_callback(self._requests.discard)
            return
        await self._notification(method, params)

    # ── approvals ──────────────────────────────────────────────────────────
    async def _server_request(self, rid: Any, method: str, params: dict) -> None:
        from .. import agent_memory
        result: dict
        try:
            if self.cfg.agent_name == agent_memory.DIGEST_ID:
                if method == "item/permissions/requestApproval":
                    await self._send({"id": rid, "result": {"permissions": {}, "scope": "turn"}})
                elif method in ("mcpServer/elicitation/request", "item/tool/requestUserInput"):
                    if method == "mcpServer/elicitation/request":
                        await self._send({"id": rid, "result": {"action": "decline", "content": None}})
                    else:
                        await self._send({"id": rid, "error": {"code": -32000, "message": "User input is disabled."}})
                elif method in ("item/commandExecution/requestApproval", "item/fileChange/requestApproval"):
                    await self._send({"id": rid, "result": {"decision": "decline"}})
                else:
                    await self._send({"id": rid, "error": {"code": -32601, "message": "Unsupported request: " + method}})
                return
            if method == "item/commandExecution/requestApproval":
                cmd = params.get("command") or ""
                if isinstance(cmd, (list, tuple)):
                    cmd = shlex.join(str(c) for c in cmd)
                hazard = destructive_reason(cmd, self.cfg.cwd, params.get("cwd"), self.scratch_dir())
                reason = asked(hazard, self.cfg.ask_for)
                if self.cfg.perm_mode == "bypass" and not self.cfg.bypass_asks:
                    reason = None
                # Bypass answers everything itself except the destructive list,
                # which goes to the phone in every mode.
                if prints_secret(cmd):
                    decision = "deny"       # a printed key is at the provider already
                elif reason is None and (self.cfg.perm_mode == "bypass" or self._session_allow_cmds):
                    decision = "allow"
                else:
                    decision = await self.approve("Bash", {"command": cmd, "cwd": params.get("cwd")}, reason, hazard)
                if decision == "allow_session" and reason is None:
                    self._session_allow_cmds = True
                # This command only, either way: which commands later run
                # unasked is the daemon's to say, and it says so above.
                result = {"decision": "accept" if decision in ("allow", "allow_session") else "decline"}
            elif method == "item/fileChange/requestApproval":
                tracked = self._file_changes.get(str(params.get("itemId") or "")) or {}
                raw_changes = params.get("changes") if isinstance(params.get("changes"), list) else []
                paths = [
                    str(c.get("path") or "").strip()
                    for c in raw_changes
                    if isinstance(c, dict) and str(c.get("path") or "").strip()
                ] or list(tracked.get("paths") or [])
                grant_root = str(params.get("grantRoot") or "").strip()
                file_path = ", ".join(paths)[:300] if paths else grant_root
                if not file_path:
                    log.warning("codex: fileChange approval without target path refused")
                    decision = "deny"
                elif self.cfg.perm_mode == "bypass":
                    decision = "allow"
                else:
                    edit_input: dict[str, Any] = {"file_path": file_path}
                    diff = "\n".join(
                        str(c.get("diff") or "") for c in raw_changes if isinstance(c, dict) and c.get("diff")
                    )[:3000] or str(tracked.get("diff") or "")
                    if diff:
                        edit_input["diff"] = diff
                    if grant_root and paths:
                        edit_input["grant_root"] = grant_root
                    if params.get("reason"):
                        edit_input["reason"] = params.get("reason")
                    decision = await self.approve("Edit", edit_input, None)
                result = {"decision": {"allow": "accept", "allow_session": "acceptForSession"}.get(decision, "decline")}
            elif method == "item/permissions/requestApproval":
                perms = params.get("permissions")
                summary = structured_approval.describe_permissions(perms)
                reason_text = str(params.get("reason") or "").strip()
                if not summary:
                    log.warning("codex: permissions approval with empty or unknown permissions refused")
                    decision = "deny"
                elif self.cfg.perm_mode == "bypass":
                    decision = "allow"
                else:
                    perm_input: dict[str, Any] = {"permissions": perms, "description": summary}
                    if reason_text:
                        perm_input["reason"] = reason_text
                    decision = await self.approve("Permissions", perm_input, None)
                granted = perms if decision in ("allow", "allow_session") else {}
                result = {"permissions": granted or {}, "scope": "session" if decision == "allow_session" else "turn"}
            elif method in ("mcpServer/elicitation/request", "item/tool/requestUserInput"):
                await self._structured_request(rid, method, params)
                return
            else:
                log.warning("unhandled codex server request %s", method)
                await self._send({"id": rid, "error": {"code": -32601,
                                  "message": "Divan does not support this Codex request: " + method}})
                return
        except Exception as exc:
            log.warning("approval handling failed: %s", exc)
            result = {"decision": "decline"}
        await self._send({"id": rid, "result": result})

    async def _structured_request(self, rid: Any, method: str, params: dict) -> None:
        mcp = method == "mcpServer/elicitation/request"
        keys = ("mode", "message", "serverName", "requestedSchema", "url", "elicitationId") if mcp else ("questions",)
        request = {k: params[k] for k in keys if k in params}
        request["kind"] = "mcp_elicitation" if mcp else "user_input"
        if mcp:
            request.setdefault("mode", "form")
        # A cancel is not answered: the daemon is going, and a CLI kept through
        # the restart puts the question to the next one (`held.py`).
        try:
            structured_approval.check_request(request)
            if self.cfg.perm_mode == "bypass" and _computer_use_app_permission(request):
                answered: dict | str = {"decision": "allow", "response": {"content": {}}}
            else:
                answered = await self.approve("MCP" if mcp else "Questions", request, None, structured=True)
            decision = answered.get("decision", "deny") if isinstance(answered, dict) else answered
            payload = answered.get("response") if isinstance(answered, dict) else None
            validated = structured_approval.validate_response(request, decision, payload)
        except Exception as exc:
            # Do not print request/response values (they can contain secrets).
            message = str(exc) if isinstance(exc, Err) else "Divan could not collect this tool's requested input."
            await self.emit("turn.error", {"message": message}, True)
            validated = {"decision": "cancel"}
        decision = validated["decision"]
        if mcp:
            action = {"allow": "accept", "deny": "decline"}.get(decision, "cancel")
            result = {"action": action, "content": (validated.get("response") or {}).get("content") if action == "accept" else None}
            await self._send({"id": rid, "result": result})
        elif decision == "allow":
            await self._send({"id": rid, "result": validated["response"]})
        else:
            await self._send({"id": rid, "error": {"code": -32000, "message": "User input was declined, cancelled, or expired."}})

    # ── notifications → events ─────────────────────────────────────────────
    async def _flush(self, final_text: str | None = None) -> None:
        text = (final_text if final_text is not None else "".join(self._seg_text)).strip()
        if text:
            await self.emit("message.assistant", {"segment": self._segment, "text": redact(text)}, True)
        self._segment += 1
        self._seg_text = []
        self._streamed = 0

    async def _notification(self, method: str, p: dict) -> None:
        if method == "turn/started":
            # A restart can attach after the request was written but before
            # its response arrived. The notification identifies that turn
            # even when the response belonged to the previous daemon.
            self._turn_id = (p.get("turn") or {}).get("id")
        elif method == "item/agentMessage/delta":
            d = p.get("delta") or ""
            if d:
                self._seg_text.append(d)
                self._streamed += len(d)
                await self.emit("text.delta", {"segment": self._segment, "text": d}, False)
        elif method in ("item/reasoning/summaryTextDelta", "item/reasoning/textDelta"):
            if p.get("delta"):
                await self.emit("thinking.delta", {"text": p["delta"]}, False)
        elif method == "item/started":
            await self._item(p.get("item") or {}, started=True)
        elif method == "item/completed":
            await self._item(p.get("item") or {}, started=False)
        elif method == "thread/tokenUsage/updated":
            self._usage = p.get("tokenUsage") or p
        elif method == "account/rateLimits/updated":
            self._note_rate_limits(p.get("rateLimits"))
        elif method == "error":
            raw_err = p.get("error") or {}
            err = raw_err.get("message")
            if not p.get("willRetry"):
                q_hit, q_reset = _quota_exceeded(raw_err)
                if q_hit:
                    self._turn_usage_limited = True
                    self._turn_resets_at = q_reset or self._turn_resets_at
                if err or q_hit:
                    self._turn_error = err or "Codex usage limit reached"
                    self._turn_auth_failed = _auth_failed(raw_err)
        elif method == "turn/completed":
            turn = p.get("turn") or {}
            self._turn_result = turn
            if turn.get("status") == "failed" and turn.get("error"):
                q_hit, q_reset = _quota_exceeded(turn["error"])
                if q_hit:
                    self._turn_usage_limited = True
                    self._turn_resets_at = q_reset or self._turn_resets_at
                self._turn_error = turn["error"].get("message") or self._turn_error
                self._turn_auth_failed = self._turn_auth_failed or _auth_failed(turn["error"])
            if self._turn_done:
                self._turn_done.set()

    def _note_rate_limits(self, snapshot) -> None:
        """Keep the windows of a rate-limit report: the plan's own limit, not
        one a model has of its own (another `limitId`). Reports are sparse, so
        a window one leaves out keeps what was known of it."""
        if not isinstance(snapshot, dict) or snapshot.get("limitId") not in (None, "codex"):
            return
        for place, fallback in (("primary", "five_hour"), ("secondary", "seven_day")):
            w = snapshot.get(place)
            if not isinstance(w, dict) or not isinstance(w.get("usedPercent"), (int, float)):
                continue
            name = CODEX_WINDOWS.get(w.get("windowDurationMins"), fallback)
            resets = w.get("resetsAt")
            self._rate_windows[name] = {
                "window": name, "utilization": max(0.0, min(1.0, float(w["usedPercent"]) / 100)),
                "resets_at": float(resets) if isinstance(resets, (int, float)) else None}

    async def _spent(self, message: str, resets_at: float | None = None) -> str:
        """File this sign-in's plan as spent, so the pool moves its chats off it
        and leaves it until it comes back, and say so in the words the session
        hands a turn to the pool by (LIMIT_BLIP_RE). What comes back when is
        the windows Codex last reported at their end, each with its own reset;
        where it reported none, the five-hour window until the error's reset or
        for QUOTA_HOLD_S."""
        now = time.time()
        rows = [dict(w, status="rejected") for w in self._rate_windows.values()
                if w["utilization"] >= 1.0 and (w["resets_at"] or 0) > now]
        if not rows:
            until = resets_at if resets_at and resets_at > now else now + QUOTA_HOLD_S
            rows = [{"window": "five_hour", "status": "rejected", "utilization": 1.0,
                     "resets_at": until}]
        await self.emit("limits", {**rows[0], "windows": rows}, False)
        return message if USAGE_LIMIT_RE.search(message) else f"Codex usage limit reached: {message}"

    async def _item(self, item: dict, started: bool) -> None:
        t = item.get("type")
        iid = item.get("id", "")
        if t == "agentMessage":
            if not started:
                # authoritative final text; if nothing streamed, emit it as a delta first
                if self._streamed == 0 and item.get("text"):
                    await self.emit("text.delta", {"segment": self._segment, "text": item["text"]}, False)
                await self._flush(item.get("text"))
            return
        if t == "commandExecution":
            if started:
                await self._flush()
                self._started_items.add(iid)
                await self.emit("tool.use", {"id": iid, "tool": "Bash", "input": {"command": item.get("command", ""), "cwd": item.get("cwd")}}, True)
            else:
                if iid not in self._started_items and not self._carried:
                    await self._flush()
                    await self.emit("tool.use", {"id": iid, "tool": "Bash", "input": {"command": item.get("command", "")}}, True)
                code = item.get("exitCode")
                out = item.get("aggregatedOutput") or ""
                status = item.get("status")
                await self.emit("tool.result", {"id": iid, "output": redact(out, keep=4000),
                                                "is_error": bool(status in ("failed", "declined") or (code not in (None, 0)))}, True)
            return
        if t == "fileChange":
            changes = item.get("changes") or []
            paths = [
                str(c.get("path") or "").strip()
                for c in changes
                if isinstance(c, dict) and str(c.get("path") or "").strip()
            ]
            diff = "\n".join((c.get("diff") or "") for c in changes if isinstance(c, dict))[:3000]
            if iid:
                self._file_changes[iid] = {"paths": paths, "diff": diff}
            if started:
                await self._flush()
                self._started_items.add(iid)
                await self.emit("tool.use", {"id": iid, "tool": "Edit", "input": {
                    "file_path": ", ".join(paths)[:300],
                    "diff": diff}}, True)
            else:
                if iid not in self._started_items and not self._carried:
                    await self._flush()
                    await self.emit("tool.use", {"id": iid, "tool": "Edit", "input": {
                        "file_path": ", ".join(paths)[:300],
                        "diff": diff}}, True)
                await self.emit("tool.result", {"id": iid, "output": f"{len(changes)} file(s) · {item.get('status')}",
                                                "is_error": item.get("status") in ("failed", "declined")}, True)
            return
        if t in ("mcpToolCall", "dynamicToolCall", "webSearch"):
            if started:
                await self._flush()
                self._started_items.add(iid)
                name = item.get("tool") or ("WebSearch" if t == "webSearch" else t)
                args = {"query": item.get("query"), "arguments": item.get("arguments")}
                if item.get("server") == widgets.SERVER:
                    # Named and shaped as Claude Code's call is, so that the
                    # clients draw one card from either tool.
                    name, args = f"mcp__{widgets.SERVER}__{name}", item.get("arguments") or {}
                await self.emit("tool.use", {"id": iid, "tool": name, "input": args}, True)
            else:
                # Started in a turn carried over a restart, the call was drawn
                # by the daemon before; its result is this one's to add.
                if iid in self._started_items or self._carried:
                    res = item.get("result") or item.get("contentItems") or item.get("action") or ""
                    await self.emit("tool.result", {"id": iid, "output": redact(json.dumps(res, ensure_ascii=False), keep=4000) if not isinstance(res, str) else redact(res, keep=4000),
                                                    "is_error": item.get("status") == "failed" or item.get("error") is not None}, True)
            return
        # userMessage, reasoning, plan, contextCompaction … ignored

    # ── Provider API ───────────────────────────────────────────────────────
    async def run(self, prompt: str, attachments: list[dict] | None = None) -> TurnResult:
        started = time.monotonic()
        self._usage = None
        self._turn_auth_failed = self._turn_usage_limited = False
        self._turn_resets_at = None
        try:
            await self._ensure()
        except Exception as exc:
            await self.close()
            q_hit, q_reset = _quota_exceeded(exc)
            message = f"codex could not start: {exc}"
            if q_hit:
                message = await self._spent(message, q_reset)
            return TurnResult(self._thread_id, None, None, None, None, True,
                              self._error_detail(message), auth_failed=_auth_failed(exc))

        self._segment, self._seg_text, self._streamed = 0, [], 0
        self._started_items = set()
        self._file_changes = {}
        self._turn_done = asyncio.Event()
        self._turn_result, self._turn_error = None, None

        if self.stop_event is not None and self.stop_event.is_set():
            return TurnResult(self._thread_id, None, None, None, None, stop_reason="interrupted")
        inputs: list[dict] = [{"type": "text", "text": prompt, "text_elements": []}]
        for a in attachments or []:
            if not a.get("path"):
                continue
            path = Path(a["path"]).expanduser().resolve()
            if not path.is_file():
                raise ValueError("An attachment is no longer available.")
            if a.get("kind") == "image":
                inputs.append({"type": "localImage", "path": str(path)})
                if attachmod.original_note(a):
                    inputs.append({"type": "text", "text_elements": [],
                                   "text": f"Attachment [image]: {path} ({attachmod.original_note(a)})"})
            else:
                text = f"Attachment [{a.get('kind') or 'file'}]: {path}"
                if a.get("transcript"):
                    text += "\nTranscript: " + a["transcript"]
                inputs.append({"type": "text", "text": text, "text_elements": []})
        params: dict = {"threadId": self._thread_id, "input": inputs}
        effort = model_effort(self.catalog(), self.cfg.model, self.cfg.effort)
        if effort:
            params["effort"] = effort
        try:
            r = await self._call("turn/start", params)
            self._turn_id = (r or {}).get("turn", {}).get("id")
        except Exception as exc:
            await self.close()
            q_hit, q_reset = _quota_exceeded(exc)
            message = f"turn/start failed: {exc}"
            if q_hit:
                message = await self._spent(message, q_reset)
            return TurnResult(self._thread_id, None, None, None, None, True,
                              self._error_detail(message), auth_failed=_auth_failed(exc))

        return await self._finish_turn(started)

    @property
    def survives_restart(self) -> bool:
        return bool(self.cfg.chat_id) and held.enabled()

    async def attach(self, in_turn: bool, turn_id: str | None = None) -> None:
        """Connect to an app-server a holder kept through a daemon restart. The
        turn state is set before connecting: what the holder hands over may
        already hold the turn's end."""
        if in_turn:
            self._segment, self._seg_text, self._streamed = 0, [], 0
            self._started_items = set()
            self._file_changes = {}
            self._turn_done = asyncio.Event()
            self._turn_result, self._turn_error = None, None
            self._turn_usage_limited = False
            self._turn_resets_at = None
            self._turn_id = turn_id
            self._attached_turn = True
            self._attached_at = time.monotonic()
            self._carried = True
        try:
            await self._ensure()
        except Exception:
            self._attached_turn = False
            raise

    async def run_continuation(self) -> TurnResult:
        """The turn that was running when the daemon restarted, to its end."""
        if not self._attached_turn or self._turn_done is None:
            raise NotImplementedError
        self._attached_turn = False
        return await self._finish_turn(self._attached_at)

    async def _finish_turn(self, started: float) -> TurnResult:
        assert self._turn_done is not None
        await self._turn_done.wait()
        await self._flush()
        self._carried = False
        dur = int((time.monotonic() - started) * 1000)
        turn = self._turn_result or {}
        status = turn.get("status")
        is_err = status == "failed" or (self._turn_error is not None and status != "completed")
        message = self._turn_error or "Codex turn failed"
        if is_err and (self._turn_usage_limited or bool(USAGE_LIMIT_RE.search(message))):
            message = await self._spent(message, self._turn_resets_at)
        usage = None
        if self._usage:
            last = self._usage.get("last") or {}
            usage = {"input_tokens": last.get("inputTokens"), "output_tokens": last.get("outputTokens"),
                     "total_tokens": last.get("totalTokens")}
        return TurnResult(session_id=self._thread_id, cost_usd=None, usage=usage, duration_ms=dur,
                          num_turns=None, is_error=is_err, error=self._error_detail(message) if is_err else None,
                          stop_reason=status, auth_failed=is_err and self._turn_auth_failed)

    async def interrupt(self) -> None:
        if self._proc is None or not self._thread_id or not self._turn_id:
            return
        try:
            await self._call("turn/interrupt", {"threadId": self._thread_id, "turnId": self._turn_id}, timeout=5)
        except Exception as exc:
            log.warning("codex interrupt failed: %s", exc)

    async def close(self) -> None:
        key, self._held_key = self._held_key, None
        detach = held.is_detaching()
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
        if key and not detach:
            await held.stop(key)
        if self._stderr_reader:
            self._stderr_reader.cancel()
            await asyncio.gather(self._stderr_reader, return_exceptions=True)
            self._stderr_reader = None
