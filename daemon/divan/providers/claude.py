"""Claude Code provider via claude_agent_sdk.ClaudeSDKClient."""
from __future__ import annotations

import asyncio
import hashlib
import os
import logging
import re
import time
import uuid
from pathlib import Path
from typing import Any

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    HookMatcher,
    PermissionResultAllow,
    PermissionResultDeny,
    RateLimitEvent,
    ResultMessage,
    StreamEvent,
    SystemMessage,
    TextBlock,
    ThinkingBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)

from ..config import UPLOAD_DIR, language_name
from ..security import MONEY, asked, destructive_reasons, prints_secret, redact
from .. import accounts, agents, held, legacy, widgets
from .. import attachments as attachmod
from . import claude_models
from .settings import model_effort
from .base import EXPIRED, EXPIRED_TO_AGENT, Provider, ProviderConfig, TurnResult, is_auth_failure, person_language

log = logging.getLogger("rac.claude")

# Put on the inbox when the reader dies, so a turn waiting on it fails instead
# of hanging for a stream that has stopped.
_STREAM_BROKEN = object()


#: What an account puts in the CLI's environment: where its login is kept, or
#: the key or `claude setup-token` token it was signed in with. Never taken from
#: the daemon's own environment, and always taken from the account's.
ACCOUNT_ENV = ("CLAUDE_CONFIG_DIR", "ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN")
#: What Hermes's review may use besides Hermes's own tools: reading files
#: (`read_file`, `search_files` in Hermes), and loading the definition of a
#: tool the chat had not loaded yet, which is how Claude Code reaches an MCP
#: tool it holds back, Hermes's `memory` and `skill_manage` among them.
REVIEW_READS = frozenset({"Read", "Grep", "Glob", "ToolSearch"})
#: Built-in Claude Code tools disallowed during the nightly memory digest, which
#: writes only through Hermes's `memory` tool (`agent_memory.DIGEST_ID`).
DIGEST_DISALLOWED = (
    "AskUserQuestion", "Bash", "Edit", "Write", "MultiEdit", "NotebookEdit",
    "Read", "Glob", "Grep", "WebFetch", "WebSearch", "Agent", "Task", "Skill", "TodoWrite",
)


class _StreamEnded(Exception):
    """The CLI's stream ended without an error: the CLI (or the relay to a held
    one) went away. Treated like a kill — the session is on disk, so the turn
    is picked up again in a fresh process."""

# How the CLI exits when something else on the machine signals it: 128 + SIGTERM
# or SIGKILL, or the negative signal number when the SDK reports it raw.
KILLED_EXIT_CODES = (143, 137, -15, -9)

# How long a turn nobody asked for may sit in total silence before it is
# declared over. A turn that was asked for has no such ceiling — it may be
# waiting on a ten-minute command — but an unasked one is opened on a guess,
# and a guess that turns out wrong must not wedge the chat forever.
_CONTINUATION_IDLE_S = 180.0
# Silence is not idleness while the phone is being asked something or a tool
# has not answered yet: on 2 Nov 2026 a continuation waiting on a money
# approval was ended at exactly 180 s ("no result"), the chat looked free, and a
# daemon restart 24 s later dropped the approval. An open tool still gets a
# ceiling, so a guess that turned out wrong cannot wedge the chat forever; a
# pending approval has its own timeout and needs none here.
_CONTINUATION_TOOL_CEILING_S = 1800.0

# The statuses a background task's `task_updated` frame ends it with — the SDK's
# TERMINAL_TASK_STATUSES, which spans both of the CLI's vocabularies ("stopped"
# in a notification, "killed" in an update).
_TASK_OVER = frozenset({"completed", "failed", "stopped", "killed"})

# What the CLI's own catalog says, when it can be read, is the truth about which
# model an alias points at — see claude_models. This table is what is left when
# it cannot be: the mapping as it stood in Claude Code 2.1.
MODEL_ALIASES = {
    "fable": "claude-fable-5-1",
    "opus": "claude-opus-5",
    "sonnet": "claude-sonnet-5",
    "haiku": "claude-haiku-4-5-20251001",
}
PERM_MODES = {
    "ask": "default",
    "accept-edits": "acceptEdits",
    "plan": "plan",
    "bypass": "bypassPermissions",
}
EFFORTS = ["low", "medium", "high", "xhigh", "max"]


_REAL_CLI: str | None = None


#: A subagent's prompt cache lives five minutes, a chat's an hour. One command
#: that waits past it has the whole conversation written into the cache again at
#: the next step: 507 times in two weeks on one computer (Dec 2026).
LONG_WAIT_MS = 270_000
LONG_WAIT = ("Not run: in a subagent, a command that sleeps needs a timeout of at most 240000 (four minutes). "
             "Start a long job with run_in_background, and wait for it with a loop that ends inside that "
             "timeout, again if it is not done yet.")
_QUOTED = re.compile(r"""'[^']*'|"(?:\\.|[^"\\])*\"""")
_SLEEP = r"(?:^|[\s;&|(])sleep\s"
_SLEEPS = re.compile(rf"\b(?:while|until|for)\b.*{_SLEEP}|{_SLEEP}+(?:\d{{3,}}|[6-9]\d|\d+[mhd])\b", re.S)


def long_wait(tool_input: dict) -> bool:
    """Whether this Bash call is a wait longer than a subagent's prompt cache:
    it sleeps in a loop or for a minute and more. `up && sleep 2 && test` is work."""
    timeout = tool_input.get("timeout")
    return (not tool_input.get("run_in_background") and isinstance(timeout, (int, float))
            and timeout > LONG_WAIT_MS and bool(_SLEEPS.search(_QUOTED.sub("", str(tool_input.get("command") or "")))))


#: The tools that run a shell command, `command` in their input: Monitor
#: runs one in the background and reports what it prints.
SHELL_TOOLS = ("Bash", "Monitor")

#: How a chat's own part of the system prompt reaches the CLI: in a file that
#: only this user can read. It holds the owner's profile and the agent's
#: memory, and a program's arguments are anyone's to read with `ps`.
PROMPT_FLAG = "append-system-prompt-file"
#: A prompt file nothing has asked for in this long is removed. The CLI reads
#: it once, as it starts.
PROMPT_KEEP_S = 24 * 3600


def _prompt_file(text: str) -> str:
    """The file holding `text`, one per text, in a folder of the daemon's home
    only its user can enter."""
    from .. import config
    d = config.CONFIG_DIR / "prompts"
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(d, 0o700)
    data = text.encode("utf-8")
    p = d / (hashlib.sha256(data).hexdigest()[:32] + ".md")
    now = time.time()
    for old in d.glob("*.md"):
        try:
            if old != p and now - old.stat().st_mtime > PROMPT_KEEP_S:
                old.unlink()
        except OSError:
            pass
    try:
        if p.read_bytes() == data:
            os.utime(p)
            return str(p)
    except OSError:
        pass
    tmp = d / f".{p.name}.{uuid.uuid4().hex}"
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
        f.write(data)
    os.replace(tmp, p)
    return str(p)


def appended(options: ClaudeAgentOptions) -> str:
    """What a chat's options add to Claude Code's own system prompt."""
    path = (options.extra_args or {}).get(PROMPT_FLAG)
    return Path(path).read_bytes().decode("utf-8") if path else ""


def _real_cli() -> str:
    """The claude the SDK would have started itself: its bundled one, or the
    one on PATH. `DIVAN_CLAUDE_CLI` names another (the tests' scripted CLI)."""
    global _REAL_CLI
    if os.environ.get("DIVAN_CLAUDE_CLI"):
        return os.environ["DIVAN_CLAUDE_CLI"]
    if _REAL_CLI is None:
        from claude_agent_sdk._internal.transport.subprocess_cli import SubprocessCLITransport
        _REAL_CLI = SubprocessCLITransport(prompt="", options=ClaudeAgentOptions())._find_cli()
    return _REAL_CLI


class ClaudeProvider(Provider):
    name = "claude"

    def __init__(self, cfg: ProviderConfig, emit, approval):
        super().__init__(cfg, emit, approval)
        self._client: ClaudeSDKClient | None = None
        self._held_key: str | None = None
        self._session_allow: set[str] = set()
        # Destructive asks answered "allow for this chat": the same reason is not
        # put to the phone again in this chat (1 Nov 2026). Money always asks.
        self._session_reasons: set[str] = set()
        # Folders a destructive ask was allowed for this chat, per rule: the
        # next file in the same folder is not put to the phone again (3 Nov).
        self._session_folders: set[tuple[str, str]] = set()
        # How many approvals are waiting on the phone right now, and how many
        # tool calls of the turn in flight have no result yet. Both mean the
        # turn is working, however quiet the stream is.
        self._asking = 0
        self._open_tools = 0
        self._session_id: str | None = cfg.session_id
        self._interrupted = False
        # One reader for the life of the client, and the queue it fills.
        self._reader: asyncio.Task | None = None
        self._inbox: asyncio.Queue = asyncio.Queue(maxsize=256)
        self._reader_error: Exception | None = None
        self._turn_active = False
        self._idle_notified = False
        self._pending_notify: asyncio.Task | None = None
        # How many messages sit in the inbox that are the model actually
        # speaking, rather than the housekeeping a connection also emits.
        self._spoken = 0
        # What the CLI has running in the background, by task id, as its
        # `task_started` frames announced it and until a terminal frame for
        # it. Kept by the reader, because it outlives the turn: the whole point
        # of background work is that it is still going after the turn ends.
        self._tasks: dict[str, dict] = {}
        self._attached_turn = False
        self._attaching = False
        self._cost_baseline: float = 0.0
        self._cost_session: str | None = None

    # The list as of Claude Code 2.1, for when the CLI's catalog cannot be read.
    # Opus first: the first row is the default a new chat opens on.
    # Each model carries its own effort list, because they differ: Haiku takes no
    # effort setting at all and errors when sent one, so an inherited five-way
    # control was offering a choice that could only break the turn. The hint is
    # what a person needs to choose between them — how much it holds and what it
    # costs — rather than an adjective.
    FALLBACK_MODELS = [
        {"id": "opus", "label": "Opus 5", "model_id": "claude-opus-5",
         "hint": "1M context · $5/$25 per 1M", "efforts": EFFORTS},
        {"id": "fable", "label": "Fable 5.1", "model_id": "claude-fable-5-1",
         "hint": "most capable · 1M context · $10/$50 per 1M", "efforts": EFFORTS},
        {"id": "sonnet", "label": "Sonnet 5", "model_id": "claude-sonnet-5",
         "hint": "1M context · $2/$10 per 1M", "efforts": EFFORTS},
        {"id": "haiku", "label": "Haiku 4.5", "model_id": "claude-haiku-4-5",
         "hint": "200K context · $1/$5 per 1M · no effort setting", "efforts": []},
    ]

    @staticmethod
    def catalog() -> dict:
        return {
            # Read from the binary this daemon will actually spawn, so a CLI that
            # gained or moved a model is reflected without anybody editing a list
            # here. Only the cached read is consulted: warming it is the server's
            # job (catalog_async), and a picker is not worth blocking a turn for.
            "models": claude_models.cached() or ClaudeProvider.FALLBACK_MODELS,
            # Older versions, shown under a picker's More; only a client that
            # draws More reads them, so an older one's list stays as it was.
            "older_models": claude_models.older(),
            # Kept for a phone older than this daemon, which reads only this one.
            "efforts": EFFORTS,
            "perm_modes": list(PERM_MODES.keys()),
            # What a new chat opens in when nobody picks: bypass. The point of
            # running a session from a phone is not being at the screen for
            # it, and a chat that stops on its first command has not started.
            # Both clients read this before any remembered word of their own.
            "default_perm_mode": "bypass",
        }

    strength = staticmethod(claude_models.strength)

    # ── permission plumbing ────────────────────────────────────────────────
    async def _pre_tool_hook(self, input_data: dict, tool_use_id: str | None, context: Any) -> dict:
        """The phone's say over shell commands: Bash, and Monitor, which runs
        one in the background.

        The permission callback is never consulted for Bash — the tool runs
        whatever the callback answers, which was measured, not assumed. So the
        chat's permission mode is enforced here instead: in "ask" every command
        is put to the phone, and in every other mode the destructive ones still
        are.

        Bypass is one of those other modes. It runs everything else without a
        word — a mode chosen to stop being asked must not interrupt a log tail —
        but the destructive list is the one promise made about every mode, so
        the hook stays installed there and a hit still waits for the phone.

        "Allow for this chat" on one hazard lets the next command through
        without a question only when every hazard in it was allowed so: one
        kept for a delete says nothing of a force-push or a deploy chained
        behind the next one.
        """
        tool = input_data.get("tool_name")
        if tool not in SHELL_TOOLS:
            return {}
        cmd = (input_data.get("tool_input") or {}).get("command", "") or ""
        # Not a question for the phone, in any mode: a printed key is in the
        # transcript and at the provider the moment it runs (secret_share.py).
        leak = prints_secret(cmd)
        if leak:
            return {"hookSpecificOutput": {
                "hookEventName": "PreToolUse", "permissionDecision": "deny",
                "permissionDecisionReason": leak,
            }}
        # Nor this: how a subagent waits is nobody's to approve.
        if tool == "Bash" and input_data.get("agent_id") and long_wait(input_data.get("tool_input") or {}):
            return {"hookSpecificOutput": {
                "hookEventName": "PreToolUse", "permissionDecision": "deny",
                "permissionDecisionReason": LONG_WAIT,
            }}
        mode = self.cfg.perm_mode if self.cfg.perm_mode in PERM_MODES else "ask"
        if mode == "bypass" and not self.cfg.bypass_asks:
            return {}
        # Judged where the shell stands (the hook is told; the tool's input is
        # not), and kept as found: `ask_for` decides what a person is asked,
        # not what a voice on a call may allow (talk/policy.py). The Bash tool
        # is bash wherever it runs: Git Bash on Windows, where `/c/x` is C:.
        hazards = destructive_reasons(cmd, self.cfg.cwd, input_data.get("cwd"), self.scratch_dir(),
                                      shell="bash")
        reasons = [r for r in (asked(h, self.cfg.ask_for) for h in hazards) if r]
        reason = next((r for r in reasons if not self._remembered(r)), None)
        hazard = reason or (hazards[0] if hazards else None)
        if not reasons:
            if mode != "ask" or tool in self._session_allow:
                return {}
        elif reason is None:
            return {"hookSpecificOutput": {
                "hookEventName": "PreToolUse", "permissionDecision": "allow",
                "permissionDecisionReason": "Allowed from the phone for this chat.",
            }}
        decision = await self._ask(tool, input_data.get("tool_input") or {}, reason, hazard)
        if decision == "allow_session":
            self._session_allow.add(tool)
            if reason and not reason.startswith(MONEY):
                self._session_reasons.add(reason)
                folder = _reason_folder(reason)
                if folder:
                    self._session_folders.add(folder)
        if decision in ("allow", "allow_session"):
            return {"hookSpecificOutput": {
                "hookEventName": "PreToolUse", "permissionDecision": "allow",
                "permissionDecisionReason": "Approved from the phone.",
            }}
        return {"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny",
            "permissionDecisionReason": EXPIRED_TO_AGENT if decision == EXPIRED else "Denied from the phone.",
        }}

    def _language_line(self, event: str) -> dict:
        """One line naming the language to write in, as `event`'s added context.

        The house style says so already, but far from where the words are
        written; after a tool result, which is English, the next line drifted
        to English (one block in four in Turkish chats, Dec 2026), and so did a
        turn woken by a background task's English notification. The daemon's
        `language` decides; without it, the language of the person's last own
        message, and nothing for English or a language not told apart, so
        those pay no tokens.
        """
        name = language_name(getattr(self.cfg, "language", ""))
        if name == "English":           # what the model writes anyway: no tokens for it
            return {}
        said = "This Divan speaks" if name else "The person writes in"
        if not name:
            try:
                name = person_language(self.last_said() if self.last_said else None)
            except Exception:
                log.exception("could not read the person's last message")
                return {}
        if not name:
            return {}
        if event == "UserPromptSubmit" and self.cfg.style:
            text = (f"{said} {name}: write every line in {name} (woken turns too), "
                    "plain prose with no em-dashes, semicolons or bold.")
        else:
            where = ("including the short notes between tool calls" if event == "PostToolUse" else
                     "including a turn a background result or notification started")
            text = f"{said} {name}: keep every line you write to them in {name}, {where}."
        return {"hookSpecificOutput": {
            "hookEventName": event,
            "additionalContext": text,
        }}

    async def _post_tool_hook(self, input_data: dict, tool_use_id: str | None, context: Any) -> dict:
        """After every tool call: keep writing in the person's language."""
        return self._language_line("PostToolUse")

    async def _prompt_hook(self, input_data: dict, tool_use_id: str | None, context: Any) -> dict:
        """Before a turn's first word: the CLI runs it for the person's message
        and for a `<task-notification>` that wakes an idle chat alike (checked
        against Claude Code 2.1.334), so a woken turn that answers before any
        tool call is reminded too."""
        return self._language_line("UserPromptSubmit")

    async def _ask(self, tool: str, tool_input: dict, reason: str | None, hazard: str | None | bool = False):
        self._asking += 1
        try:
            return await self.approve(tool, tool_input, reason, hazard)
        finally:
            self._asking -= 1

    def _remembered(self, reason: str) -> bool:
        """Was this hazard allowed for this chat, itself or in its folder?"""
        return reason in self._session_reasons or self._folder_allowed(reason)

    def _folder_allowed(self, reason: str) -> bool:
        """Was this rule allowed for this chat on a file in the same folder?"""
        rule_path = _reason_path(reason)
        if not rule_path:
            return False
        rule, path = rule_path
        for r, folder in self._session_folders:
            if r == rule and (path.parent == Path(folder) or Path(folder) in path.parents):
                return True
        return False

    @staticmethod
    def _is_upload(file_path: Any) -> bool:
        """Is this path really inside the upload folder, once resolved?

        The same test the `/files` route makes. A prefix of the string is not
        it: `uploads/../config.toml` and `uploads-evil/x` both start right.
        """
        if not file_path or not isinstance(file_path, str):
            return False
        try:
            p = Path(file_path).expanduser().resolve()
        except Exception:
            return False
        return UPLOAD_DIR.resolve() in p.parents

    async def _can_use_tool(self, tool_name: str, tool_input: dict, context: Any):
        if tool_name in self._session_allow:
            return PermissionResultAllow()
        # Files the user uploaded from the phone are implicitly readable.
        if tool_name == "Read":
            if self._is_upload((tool_input or {}).get("file_path")):
                return PermissionResultAllow()
        decision = await self._ask(tool_name, tool_input or {}, None)
        if decision == "allow_session":
            self._session_allow.add(tool_name)
            return PermissionResultAllow()
        if decision == "allow":
            return PermissionResultAllow()
        message = EXPIRED_TO_AGENT if decision == EXPIRED else "Denied by the user."
        return PermissionResultDeny(message=message, interrupt=False)

    # ── plan limits ────────────────────────────────────────────────────────
    @staticmethod
    def _limits(i) -> dict:
        """Every window of the plan, as the tool last measured it.

        The SDK models the headline of the CLI's report — the one window it is
        warning about — and keeps the rest of the payload in `raw`. The per
        window percentages live there, under `unifiedWindows`, and they are the
        only place a percentage appears on an ordinary turn. The headline is
        still carried alongside so that a window the CLI singles out keeps its
        status, and so older apps reading `window`/`utilization` still work.
        """
        raw = i.raw or {}
        unified = raw.get("unifiedWindows")
        windows: list[dict] = []
        # Whether the list below is the whole plan or only the headline. It
        # matters downstream: a complete report is the tool's current answer,
        # so a window missing from it is a window that no longer exists and
        # must not be kept. The fallback is one window out of an unknown
        # number, and deciding anything from what it omits would be a guess.
        complete = isinstance(unified, dict)
        if complete:
            for name, w in unified.items():
                if not isinstance(w, dict):
                    continue
                u = w.get("utilization")
                windows.append({
                    "window": name,
                    # Only the window the CLI named carries its status. The
                    # others are being reported precisely because nothing is
                    # wrong with them.
                    "status": i.status if name == i.rate_limit_type else "allowed",
                    "utilization": float(u) if isinstance(u, (int, float)) else None,
                    "resets_at": w.get("resetsAt"),
                })
        if not windows and i.rate_limit_type:
            # Older CLIs, and any report that arrives without the unified block.
            windows.append({"window": i.rate_limit_type, "status": i.status,
                            "utilization": i.utilization, "resets_at": i.resets_at})
        windows.sort(key=lambda w: w["window"])
        return {
            # The headline, kept for apps that predate the list below.
            "window": i.rate_limit_type, "status": i.status,
            "utilization": i.utilization, "resets_at": i.resets_at,
            "overage_status": i.overage_status,
            "overage_resets_at": i.overage_resets_at,
            "overage_disabled_reason": i.overage_disabled_reason,
            "is_using_overage": bool(raw.get("isUsingOverage")),
            "windows": windows,
            "windows_complete": complete and bool(windows),
        }

    # ── lifecycle ──────────────────────────────────────────────────────────
    def _model(self) -> str:
        alias = self.cfg.model
        return claude_models.resolved(alias) or MODEL_ALIASES.get(alias, alias)

    def _env(self) -> dict[str, str]:
        c = self.cfg
        # The account decides the environment: its config dir, and its key when
        # it was signed in with one. Anything inherited from the daemon's own
        # shell would quietly sign in as somebody else.
        env = {k: v for k, v in os.environ.items() if k not in ACCOUNT_ENV}
        env.update({k: v for k, v in (c.account_env or {}).items() if k in ACCOUNT_ENV})
        if c.account_home:
            env["CLAUDE_CONFIG_DIR"] = c.account_home
        if c.chat_id:
            env["DIVAN_CHAT_ID"] = c.chat_id
            env.update(legacy.chat_env(c.chat_id))
            # its own scratch folder: mktemp, tempfile and the tools land there, not in /tmp
            env["TMPDIR"] = self.scratch_dir()
        env.update(c.extra_env or {})
        if getattr(getattr(self, "brain", None), "memory", False):
            # Hermes's memory is the chat's memory, on either tool (owner,
            # 2 Dec 2026). Claude Code's own would be a second one that Codex
            # never sees and Hermes's review never tidies.
            env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] = "1"
        return env

    def _options(self, fresh: bool = True) -> ClaudeAgentOptions:
        c = self.cfg
        model = self._model()
        env = self._env()
        # every account reads and writes the same memory for this folder
        accounts.share_memory(env.get("CLAUDE_CONFIG_DIR"), c.cwd)
        from .. import agent_memory, hermes
        digest = c.agent_name == agent_memory.DIGEST_ID
        perm_mode = "ask" if digest else (c.perm_mode if c.perm_mode in PERM_MODES else "ask")
        kw: dict[str, Any] = dict(
            env=env,
            cwd=c.cwd,
            model=model,
            permission_mode=PERM_MODES.get(perm_mode, "default"),
            include_partial_messages=True,
            max_buffer_size=32 * 1024 * 1024,   # big tool results (binary Read) must not kill the stream
            disallowed_tools=list(DIGEST_DISALLOWED) if digest else ["AskUserQuestion"],
        )
        if digest:
            kw["strict_mcp_config"] = True
        # In every mode, bypass included: the hook is what stops a destructive
        # command, and it decides for itself what each mode lets through.
        # The CLI gives a hook 600 s unless told otherwise, and cancels it there:
        # the 900 s a request may wait never ran, so a request left unanswered
        # was cut off at ten minutes instead of expiring (30 Oct 2026).
        if digest:
            allowed_digest = {f"mcp__{hermes.SERVER}__memory", "ToolSearch"}
            digest_refusal = "The nightly memory digest may only call the memory tool. Do not retry {tool}."

            async def digest_gate(input_data: dict, tool_use_id: str | None, context: Any) -> dict:
                tool = str(input_data.get("tool_name") or "")
                if tool in allowed_digest:
                    return {}
                return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                               "permissionDecisionReason": digest_refusal.format(tool=tool)}}

            async def digest_ask(tool: str, tool_input: dict, context: Any):
                return PermissionResultAllow() if tool in allowed_digest else PermissionResultDeny(
                    message=digest_refusal.format(tool=tool), interrupt=False)

            kw["hooks"] = {"PreToolUse": [HookMatcher(matcher=None, hooks=[digest_gate])],
                           "PostToolUse": [HookMatcher(matcher=None, hooks=[self._post_tool_hook])],
                           "UserPromptSubmit": [HookMatcher(matcher=None, hooks=[self._prompt_hook])]}
        else:
            kw["hooks"] = {"PreToolUse": [HookMatcher(matcher="|".join(SHELL_TOOLS), hooks=[self._pre_tool_hook],
                                                      timeout=c.approval_timeout_s + 60)],
                           "PostToolUse": [HookMatcher(matcher=None, hooks=[self._post_tool_hook])],
                           "UserPromptSubmit": [HookMatcher(matcher=None, hooks=[self._prompt_hook])]}
        # Context first, then who it is, then house style last so recency works
        # for tone rather than burying it under a large agent prompt.
        append = "\n\n".join(p for p in (c.preamble, c.agent_prompt, c.style) if p)
        if append:
            kw["system_prompt"] = {"type": "preset", "preset": "claude_code"}
            kw["extra_args"] = {PROMPT_FLAG: _prompt_file(append)}
        # The built-in account's agents keep their skills in a plugin folder of
        # this app's (`agents.default_plugin`), not in the person's own
        # settings, so the tool has to be shown it. Only for a chat that runs
        # an agent: every other chat on this account stays as it was.
        if c.agent_prompt and not c.account_home and c.skill_plugin and not digest:
            plugin = agents.default_plugin()
            if plugin:
                kw["plugins"] = [{"type": "local", "path": plugin}]
        if c.mcp_servers:
            servers = ({hermes.SERVER: c.mcp_servers[hermes.SERVER]}
                       if digest and hermes.SERVER in c.mcp_servers else c.mcp_servers)
            if servers:
                kw["mcp_servers"] = {name: {"type": "stdio", **srv} for name, srv in servers.items()}
        effort = model_effort(self.catalog(), c.model, c.effort)
        if effort:
            kw["effort"] = effort
        if c.max_turns:
            kw["max_turns"] = c.max_turns
        if c.max_budget_usd:
            kw["max_budget_usd"] = c.max_budget_usd
        if self._session_id:
            kw["resume"] = self._session_id
        # The CLI runs under a holder of its own, so the daemon can restart
        # without cutting the turn (`held.py`). The SDK starts the relay in
        # its place; the relay finds — or starts — the holder for this chat.
        if c.chat_id and held.enabled():
            kw["cli_path"] = held.relay_script()
            env.update(held.relay_env(c.chat_id, "claude", _real_cli(), fresh, perm_mode=perm_mode))
        if digest:
            kw["can_use_tool"] = digest_ask
        elif perm_mode == "bypass":
            kw.setdefault("extra_args", {})["dangerously-skip-permissions"] = None
        else:
            kw["can_use_tool"] = self._can_use_tool
        return ClaudeAgentOptions(**kw)

    def _review_options(self, server: dict) -> ClaudeAgentOptions:
        """The chat's own options, for a review of it (`review`)."""
        from .. import hermes
        opts = self._options()
        # Its own CLI, not the chat's held one, and none of the relay's environment.
        opts.cli_path, opts.env = _real_cli(), self._env()
        opts.resume, opts.fork_session = self._session_id, True
        opts.max_turns = hermes.REVIEW_MAX_STEPS
        opts.extra_args = {**(opts.extra_args or {}), "no-session-persistence": None}
        # Not the widgets: a review draws nothing for anybody.
        opts.mcp_servers = {**{k: v for k, v in (opts.mcp_servers or {}).items() if k != widgets.SERVER},
                            hermes.SERVER: {"type": "stdio", **server}}
        opts.include_partial_messages = False

        def allowed(tool: str) -> bool:
            return tool.startswith(f"mcp__{hermes.SERVER}__") or tool in REVIEW_READS

        refusal = ("Hermes's review may only read files and call Hermes's skill and memory "
                   "tools. Do not retry {tool}.")

        async def gate(input_data: dict, tool_use_id: str | None, context: Any) -> dict:
            tool = str(input_data.get("tool_name") or "")
            if allowed(tool):
                return {}
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                           "permissionDecisionReason": refusal.format(tool=tool)}}

        async def ask(tool: str, tool_input: dict, context: Any):
            return PermissionResultAllow() if allowed(tool) else PermissionResultDeny(
                message=refusal.format(tool=tool))

        # A hook, because it is asked in every permission mode and before any
        # rule of the person's own settings that would let a tool through.
        opts.hooks = {"PreToolUse": [HookMatcher(matcher=None, hooks=[gate])]}
        if opts.can_use_tool is not None:
            opts.can_use_tool = ask
        return opts

    async def review(self, prompt: str, server: dict) -> list[dict] | None:
        """Hermes's review fork, on Claude Code: the chat's session resumed as
        a copy that is not saved (`fork_session`), asked `prompt`.

        Started with the chat's own options, so that everything before the
        prompt is what the chat's last turn sent and is read from the prompt
        cache rather than paid for again; Hermes keeps its fork's tools the
        same for the same reason (`build_cache_parity_fork`). What the review
        may call is decided where a call is made, as Hermes does it
        (`_review_tool_whitelist`): Hermes's own tools, from `server`, and
        reading files. Everything else is refused, in every permission mode.
        """
        from .. import hermes
        if not self._session_id:
            return None
        opts = self._review_options(server)
        calls: dict[str, tuple[str, Any]] = {}
        messages: list[dict] = []
        client = ClaudeSDKClient(options=opts)

        async def run() -> None:
            await client.connect()
            await client.query(prompt)
            async for msg in client.receive_response():
                if isinstance(msg, ResultMessage):
                    u = msg.usage or {}
                    log.info("hermes review of chat %s: %s cached, %s written, %s new input tokens",
                             self.cfg.chat_id, u.get("cache_read_input_tokens"),
                             u.get("cache_creation_input_tokens"), u.get("input_tokens"))
                    continue
                for b in getattr(msg, "content", None) or []:
                    if isinstance(b, ToolUseBlock):
                        calls[b.id] = (b.name, b.input)
                    elif isinstance(b, ToolResultBlock) and b.tool_use_id in calls:
                        text = b.content if isinstance(b.content, str) else "".join(
                            x.get("text", "") for x in b.content or [] if isinstance(x, dict))
                        name, args = calls[b.tool_use_id]
                        messages.extend(hermes.message_pair(b.tool_use_id, name, args, text))

        try:
            await asyncio.wait_for(run(), hermes.REVIEW_TIMEOUT_S)
        except asyncio.TimeoutError:
            log.warning("hermes review of chat %s ran out of time", self.cfg.chat_id)
            return None
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("hermes review of chat %s failed: %s", self.cfg.chat_id, exc)
            return None
        finally:
            try:
                # The SDK's own shutdown takes up to about twenty seconds
                # before its last resort, a kill: not cut short.
                await asyncio.wait_for(client.disconnect(), timeout=30)
            except Exception:
                pass
        return messages

    async def _ensure_client(self, retry: bool = True) -> ClaudeSDKClient:
        if self._client is not None and self._reader is not None and self._reader.done():
            # The CLI went away while nothing was asking: start a fresh one
            # rather than write into a stream nobody reads.
            await self.close()
        if self._client is None:
            attaching = self._attaching
            try:
                # Taking back a CLI the restart left (no retry) collects its tail
                # even if it has exited; anything else wants a CLI that runs.
                client = await self._connect(fresh=retry)
            except Exception:
                if not (retry and self.survives_restart):
                    raise
                # The held CLI would not answer (`_connect` has stopped it): a
                # fresh one resumes the session from its transcript.
                log.warning("held CLI of %s did not answer; starting a fresh one", self.cfg.chat_id)
                attaching = False
                client = await self._connect()
            self._client = client
            self._cost_baseline = self._initial_cost_baseline(attaching)
            self._inbox = asyncio.Queue(maxsize=256)
            self._reader_error = None
            self._idle_notified = False
            self._spoken = 0
            self._reader = asyncio.create_task(self._read_stream(client))
            log.info("claude client connected cwd=%s model=%s resume=%s",
                     self.cfg.cwd, self.cfg.model, self._session_id)
        return self._client

    async def _prepare(self) -> None:
        """What the chat's agent brings is learned before the options are
        written. Its read-only tools are never asked about: listing skills is
        not something to wake a phone for."""
        for server, tool in await self.attach_agent():
            self._session_allow.add(f"mcp__{server}__{tool}")

    async def _connect(self, fresh: bool = True) -> ClaudeSDKClient:
        """A connected client, or nothing left behind.

        A connect that fails half-way leaves the SDK's reader and the relay
        running, still attached to the held CLI: the CLI then asks its hooks of
        a reader nobody listens to and waits sixteen minutes on each tool call
        (7 Nov 2026). Disconnecting takes the relay away, and a relay leaving
        without a detach marker stops the held CLI with it.
        """
        await self._prepare()
        options = self._options(fresh)
        key = options.env.get(held.ENV_KEY)
        client = ClaudeSDKClient(options=options)
        try:
            await client.connect()
        except Exception:
            # Not on a cancel: that is the daemon going away, and its CLIs stay.
            try:
                await asyncio.wait_for(client.disconnect(), timeout=5)
            except Exception:
                pass
            if key:
                await held.stop(key)
            raise
        self._held_key = key
        return client

    #: The CLI is held outside the daemon: a restart does not end its turn.
    @property
    def survives_restart(self) -> bool:
        return bool(self.cfg.chat_id) and held.enabled()

    def _initial_cost_baseline(self, attaching: bool) -> float:
        """Running total already accounted for on the CLI process just connected.

        A CLI that resumes a session restores that session's running total
        (seen on every chat that came back after its idle CLI was closed), so
        the baseline is the last total recorded in the session being resumed.
        A held CLI taken back after a restart knows its own. A new session
        starts from zero, and a total lower than the baseline later means one
        that did not carry it; `_turn_cost` counts that whole.
        """
        if attaching and self.cfg.chat_id and held.enabled():
            st = held.read_state(self.cfg.chat_id)
            if isinstance(st, dict):
                for k in ("cost_baseline_usd", "cost_usd"):
                    raw = st.get(k)
                    if isinstance(raw, (int, float)) and not isinstance(raw, bool) and raw > 0:
                        return float(raw)
        sid = self._session_id
        if not sid:
            return 0.0
        if self._cost_session == sid:
            return self._cost_baseline
        if self.cfg.cost_baseline_session in (None, sid):
            return float(self.cfg.cost_baseline_usd or 0.0)
        return 0.0

    def _turn_cost(self, raw_total: float | None) -> tuple[float | None, float | None]:
        """Convert the CLI process's cumulative `total_cost_usd` into `(increment, total)`."""
        if raw_total is None or isinstance(raw_total, bool) or not isinstance(raw_total, (int, float)):
            return None, None
        total = float(raw_total)
        inc = total - self._cost_baseline if total >= self._cost_baseline else total
        self._cost_baseline, self._cost_session = total, self._session_id
        return inc, total

    async def attach(self, in_turn: bool, turn_id: str | None = None) -> None:
        """Connect to a CLI a holder kept through a daemon restart.

        With a turn in flight it is claimed before the client exists, as `run`
        does, so what the holder hands over is read as that turn's and not as
        the model speaking unasked; the session then drains it.
        """
        if in_turn:
            self._turn_active = True
            self._attached_turn = True
        self._attaching = True
        try:
            # No second try here: a fresh CLI is not in the turn being taken
            # back. The server resumes the chat from its transcript instead.
            await self._ensure_client(retry=False)
        except Exception:
            self._turn_active = False
            self._attached_turn = False
            raise
        finally:
            self._attaching = False

    async def close(self) -> None:
        key, self._held_key = self._held_key, None
        detach = held.is_detaching()
        # Disconnect first: the SDK stops its own reader as part of it, and
        # cancelling ours out from under it left it tearing down a transport
        # that was already half gone.
        if self._client is not None:
            try:
                await asyncio.wait_for(self._client.disconnect(), timeout=5)
            except Exception as exc:
                log.warning("disconnect failed: %s", exc)
            self._client = None
        # SDK teardown can fail before the relay receives EOF. Only a client
        # that actually connected through a relay owns a holder to stop.
        if key and not detach:
            await held.stop(key)
        if self._reader is not None:
            self._reader.cancel()
            try:
                await self._reader
            except (asyncio.CancelledError, Exception):
                pass
            self._reader = None
        # A turn waiting on the reader must be told the reader is gone. Without
        # this it waits on a queue nobody will fill again and the chat stays
        # "running" for good.
        # Closing discards buffered output; the waiter must always see EOF.
        while not self._inbox.empty():
            self._inbox.get_nowait()
        self._spoken = 0
        self._inbox.put_nowait(_STREAM_BROKEN)
        await self._tasks_gone()

    async def interrupt(self) -> None:
        self._interrupted = True
        if self._client is None:
            return
        try:
            await asyncio.wait_for(self._client.interrupt(), timeout=3)
        except Exception as exc:
            log.warning("interrupt failed (%s); resetting client", exc)
            await self.close()

    # ── the reader ─────────────────────────────────────────────────────────
    async def _read_stream(self, client: ClaudeSDKClient) -> None:
        """Read the CLI for as long as the client lives.

        A turn ends; the stream does not. The CLI speaks without being asked —
        a background agent finishing hands the model a notification and it
        answers — and the SDK parks those messages in a 100-deep buffer. When
        the only reader was the turn loop, nobody emptied that buffer between
        turns: the unasked-for turn sat there until the next question was asked,
        was drained under *that* question, and ended the new turn at the old
        turn's ResultMessage. The real answer then waited for the message after
        it. Every reply after the first background agent arrived one turn late,
        for good, which is exactly what the phone saw.

        So the reader outlives the turn. What it reads with a turn in flight
        belongs to that turn; what it reads with none belongs to a turn the
        model started on its own, and the session is told to open one.
        """
        try:
            async for msg in client.receive_messages():
                if isinstance(msg, SystemMessage):
                    await self._track_task(msg)
                speech = self._starts_a_turn(msg)
                if not self._turn_active and not self._idle_notified and not speech:
                    # Preserve account/session state without retaining idle
                    # housekeeping until somebody opens another turn.
                    if isinstance(msg, RateLimitEvent):
                        await self.emit("limits", self._limits(msg.rate_limit_info), False)
                    elif isinstance(msg, SystemMessage) and msg.subtype == "init":
                        self._session_id = (msg.data or {}).get("session_id") or self._session_id
                    continue
                if speech:
                    self._spoken += 1
                if speech and not self._turn_active and not self._idle_notified and self.on_idle_output:
                    # Start the consumer before a full queue can suspend us.
                    self._idle_notified = True
                    self._pending_notify = asyncio.create_task(self.on_idle_output())
                await self._inbox.put(msg)
            # The stream ended with no error: the CLI is gone all the same. A
            # turn waiting on the inbox must hear it, or it waits for good —
            # a chat sat "running" 19 h with its messages queued (24 Nov 2026).
            self._reader_error = _StreamEnded("the CLI's stream ended")
            await self._tasks_gone()
            await self._inbox.put(_STREAM_BROKEN)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.exception("claude stream reader stopped")
            self._reader_error = exc
            await self._tasks_gone()
            await self._inbox.put(_STREAM_BROKEN)

    async def _track_task(self, msg: Any) -> None:
        """Keep `_tasks` to what the CLI's task frames say is running.

        `task_started` adds one; `task_notification`, or a `task_updated`
        whose status is terminal, removes it. Both ends are needed: a task
        stopped with TaskStop reports only the second (see the SDK's
        TaskUpdatedMessage). A frame that changes nothing tells nobody.
        """
        data = getattr(msg, "data", None) or {}
        sub = getattr(msg, "subtype", "") or data.get("subtype")
        tid = data.get("task_id")
        if not tid:
            return
        if sub == "task_started":
            if tid in self._tasks:
                return
            self._tasks[tid] = {
                "id": str(tid), "kind": str(data.get("task_type") or ""),
                "label": redact(str(data.get("description") or "").strip())[:120],
                "since": time.time(),
            }
        elif sub == "task_notification" or (
                sub == "task_updated"
                and ((data.get("patch") or {}).get("status") if isinstance(data.get("patch"), dict)
                     else None) in _TASK_OVER):
            if self._tasks.pop(tid, None) is None:
                return
        else:
            return
        await self._tasks_changed()

    async def _tasks_gone(self) -> None:
        """What ran in the background ran inside the CLI, and the CLI is gone —
        unless a holder keeps it through a restart, and the tasks with it."""
        if self._tasks and not (self.survives_restart and held.is_detaching()):
            self._tasks.clear()
            await self._tasks_changed()

    def restore_tasks(self, tasks: list[dict]) -> None:
        self._tasks = {t["id"]: t for t in tasks if t.get("id")}

    async def _tasks_changed(self) -> None:
        cb = self.on_tasks
        if cb is None:
            return
        try:
            await cb(list(self._tasks.values()))
        except Exception:
            log.exception("reporting background tasks failed")

    @staticmethod
    def _starts_a_turn(msg: Any) -> bool:
        """Whether this message is the model actually saying something.

        A connection emits housekeeping — hook events, `init`, rate-limit
        notices — and a finished turn is followed by more of it. None of that
        is a turn. Opening one for it produced an empty turn that then waited
        for a ResultMessage nobody was going to send, and the chat sat on
        "running" for good.

        Neither is a background agent. Its messages ride this same stream,
        tagged with the tool call that spawned it, and they keep coming long
        after the turn that launched it has ended — which is exactly when a
        chat has no turn in flight. The drain loop already skips anything
        carrying a `parent_tool_use_id`; counting it as speech here opened a
        continuation turn that then skipped every message it had been opened
        for and waited on a ResultMessage that belonged to no one. An idle
        ceiling does not save it either: a chatty helper resets the clock with
        every message, so the turn hangs for as long as the helper talks.
        """
        if getattr(msg, "parent_tool_use_id", None):
            return False
        if isinstance(msg, (AssistantMessage, UserMessage)):
            return True
        if isinstance(msg, StreamEvent):
            return msg.event.get("type") in (
                "message_start", "content_block_start", "content_block_delta")
        return False

    def _working(self) -> bool:
        return self._asking > 0 or self._open_tools > 0

    async def _iter_inbox(self, idle_timeout: float | None = None):
        """The messages of one turn, taken from the one reader.

        `idle_timeout` ends the turn when the stream falls completely silent
        for that long. Only a continuation sets it; see _CONTINUATION_IDLE_S.
        """
        silent_since = time.monotonic()
        while True:
            if idle_timeout is None:
                msg = await self._inbox.get()
            else:
                try:
                    msg = await asyncio.wait_for(self._inbox.get(), idle_timeout)
                except asyncio.TimeoutError:
                    quiet = time.monotonic() - silent_since
                    if self._asking > 0:
                        log.info("continuation quiet %.0fs, an approval is pending; waiting", quiet)
                        continue
                    if self._open_tools > 0 and quiet < _CONTINUATION_TOOL_CEILING_S:
                        log.info("continuation quiet %.0fs, a tool is open; waiting", quiet)
                        continue
                    log.warning("continuation turn idle for %.0fs; ending it", quiet)
                    return
            silent_since = time.monotonic()
            if msg is _STREAM_BROKEN:
                raise RuntimeError(f"stream closed: {self._reader_error}"
                                   if self._reader_error else "stream closed")
            if self._starts_a_turn(msg):
                self._spoken = max(0, self._spoken - 1)
            yield msg

    def has_pending(self) -> bool:
        """The model has said something nobody has opened a turn for yet.

        Only speech counts. A finished turn is followed by housekeeping — hook
        events, `init`, rate-limit notices, the tail stream events of the reply
        that just ended — and all of it lands in the same inbox. Reading "the
        queue is not empty" as "the model spoke" opened a continuation turn
        after almost every turn, and that turn then waited on a ResultMessage
        nobody was going to send. The session stayed busy for good and every
        message typed afterwards was queued behind a turn that never ended.
        """
        return self._spoken > 0

    # ── the turn ───────────────────────────────────────────────────────────
    async def _query_delivery(self, client, prompt: str, *, delivery_id: str | None = None) -> None:
        identity = delivery_id or self.delivery_id
        if identity is None:
            await client.query(prompt)
            return

        async def message():
            yield {"type": "user", "uuid": identity,
                   "message": {"role": "user", "content": prompt},
                   "parent_tool_use_id": None}

        await client.query(message())
        if delivery_id is None:
            self.submitted_delivery_id = identity

    async def run(self, prompt: str, attachments: list[dict] | None = None) -> TurnResult:
        # Claimed before the client exists: connecting emits hook events and
        # `init` straight away, and a reader that saw those with no turn in
        # flight would report the connection itself as something the model had
        # said unasked.
        self._turn_active = True
        interrupted = self._interrupted
        self._interrupted = False
        if interrupted:
            # Stop leaves background replies on the old stream. They carry no
            # query identity and may arrive even after the next query, so an
            # inbox flush cannot separate them. Resume on a fresh connection
            # after the interrupted turn has finished draining.
            await self.close()
        client = await self._ensure_client()
        started = time.monotonic()

        if self._interrupted or (self.stop_event is not None and self.stop_event.is_set()):
            self._turn_active = False
            return TurnResult(self._session_id, None, None, None, None, stop_reason="interrupted")

        if attachments:
            prompt = f"{prompt}\n\n{describe_attachments(attachments)}"

        try:
            await self._query_delivery(client, prompt)
        except Exception as first:
            # The CLI died while the chat sat idle — killed from outside, most
            # often. The session is on disk: connect again and ask once more
            # before calling it a failure.
            log.warning("query failed (%s); reconnecting and asking again", first)
            await self.close()
            try:
                client = await self._ensure_client()
                if self._interrupted or (self.stop_event is not None and self.stop_event.is_set()):
                    self._turn_active = False
                    return TurnResult(self._session_id, None, None, None, None, stop_reason="interrupted")
                await self._query_delivery(client, prompt)
            except Exception as exc:
                self._turn_active = False
                await self.close()
                return TurnResult(self._session_id, None, None, None, None, True, f"query failed: {exc}")

        return await self._drain(started)

    async def steer(self, prompt: str, attachments: list[dict] | None = None) -> bool | str:
        # Only into a turn this provider is draining: with none in flight the
        # CLI would open a turn nobody is reading, and the message belongs in
        # the session's queue instead. The CLI delivers it right after the
        # tool call in progress returns, inside the same turn — one
        # ResultMessage still ends it (measured: sent at 6.5 s into a chain of
        # sleeps, answered at 9.1 s, num_turns=2, one result).
        if not self._turn_active or self._client is None or self._interrupted:
            return False
        if attachments:
            prompt = f"{prompt}\n\n{describe_attachments(attachments)}"
        identity = str(uuid.uuid4())
        try:
            await self._query_delivery(self._client, prompt, delivery_id=identity)
        except Exception as exc:
            log.warning("steer failed, queueing instead: %s", exc)
            return False
        return identity

    async def run_continuation(self) -> TurnResult:
        """Drain a turn the model began on its own. Nothing is asked of it."""
        self._turn_active = True
        await self._ensure_client()
        self._interrupted = False
        # A turn carried over a restart is a real turn, not the model talking
        # unasked: it ends at its ResultMessage, however long its tools take.
        attached, self._attached_turn = self._attached_turn, False
        return await self._drain(time.monotonic(),
                                 idle_timeout=None if attached else _CONTINUATION_IDLE_S)

    async def _drain(self, started: float,
                     idle_timeout: float | None = None) -> TurnResult:
        self._turn_active = True
        self._idle_notified = False
        self._open_tools = 0
        try:
            return await self._drain_turn(started, idle_timeout)
        finally:
            self._turn_active = False
            self._open_tools = 0

    async def _drain_turn(self, started: float,
                          idle_timeout: float | None = None) -> TurnResult:
        segment = 0
        tokens_done = 0      # output tokens from assistant messages already finished
        tokens_cur = 0       # ...and the one being generated
        ctx_tokens = 0       # how much of the window the last request filled
        open_tools = 0       # tool calls started but not yet answered
        last_progress = 0.0
        seg_text: list[str] = []
        # A text block is whole only at content_block_stop. Flushing before that
        # cut sentences — and words — in half ("olar" | tool card | "ak"), because
        # a tool call arriving mid-sentence used to end the segment where the
        # stream happened to be. Text is now emitted when the model finishes it.
        text_open = False
        msg_streamed = False   # this message delivered its text as deltas
        # Tool cards that showed up while a text block was still open. The SDK can
        # hand over a parsed AssistantMessage before the raw deltas behind it have
        # all arrived, so a tool call is not proof that the sentence in front of it
        # is finished. They wait here and go out in order once the text closes.
        pending_tools: list[dict] = []
        # How many tools each background agent has run. A `Task`/`Agent` tool
        # spawns an agent that talks on this same stream, and everything it says
        # carries the id of the tool call that started it. Its chatter is
        # reported under that id instead of being written into the conversation.
        sub_tools: dict[str, int] = {}

        async def sub_activity(parent: str, tool: str | None = None, text: str | None = None) -> None:
            """What a background agent is up to, addressed to its tool card.

            Deliberately not persisted: it is a progress indicator, not part of
            the conversation. The agent's actual answer arrives as the tool's
            result, which is persisted like any other.
            """
            if tool:
                sub_tools[parent] = sub_tools.get(parent, 0) + 1
            await self.emit("agent.activity", {
                "id": parent, "tools": sub_tools.get(parent, 0),
                "tool": tool, "text": redact((text or "").strip())[:200],
            }, False)

        async def flush_segment() -> None:
            """Emit whatever text has been collected as one assistant message.

            Silent when there is nothing to say, and the segment number only
            moves when something was actually sent — the phone keys its live
            buffer by that number and a gap would strand what it is typing.
            """
            nonlocal segment, seg_text
            text = "".join(seg_text).strip()
            seg_text = []
            if not text:
                return
            await self.emit("message.assistant", {"segment": segment, "text": redact(text)}, True)
            segment += 1

        async def release_tools() -> None:
            nonlocal pending_tools
            for payload in pending_tools:
                await self.emit("tool.use", payload, True)
            pending_tools = []

        async def progress(force: bool = False) -> None:
            nonlocal last_progress
            now = time.monotonic()
            if not force and now - last_progress < 0.4:
                return
            last_progress = now
            await self.emit("turn.progress", {
                "output_tokens": tokens_done + tokens_cur,
                "open_tools": open_tools,
                # How full the conversation is, as of the request in flight.
                # Absent until the first message of the turn has started.
                **({"context_tokens": ctx_tokens} if ctx_tokens else {}),
            }, False)

        result: ResultMessage | None = None
        auth_failed = False
        try:
            async for msg in self._iter_inbox(idle_timeout):
                # A background agent's messages ride this same stream, tagged
                # with the tool call that spawned it. Letting them through was
                # what put a helper's English "Now let me validate both files"
                # into the middle of the conversation — and, because a helper
                # only gets to speak when the stream next moves, put it there
                # one turn late, under whatever had just been asked. Worse, a
                # helper's `message_start` reset the main message's streaming
                # flag, so the real answer could be written out twice.
                parent = getattr(msg, "parent_tool_use_id", None)

                if isinstance(msg, StreamEvent):
                    if parent:
                        continue
                    ev = msg.event or {}
                    et = ev.get("type")
                    if et == "message_start":
                        tokens_done += tokens_cur
                        tokens_cur = 0
                        msg_streamed = False
                        # What this request was sent with is how full the
                        # conversation is: the new input, plus everything read
                        # from or written to the cache, which is the rest of
                        # the transcript. The turn's own `usage` cannot say
                        # this — it adds every request of the turn together,
                        # and a turn of forty tool calls reads as forty
                        # conversations' worth.
                        u = (ev.get("message") or {}).get("usage") or {}
                        seen = sum(int(u.get(k) or 0) for k in (
                            "input_tokens", "cache_read_input_tokens",
                            "cache_creation_input_tokens"))
                        if seen:
                            ctx_tokens = seen
                        await progress(force=True)
                    elif et == "message_delta":
                        u = ev.get("usage") or {}
                        if u.get("output_tokens") is not None:
                            tokens_cur = int(u["output_tokens"])
                            await progress()
                    if et == "content_block_start":
                        if (ev.get("content_block") or {}).get("type") == "text":
                            text_open = True
                    elif et == "content_block_stop":
                        # The model is done writing this block: now it can be sent
                        # whole, whatever the tool calls around it are doing.
                        if text_open:
                            text_open = False
                            await flush_segment()
                            await release_tools()
                    elif et == "content_block_delta":
                        d = ev.get("delta") or {}
                        if d.get("type") == "text_delta" and d.get("text"):
                            seg_text.append(d["text"])
                            msg_streamed = True
                            await self.emit("text.delta", {"segment": segment, "text": d["text"]}, False)
                        elif d.get("type") == "thinking_delta" and d.get("thinking"):
                            await self.emit("thinking.delta", {"text": d["thinking"]}, False)
                    continue

                if isinstance(msg, RateLimitEvent):
                    # What is left of the plan's windows. The CLI sends this on
                    # every turn, not only when a limit is close: the headline
                    # fields describe whichever window it is warning about, and
                    # `unifiedWindows` carries a percentage for every window
                    # there is. Reading only the headline was why the ring stayed
                    # empty — on an ordinary turn the headline has no percentage
                    # at all, and the one window it names is not the whole plan.
                    i = msg.rate_limit_info
                    await self.emit("limits", self._limits(i), False)
                    continue
                if isinstance(msg, SystemMessage):
                    if getattr(msg, "subtype", "") == "init":
                        sid = (getattr(msg, "data", None) or {}).get("session_id")
                        if sid:
                            self._session_id = sid
                    continue

                if isinstance(msg, AssistantMessage):
                    if not parent and getattr(msg, "error", None) == "authentication_failed":
                        # The CLI's own "Failed to authenticate" written as a
                        # reply. Kept off the timeline: the session tries the
                        # turn again on a fresh process or another sign-in, and
                        # only says so if none of that works.
                        auth_failed = True
                        continue
                    if not parent and getattr(msg, "error", None) == "rate_limit":
                        # "You've hit your weekly limit", written as a reply.
                        # Kept off the timeline for the same reason: the pool
                        # hands the turn to another sign-in, and when nothing
                        # takes it the session shows the result's own error.
                        continue
                    if parent:
                        for block in msg.content or []:
                            if isinstance(block, TextBlock) and block.text.strip():
                                await sub_activity(parent, text=block.text)
                            elif isinstance(block, ToolUseBlock):
                                await sub_activity(parent, tool=block.name)
                        continue
                    for block in msg.content or []:
                        if isinstance(block, TextBlock):
                            # Fallback when no deltas streamed for this message.
                            # Keyed on the message, not on the flush counter: the
                            # text block has usually been flushed by now, and
                            # asking "has anything been flushed?" would re-add it.
                            if not msg_streamed and block.text:
                                seg_text.append(block.text)
                                await self.emit("text.delta", {"segment": segment, "text": block.text}, False)
                        elif isinstance(block, ToolUseBlock):
                            open_tools += 1
                            self._open_tools = open_tools
                            await progress(force=True)
                            # A widget's input is the card: a draft cut at 3000
                            # characters would be copied cut.
                            drawn = block.name.startswith(f"mcp__{widgets.SERVER}__")
                            payload = {"id": block.id, "tool": block.name,
                                       "input": block.input if drawn else _trim(block.input)}
                            if text_open:
                                pending_tools.append(payload)
                            else:
                                await flush_segment()
                                await self.emit("tool.use", payload, True)
                        elif isinstance(block, ThinkingBlock):
                            pass
                    continue

                if isinstance(msg, UserMessage):
                    if parent:
                        # Its matching tool.use was never sent, so a result here
                        # would be a card with nothing to attach to.
                        continue
                    content = msg.content
                    if isinstance(content, list):
                        for block in content:
                            if isinstance(block, ToolResultBlock):
                                open_tools = max(0, open_tools - 1)
                                self._open_tools = open_tools
                                await progress(force=True)
                                # The tool has already run, so its card is due even
                                # if the stream has not closed the text yet.
                                await release_tools()
                                await self.emit("tool.result", {
                                    "id": block.tool_use_id,
                                    "output": redact(_result_text(block.content), keep=4000),
                                    "is_error": bool(block.is_error),
                                }, True)
                    continue

                if isinstance(msg, ResultMessage):
                    result = msg
                    break
        except Exception as exc:
            log.exception("receive loop failed")
            await flush_segment()
            await release_tools()
            await self.close()
            killed = (not self._interrupted
                      and (isinstance(self._reader_error, _StreamEnded)
                           or getattr(self._reader_error, "exit_code", None) in KILLED_EXIT_CODES))
            return TurnResult(self._session_id, None, None, None, None, True, f"stream failed: {exc}",
                              killed=killed)

        await flush_segment()
        await release_tools()
        if result is None:
            if self._interrupted:
                return TurnResult(self._session_id, None, None, int((time.monotonic() - started) * 1000), None,
                                  False, None, "interrupted")
            return TurnResult(self._session_id, None, None,
                              int((time.monotonic() - started) * 1000), None, True, "no result")
        if result.session_id:
            self._session_id = result.session_id
        err = None
        cost_usd, cost_total_usd = self._turn_cost(result.total_cost_usd)
        if result.is_error and self._interrupted:
            # An interrupted turn is not a failure; report it as a normal stop.
            usage = result.usage if result.usage and any(result.usage.values()) else None
            return TurnResult(self._session_id, cost_usd, usage, result.duration_ms,
                              result.num_turns, False, None, "interrupted",
                              cost_total_usd=cost_total_usd)
        if result.is_error:
            err = result.result or (result.errors[0] if result.errors else "unknown error")
            auth_failed = auth_failed or is_auth_failure(err)
        return TurnResult(
            session_id=self._session_id,
            cost_usd=cost_usd,
            cost_total_usd=cost_total_usd,
            usage=_with_context(result.usage, ctx_tokens,
                                getattr(result, "model_usage", None)),
            duration_ms=result.duration_ms,
            num_turns=result.num_turns,
            is_error=bool(result.is_error),
            error=err,
            stop_reason=result.stop_reason,
            auth_failed=bool(result.is_error) and auth_failed,
        )


def _with_context(usage: dict | None, ctx_tokens: int, model_usage) -> dict | None:
    """The turn's usage, with how full the conversation is written into it.

    Two numbers ride along: `context_tokens`, the size of the last request the
    turn made, and `context_window`, what the model that answered can hold. The
    window is read off the tool's own per-model report rather than a table kept
    here — the same model has had two windows, and which one a session got is
    the tool's to say. Where several models answered (a helper on a smaller
    one) the largest window is the main thread's.

    Carried inside `usage` because that is what every client already stores
    with the turn: a field of its own would be one an older app drops.
    """
    if not ctx_tokens:
        return usage
    out = dict(usage or {})
    out["context_tokens"] = int(ctx_tokens)
    windows = []
    for row in (model_usage or {}).values():
        try:
            win = int((row or {}).get("contextWindow") or 0)
        except (TypeError, ValueError, AttributeError):
            win = 0
        if win:
            windows.append(win)
    if windows:
        out["context_window"] = max(windows)
    return out


def describe_attachments(attachments: list[dict]) -> str:
    """Files are passed by path; Claude Code reads images itself. Audio comes with a
    transcript (already in the user text); video can be sampled with ffmpeg."""
    lines = ["Attachments (files uploaded from the phone; read them with the Read tool as needed):"]
    for a in attachments:
        if not a.get("path"):
            continue
        kind = a.get("kind") or "file"
        extra = ""
        if kind == "audio":
            extra = " (voice message; its transcript is the user's message text above)"
        elif kind == "image" and attachmod.original_note(a):
            extra = f" ({attachmod.original_note(a)})"
        elif kind == "video":
            extra = " (video; extract frames with `ffmpeg -i <path> -vf fps=1 frame_%03d.png` if you need to look at it)"
        lines.append(f"- [{kind}] {a['path']}{extra}")
    return "\n".join(lines)


def _trim(inp: dict | None, limit: int = 3000) -> dict:
    out: dict = {}
    for k, v in (inp or {}).items():
        if isinstance(v, str) and len(v) > limit:
            out[k] = v[:limit] + f"… (+{len(v) - limit})"
        else:
            out[k] = v
    return out


def _result_text(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    parts = []
    for c in content:
        if isinstance(c, dict) and c.get("type") == "text":
            parts.append(c.get("text", ""))
    return "\n".join(parts)


# A destructive reason that names one path ends in it; see security.py.
_PATH_RULES = ("rm -r outside the chat's folder: ", "find … -delete outside the chat's folder: ")


def _reason_path(reason: str | None) -> tuple[str, Path] | None:
    """The rule and the path a reason names, when the path is one place: an
    absolute path with no `..` in it, as the guard writes it once resolved."""
    if not reason:
        return None
    for rule in _PATH_RULES:
        i = reason.find(rule)
        if i >= 0:
            raw = reason[i + len(rule):].strip()
            try:
                path = Path(raw).expanduser()
            except Exception:
                return None
            if not path.is_absolute() or ".." in path.parts or os.path.normpath(raw) != raw:
                return None
            return rule, path
    return None


def _reason_folder(reason: str | None) -> tuple[str, str] | None:
    """The (rule, folder) an "allow for this chat" on this reason extends to.

    Only a folder deep enough to be one project's own: the home folder, a
    direct child of it (~/projects, ~/Library) or anything shallower than that
    outside home stays per-path, or one yes would cover half the disk.
    """
    rp = _reason_path(reason)
    if not rp:
        return None
    rule, path = rp
    folder = path.parent
    home = Path(os.path.realpath(Path.home()))
    if folder == home or folder in home.parents:
        return None
    if home in folder.parents:
        if len(folder.relative_to(home).parts) < 2:
            return None
    elif len(folder.parts) < 4:          # "/", "a", "b", "c"
        return None
    return rule, str(folder)
