"""Gemini provider via Google's Antigravity CLI, `agy acp`: the Agent Client
Protocol, JSON-RPC 2.0 over stdio, one process per chat. The same shape as
Codex's app-server. (Google stopped serving Gemini CLI to individual accounts,
Google AI Ultra included, on 18 June 2026; agy is what serves them now.)

Read off agy 1.5.25 with a real sign-in: the client asks `initialize`, then
`session/new` {cwd, mcpServers, _meta} -> {sessionId, models, modes,
configOptions}, or `session/resume` with a sessionId, which reopens the
conversation without replaying it. `session/prompt` {sessionId, prompt}
answers {stopReason, usage} when the turn has ended; meanwhile the agent sends
`session/update` notifications (text, thoughts, tool calls) and asks before a
tool with the request `session/request_permission`. `session/cancel` is a
notification. The chat's model is `session/set_model`, plan mode
`session/set_mode`, and Divan's instructions ride in `_meta.antigravity.
systemPrompt.append`.

The tests drive a scripted stand-in (tests/fake_gemini.py).
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import mimetypes
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any

from ..errors import Err
from ..security import asked, destructive_reason, prints_secret, redact
from .. import accounts as acct, legacy, tools, widgets
from ..config import machine_home
from .base import Provider, ProviderConfig, TurnResult

log = logging.getLogger("rac.gemini")

# perm_mode -> agy's session mode. Divan's own names, so the pickers label them
# as they do Claude's. Everything but plan keeps agy's "default", where it asks
# before every edit and command (its settings say so, accounts.AGY_SETTINGS):
# so each one comes to the daemon, which answers it itself where the mode says
# so (`_decide`), after the destructive list and the computer's Claude hooks.
# agy's own "accept-edits" and "auto" would answer those itself. Its "plan"
# plans before it acts rather than not acting, so `_decide` refuses commands
# and writes in it besides.
PERM_MODES: dict[str, str] = {"ask": "default", "accept-edits": "default",
                              "plan": "plan", "bypass": "default"}
# The instruction files a project keeps for agents, read from the chat's
# folder and every folder above it (`_project_instructions`), and how much of
# them a session is given.
INSTRUCTION_FILES = ("CLAUDE.md", "AGENTS.md", "GEMINI.md")
INSTRUCTIONS_MAX = 40_000
# Only reached when `agy models` cannot be asked: what agy picks when nobody
# chose. Each id carries its thinking level (gemini-4-neon-high).
FALLBACK_MODELS = [{"id": "gemini-4-neon-high", "label": "Gemini 4 Neon (High)", "hint": "default"}]
_live_models: list[dict] | None = None

# A refusal for quota is held as the sign-in's 5-hour window being spent for an
# hour; `agy usage` (usage.py) puts the real figures and reset times over it
# the next time it is asked.
QUOTA_HOLD_S = 3600
# How long agy may take to answer `initialize`. A binary macOS holds at a
# "downloaded from the internet, open?" prompt never answers, and a chat must
# say so rather than wait for ever.
START_TIMEOUT_S = 30


class GeminiError(RuntimeError):
    def __init__(self, error: dict):
        super().__init__(error.get("message") or "Gemini request failed")
        self.code = error.get("code")
        # -32000 is the protocol's "authentication required", the answer to a
        # session opened on a sign-in that is gone. A 403 is a refusal of one
        # thing, not a lost sign-in.
        self.auth_failed = self.code in (-32000, 401)
        message = str(error.get("message") or "").lower()
        self.quota = (self.code == 429 or "quota" in message or "resource_exhausted" in message
                      or "rate limit" in message)


SIGNED_OUT = {"code": -32000, "message": "this Gemini account's Google sign-in is gone; sign it in again"}


def _auth_failed(error) -> bool:
    return bool(getattr(error, "auth_failed", False)) or (
        error.__cause__ is not None and _auth_failed(error.__cause__))


def _default_model() -> str:
    return FALLBACK_MODELS[0]["id"]


async def live_models(account: acct.Account | None = None, timeout: float = 30) -> list[dict] | None:
    """`agy models` for a signed-in account: no model turn. Its Gemini models
    only, each with its thinking level in its id: the Claude models agy also
    has are on a quota of their own, and Divan runs Claude itself. None if agy
    is missing, signed out or slow."""
    global _live_models
    cli = await tools.find_cli_async("gemini")
    if not cli or account is None:
        return None
    proc = await asyncio.create_subprocess_exec(
        cli, "models", cwd=tempfile.gettempdir(), env=acct.agy_env(account),
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
        rows = [line.split("\t", 1) for line in out.decode("utf-8", "replace").splitlines() if "\t" in line]
        models = [{"id": mid.strip(), "label": label.strip() or mid.strip(),
                   "hint": "default" if mid.strip() == _default_model() else ""}
                  for mid, label in rows if mid.strip().startswith("gemini-")]
        if models:
            _live_models = models
        return models or None
    except Exception as exc:
        log.warning("agy models failed: %s", exc)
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


# What a tool call's raw arguments name a command, its folder and a file by.
COMMAND_KEYS = ("CommandLine", "command", "cmd")
DIR_KEYS = ("Cwd", "cwd", "dir_path", "directory", "working_directory")
PATH_KEYS = ("TargetFile", "AbsolutePath", "file_path", "path")


def _raw(u: dict) -> dict:
    """A tool call's arguments as agy sends them: `rawInput`, and `args` in a
    permission request ({"name": "run_command", "args": {"CommandLine": ...}})."""
    raw = u.get("rawInput") or u.get("args")
    return raw if isinstance(raw, dict) else {}


def _first(raw: dict, keys: tuple) -> str | None:
    return next((str(raw[k]) for k in keys if isinstance(raw.get(k), str) and raw[k]), None)


def _tool_of(u: dict) -> tuple[str, dict]:
    """A tool call as the clients draw Claude Code's: the CLI says what kind
    of tool it is and gives a title, which for a shell is the command; its raw
    arguments, where it sends them, say the same exactly."""
    kind, title, raw = u.get("kind"), str(u.get("title") or ""), _raw(u)
    path = next((loc.get("path") for loc in u.get("locations") or []
                 if isinstance(loc, dict) and loc.get("path")), None) or _first(raw, PATH_KEYS)
    if kind == "execute":
        return "Bash", {"command": _first(raw, COMMAND_KEYS) or title}
    if kind == "edit" and u.get("name") in ("write_to_file", "write_file"):
        return "Write", {"file_path": path or title}
    if kind == "edit" and title.startswith("Writing to "):
        return "Write", {"file_path": path or title[len("Writing to "):]}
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


# Where a shell command runs, as the CLI writes it beside the command: its
# own `dir_path`, or the folder the CLI itself stands in.
SHELL_DIR_RE = re.compile(r"^\[(?:in|current working directory) (.+?)\](?= \(| \[background\]|$)", re.S)


def _shell_dir(call: dict, cwd: str) -> str | None:
    """The folder a shell command will run in, or None when the request does
    not say so in a form this can read. agy's `run_command` names it as `Cwd`
    when the model chose one, and runs in the session's own folder, the
    chat's, when it did not; the text beside the title (`[in X]`) is the other
    form a CLI says it in. Relative to the chat's folder."""
    raw = _raw(call)
    if _first(raw, COMMAND_KEYS):
        return str((Path(cwd) / (_first(raw, DIR_KEYS) or ".")).resolve())
    for c in call.get("content") or []:
        inner = c.get("content") if isinstance(c, dict) else None
        text = inner.get("text") if isinstance(inner, dict) else None
        m = SHELL_DIR_RE.match(text.strip()) if isinstance(text, str) else None
        if m:
            return str((Path(cwd) / m.group(1)).resolve())
    return None


def _answer(options: list, decision: str) -> dict:
    """The option the CLI offered that says what was decided, by its kind.
    Never its "allow always": for a command that allows every later one with
    the same first word (rm, git), for an MCP tool every tool of its server,
    unasked. What a person allows for the session Divan remembers itself."""
    want = ("allow_once",) if decision in ("allow", "allow_session") else ("reject_once", "reject_always")
    for kind in want:
        for o in options or []:
            if isinstance(o, dict) and o.get("kind") == kind and o.get("optionId"):
                return {"outcome": {"outcome": "selected", "optionId": o["optionId"]}}
    return {"outcome": {"outcome": "cancelled"}}


def _project_instructions(cwd: str) -> str:
    """The instruction files of the chat's folder and of every folder above it,
    outermost first, as Claude Code reads its CLAUDE.md files. agy reads its
    own GEMINI.md and AGENTS.md rules, never CLAUDE.md; a project's are given
    with the system prompt so a chat that moves between tools keeps them."""
    parts, size = [], 0
    here = Path(cwd).resolve()
    for folder in reversed([here, *here.parents]):
        for name in INSTRUCTION_FILES:
            f = folder / name
            try:
                text = f.read_text(encoding="utf-8").strip() if f.is_file() else ""
            except OSError:
                text = ""
            if text and size + len(text) <= INSTRUCTIONS_MAX:
                parts.append(f"--- {f} ---\n{text}")
                size += len(text)
    if not parts:
        return ""
    return ("<project-instructions>\nThe instruction files of this folder and the folders above "
            "it. Follow them as you follow your own rules.\n\n" + "\n\n".join(parts) + "\n</project-instructions>")


def _pre_tool_hooks() -> list:
    """The computer's Claude Code PreToolUse hook groups, from its settings and
    its local settings."""
    groups: list = []
    for name in ("settings.json", "settings.local.json"):
        path = machine_home("claude") / name
        if not path.exists():
            continue
        try:
            found = (json.loads(path.read_text(encoding="utf-8")).get("hooks") or {}).get("PreToolUse") or []
        except (OSError, ValueError, AttributeError) as exc:
            log.warning("gemini: the Claude Code hooks in %s cannot be read: %s", path, exc)
            continue
        groups += found if isinstance(found, list) else []
    return groups


async def _claude_hook_refusal(tool: str, args: dict, at: str, project: str) -> str | None:
    """Why the computer's own Claude Code PreToolUse hooks refuse this call, or
    None. Every write and command of a Gemini chat comes through `_decide`, so
    the guards set up for Claude Code (this Mac's main-checkout guard) hold on
    Gemini too. A hook is handed what Claude Code hands it, with `at` (where a
    command runs) as its cwd. Exit 2, or an answer that blocks or denies,
    refuses the call; so does a hook that cannot say, by failing or not
    answering in time: a guard that is not working is not a yes."""
    payload = json.dumps({"hook_event_name": "PreToolUse", "tool_name": tool,
                          "tool_input": args, "cwd": at}).encode()
    for group in _pre_tool_hooks():
        matcher = str(group.get("matcher") or "*") if isinstance(group, dict) else ""
        try:
            hit = matcher == "*" or re.fullmatch(matcher, tool)
        except re.error:
            hit = False
        for hook in (group.get("hooks") or []) if hit else []:
            if not isinstance(hook, dict) or hook.get("type") != "command" or not hook.get("command"):
                continue
            try:
                proc = await asyncio.create_subprocess_shell(
                    str(hook["command"]), cwd=project, env={**os.environ, "CLAUDE_PROJECT_DIR": project},
                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE)
            except OSError as exc:
                log.warning("gemini: a Claude Code hook could not start: %s", exc)
                return "a hook could not be run"
            try:
                out, err = await asyncio.wait_for(proc.communicate(payload), float(hook.get("timeout") or 60))
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
                log.warning("gemini: a Claude Code hook did not answer in time: %s", hook["command"])
                return "a hook did not answer in time"
            said = err.decode("utf-8", "replace").strip()
            if proc.returncode == 2:
                return said or "refused by a hook"
            if proc.returncode != 0:
                log.warning("gemini: a Claude Code hook failed (exit %s): %s", proc.returncode, said[-500:])
                return said or f"a hook failed (exit {proc.returncode})"
            try:
                answer = json.loads(out or b"{}")
            except ValueError:
                answer = {}
            spec = answer.get("hookSpecificOutput") if isinstance(answer, dict) else None
            spec = spec if isinstance(spec, dict) else {}
            if isinstance(answer, dict) and (answer.get("decision") == "block"
                                             or spec.get("permissionDecision") == "deny"):
                return str(answer.get("reason") or spec.get("permissionDecisionReason") or "refused by a hook")
    return None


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
        self._unasked: set[tuple[str, str]] = set()
        self._session_allow_cmds = False
        # Tools the person allowed for the rest of this session, by the name
        # they were asked about: kept here, never handed to the CLI (`_answer`).
        self._session_allowed: set[str] = set()
        # Updates outside a turn are of no turn: the mode a session was set to,
        # the commands it offers.
        self._in_turn = False
        self._segment = 0
        self._seg_text: list[str] = []
        self._started: set[str] = set()
        self._finished: set[str] = set()

    @staticmethod
    def catalog() -> dict:
        # Bypass by default, the same as Claude and Codex. No effort levels:
        # each model id carries its thinking level.
        return {"models": list(_live_models or FALLBACK_MODELS), "efforts": [],
                "perm_modes": list(PERM_MODES.keys()), "default_perm_mode": "bypass"}

    # ── process / rpc ──────────────────────────────────────────────────────
    def _env(self) -> dict[str, str]:
        # The account's environment is the daemon's with what must not reach
        # agy taken out; it is scrubbed again after the merge, so nothing of
        # the daemon's own comes back in with it. HOME stays the person's own:
        # agy is pointed at the account by `--gemini-dir`, and the commands it
        # runs keep the person's git, ssh and gh.
        base = self.cfg.account_env or os.environ
        env = {k: v for k, v in base.items() if not k.startswith(("CLAUDE", "ANTHROPIC"))}
        acct.scrub_gemini_env(env, added=bool(self.cfg.account_home))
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
            raise Err("cli_missing", "the agy CLI (Gemini) is not installed")
        env = self._env()
        mine = acct.Account(id=self.cfg.account_id or "gemini", provider="gemini", label="",
                            home=self.cfg.account_home)
        # An account Divan made is set again as it starts: one from before a
        # setting was pinned gets it.
        acct.write_gemini_settings(mine)
        status = acct._gemini_status(mine)
        if not status[0]:
            raise GeminiError(SIGNED_OUT)
        self._unasked = set(await self.attach_agent())
        # Not the widgets: the protocol shows a tool's title and never its
        # arguments, and a card is drawn from its arguments.
        servers = [{"name": name, "command": srv["command"], "args": list(srv.get("args") or []),
                    "env": [{"name": k, "value": str(v)} for k, v in (srv.get("env") or {}).items()]}
                   for name, srv in self.cfg.mcp_servers.items() if name != widgets.SERVER]
        argv = [cli, "acp", "--disable-telemetry"]
        if self.cfg.account_home:
            argv += ["--gemini-dir", str(acct.gemini_dir(mine))]
        if self.cfg.chat_id:
            # The chat's own TMPDIR is where it puts a file to show the person
            # (preamble), and where a move from another tool leaves that
            # tool's transcript (`session.handoff_note`).
            argv += ["--add-dir", self.scratch_dir()]
        self._proc = await asyncio.create_subprocess_exec(
            *argv, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, env=env, cwd=self.cfg.cwd,
            # A resumed session's history arrives as updates of any size.
            limit=32 * 1024 * 1024)
        self._stderr_tail = ""
        self._stderr_reader = asyncio.create_task(self._read_stderr())
        self._reader = asyncio.create_task(self._read_loop())
        try:
            await self._call("initialize", {"protocolVersion": 1, "clientCapabilities": {}},
                             timeout=START_TIMEOUT_S)
        except RuntimeError as exc:
            if isinstance(exc, GeminiError) or "timed out" not in str(exc):
                raise
            raise RuntimeError(f"agy did not answer within {START_TIMEOUT_S} s of starting. macOS may be "
                               "asking on the computer's screen whether agy may open (a binary downloaded "
                               "from the internet): answer it there, or run `xattr -dr com.apple.quarantine` "
                               "on agy's folder.") from exc
        base = {"cwd": self.cfg.cwd, "mcpServers": servers}
        instructions = self._instructions()
        if instructions:
            base["_meta"] = {"antigravity": {"systemPrompt": {"append": instructions}}}
        if self._session_id:
            try:
                await self._call("session/resume", {"sessionId": self._session_id, **base}, timeout=180)
                log.info("gemini resumed session %s", self._session_id)
            except Exception as exc:
                # A new session here would silently forget the visible chat.
                raise RuntimeError("Gemini could not resume this chat; its history was preserved. "
                                   "Retry, or explicitly start a new chat. " + redact(str(exc))) from exc
        else:
            r = await self._call("session/new", base, timeout=180)
            self._session_id = r["sessionId"]
            log.info("gemini started session %s cwd=%s model=%s", self._session_id, self.cfg.cwd, self.cfg.model)
        if self.cfg.model:
            try:
                await self._call("session/set_model", {"sessionId": self._session_id, "modelId": self.cfg.model})
            except GeminiError as exc:
                # A model agy no longer has: its own default answers instead.
                log.warning("gemini could not set model %s: %s", self.cfg.model, exc)
        if PERM_MODES.get(self.cfg.perm_mode) == "plan":
            await self._call("session/set_mode", {"sessionId": self._session_id, "modeId": "plan"})

    def _instructions(self) -> str:
        """What the session is given besides agy's own system prompt: the
        preamble, the chat's agent, the computer's own CLAUDE.md (with its
        imports written out) and the project's instruction files."""
        machine = acct.machine_instructions()
        return "\n\n".join(p for p in (
            self.cfg.preamble, self.cfg.agent_prompt,
            machine and f"<machine-instructions>\n{machine}</machine-instructions>",
            _project_instructions(self.cfg.cwd)) if p)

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
            name = f"mcp__{server}__{tool}"
            if bypass or (server, tool) in self._unasked or name in self._session_allowed:
                return "allow"
            return self._remember(name, await self.approval(name, {"description": call.get("title")}, None))
        tool, args = _tool_of(call)
        if tool in ("Bash", "Edit", "Write"):
            if self.cfg.perm_mode == "plan":
                return "deny"       # read-only, whatever the CLI's own mode is
            at = _shell_dir(call, self.cfg.cwd) if tool == "Bash" else self.cfg.cwd
            if at is None:
                # Where it would run is the guard's whole question.
                log.warning("gemini: a command with no folder it can be judged in, refused: %s", args)
                return "deny"
            refused = await _claude_hook_refusal(tool, args, at, self.cfg.cwd)
            if refused:
                log.warning("gemini %s refused by a Claude Code hook: %s", tool, refused[:300])
                return "deny"
        if tool == "Bash":
            cmd = args["command"]
            hazard = destructive_reason(cmd, self.cfg.cwd, at, self.scratch_dir())
            reason = asked(hazard, self.cfg.ask_for)
            if bypass and not self.cfg.bypass_asks:
                reason = None
            # Bypass answers everything itself except the destructive list,
            # which goes to the phone in every mode.
            if prints_secret(cmd):
                return "deny"       # a printed key is at the provider already
            if reason is None and (bypass or self._session_allow_cmds):
                return "allow"
            decision = await self.approve("Bash", {"command": cmd, "cwd": at}, reason, hazard)
            if decision == "allow_session" and reason is None:
                self._session_allow_cmds = True
            return decision
        if bypass or tool in self._session_allowed or (tool in ("Edit", "Write") and self.cfg.perm_mode == "accept-edits"):
            return "allow"
        return self._remember(tool, await self.approval(tool, args, None))

    def _remember(self, tool: str, decision: str) -> str:
        if decision == "allow_session":
            self._session_allowed.add(tool)
        return decision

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
        blocks: list[dict] = [{"type": "text", "text": prompt}]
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
            await self.emit("limits", {"window": "five_hour", "status": "rejected", "utilization": 1.0,
                                       "resets_at": time.time() + QUOTA_HOLD_S}, False)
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
