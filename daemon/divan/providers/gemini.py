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
notification. The chat's model is `session/set_model`, its mode
`session/set_mode`, and Divan's instructions ride in `_meta.antigravity.
systemPrompt.append`.

What would let a tool run without coming to Divan is shut: an account's agy
settings ask before every edit and command (`accounts.AGY_SETTINGS`), each
session is put in the chat's mode as it opens (agy's own default is "Auto",
which answers for itself, and a resumed session keeps the mode it was saved
with), and agy is not started in a folder whose own agy hooks, plugins or MCP
servers would run code or answer a tool call (`agy_customizations`).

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
import shlex
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from ..errors import Err
from ..security import asked, destructive_reason, prints_secret, redact
from .. import accounts as acct, legacy, preamble as preamble_mod, tools, widgets
from .. import attachments as attachmod
from ..config import machine_home, owner_only, resolve_home
from .base import Provider, ProviderConfig, TurnResult, is_auth_failure, person_language
from .strength import version

log = logging.getLogger("rac.gemini")

# perm_mode -> agy's session mode, set on every session as it opens
# (`_set_mode`). Divan's own names, so the pickers label them as they do
# Claude's. Everything but plan is agy's "default", where it asks before every
# edit and command (its settings say so, accounts.AGY_SETTINGS): so each one
# comes to the daemon, which answers it itself where the mode says so
# (`_decide`), after the destructive list and the computer's Claude hooks.
# agy's own "accept-edits" and "auto" would answer those itself. Its "plan"
# plans before it acts rather than not acting, so `_decide` refuses all but
# looking in it besides.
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
# Gemini's families, strongest first, for the pickers (`strength.py`): `agy
# models` gives names only. agy 1.5.25's changelog runs its `pro` subagent on
# Argon and hands an Orchestrator's plan to Hydrogen to carry out; between them
# the names follow their elements, heavier stronger. An id is
# `gemini-<version>-<family>-<thinking level>`, and within a version the
# deeper level is the stronger. Orchestrator rows are a pairing of two models,
# not one, and stay unranked.
FAMILIES = ("argon", "neon", "carbon", "hydrogen")
LEVELS = ("low", "medium", "high", "xhigh")
_ID = re.compile(r"gemini-(\d+(?:\.\d+)*)-([a-z]+)(?:-([a-z]+))?")

# A refusal for quota is held as the sign-in's 5-hour window being spent for an
# hour; `agy usage` (usage.py) puts the real figures and reset times over it
# the next time it is asked.
QUOTA_HOLD_S = 3600
# How long agy may take to answer `initialize`. A binary macOS holds at a
# "downloaded from the internet, open?" prompt never answers, and a chat must
# say so rather than wait for ever.
START_TIMEOUT_S = 30

# Automatic recovery and silence watchdog limits for `agy acp` turns.
# Kept at module scope so tests can monkeypatch them without sleeping.
MAX_GUARD_RECOVERIES = 2
MAX_INLINE_ERROR_RETRIES = 3
INLINE_ERROR_BACKOFF_S = 0.5
POST_REFUSAL_STALL_S = 30.0
OPEN_TOOL_SILENCE_S = 1800.0
IDLE_TURN_SILENCE_S = 300.0
CANCEL_GRACE_S = 5.0
TEXT_FLUSH_IDLE_S = 3.0

TRANSIENT_INLINE_CODES = frozenset({404, 408, 500, 502, 503, 504})
TRANSIENT_INLINE_STATUSES = frozenset({
    "NOT_FOUND",
    "REQUEST_TIMEOUT",
    "INTERNAL",
    "INTERNAL_SERVER_ERROR",
    "BAD_GATEWAY",
    "UNAVAILABLE",
    "SERVICE_UNAVAILABLE",
    "DEADLINE_EXCEEDED",
    "GATEWAY_TIMEOUT",
    "ABORTED",
    "UNKNOWN",
})
INLINE_RETRY_CONTINUATION_PROMPT = (
    "[Divan] Your previous model request in this turn failed with a transient Gemini API error "
    "after work in the turn had already started. Nobody asked anything new. Carry on from where "
    "the turn stopped without repeating completed work, and do not mention this note unless it "
    "matters for the person."
)
_INLINE_API_ERROR_RE = re.compile(
    r"⚠[\ufe0e\ufe0f]?[ \t]+([A-Z][A-Z0-9_]+)[ \t]+\(code[ \t]+(\d{3})\):[ \t]*(.*)",
    re.S,
)
_INLINE_API_ERROR_PREFIX_RE = re.compile(
    r"⚠[\ufe0e\ufe0f]?(?:[ \t]+(?:[A-Z][A-Z0-9_]*(?:[ \t]+(?:\((?:c(?:o(?:d(?:e(?:[ \t]+\d{0,3}\)?)?)?)?)?)?)?)?)?)?"
)
_BLANK_LINE_RE = re.compile(r"\n[ \t]*\r?\n")


@dataclass(frozen=True)
class _InlineApiError:
    status: str
    code: int
    detail: str
    banner: str


class GeminiError(RuntimeError):
    def __init__(self, error: dict):
        raw_msg = str(error.get("message") or "")
        super().__init__(raw_msg or "Gemini request failed")
        self.code = error.get("code")
        self.status = str(error.get("status") or "").upper()
        # -32000 is the protocol's "authentication required", the answer to a
        # session opened on a sign-in that is gone. A 403 is a refusal of one
        # thing, not a lost sign-in, unless the message itself names expired or
        # invalid credentials.
        self.auth_failed = (
            self.code in (-32000, 401)
            or self.status == "UNAUTHENTICATED"
            or is_auth_failure(raw_msg)
        )
        message = raw_msg.lower()
        self.quota = not self.auth_failed and (
            self.code == 429
            or self.status == "RESOURCE_EXHAUSTED"
            or "quota" in message
            or "resource_exhausted" in message
            or "rate limit" in message
        )


def _parse_inline_api_error(raw: str) -> _InlineApiError | None:
    """Parse a standalone `agy` inline API error banner (`⚠ STATUS (code NNN): ...`).

    Matches only when the entire stripped assistant segment is that error banner,
    never normal prose that quotes or mentions it.
    """
    stripped = raw.strip()
    if not stripped or len(stripped) > 2000:
        return None
    if "```" in stripped or _BLANK_LINE_RE.search(stripped):
        return None
    m = _INLINE_API_ERROR_RE.fullmatch(stripped)
    if m is None:
        return None
    status = m.group(1)
    code = int(m.group(2))
    if not (400 <= code <= 599):
        return None
    detail = (m.group(3) or "").strip()
    return _InlineApiError(status=status, code=code, detail=detail, banner=stripped)


def _holds_inline_api_error(raw: str) -> bool:
    """Whether `raw` is (or is streaming the prefix of) a standalone inline error banner."""
    stripped = raw.strip()
    if not stripped:
        return False
    return (
        _parse_inline_api_error(stripped) is not None
        or _INLINE_API_ERROR_PREFIX_RE.fullmatch(stripped) is not None
    )


def _is_transient_inline_error(banner: _InlineApiError, exc: GeminiError) -> bool:
    if exc.auth_failed or exc.quota:
        return False
    if banner.code in (400, 401, 403, 429) or banner.status in (
        "UNAUTHENTICATED",
        "PERMISSION_DENIED",
        "RESOURCE_EXHAUSTED",
        "INVALID_ARGUMENT",
        "FAILED_PRECONDITION",
        "OUT_OF_RANGE",
        "UNIMPLEMENTED",
    ):
        return False
    return banner.code in TRANSIENT_INLINE_CODES or banner.status in TRANSIENT_INLINE_STATUSES


SIGNED_OUT = {"code": -32000, "message": "this Gemini account's Google sign-in is gone; sign it in again"}


def _auth_failed(error) -> bool:
    return bool(getattr(error, "auth_failed", False)) or (
        error.__cause__ is not None and _auth_failed(error.__cause__))


def _default_model() -> str:
    return FALLBACK_MODELS[0]["id"]


def _probe_dir() -> Path | None:
    """An owner-only folder in the daemon's home for `agy` commands that run
    outside a chat (`agy models`)."""
    try:
        home = resolve_home()
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
        owner_only(home, 0o700)
        work = home / "probe"
        work.mkdir(mode=0o700, parents=True, exist_ok=True)
        owner_only(work, 0o700)
        if hasattr(os, "getuid"):
            st = work.stat()
            if st.st_uid != os.getuid() or (st.st_mode & 0o077):
                return None
    except OSError:
        return None
    if agy_customizations(str(work)):
        return None
    return work


async def live_models(account: acct.Account | None = None, timeout: float = 30) -> list[dict] | None:
    """`agy models` for a signed-in account: no model turn. Its Gemini models
    only, each with its thinking level in its id: the Claude models agy also
    has are on a quota of their own, and Divan runs Claude itself. None if agy
    is missing, signed out or slow."""
    global _live_models
    cli = await tools.find_cli_async("gemini")
    if not cli or account is None:
        return None
    work = _probe_dir()
    if work is None:
        log.warning("agy models skipped: private probe folder is unavailable")
        return None
    proc = await asyncio.create_subprocess_exec(
        cli, "models", cwd=str(work), env={**acct.agy_env(account), "TMPDIR": str(work)},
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


# What a tool call's raw arguments name a command, its folder, a file, what a
# command is sent and an MCP tool by. agy's own: run_command {CommandLine,
# Cwd}, write_file {Path, Content}, send_command_input {Input}.
COMMAND_KEYS = ("CommandLine", "command", "cmd")
DIR_KEYS = ("Cwd", "cwd", "dir_path", "directory", "working_directory")
PATH_KEYS = ("TargetFile", "AbsolutePath", "Path", "FilePath", "File", "NotebookPath", "SourcePath",
             "DestinationPath", "Source", "Destination", "SearchPath", "DirectoryPath", "SearchDirectory",
             "file_path", "path", "target_file")
INPUT_KEYS = ("Input", "Code", "Script", "Javascript", "input", "code")
URL_KEYS = ("Url", "URL", "url")
MCP_KEYS = (("ServerName", "server_name", "Server", "server"), ("ToolName", "tool_name", "Tool", "tool"))
MCP_TOOLS = frozenset({"mcp", "mcp_tool", "call_mcp_tool", "use_mcp_tool"})
# agy's tools that run something, and those that change a file, by name, for a
# call whose kind does not say so.
COMMAND_TOOLS = frozenset({"run_command", "send_command_input", "run_workflow", "notebook_execution",
                           "execute_browser_javascript"})
FILE_TOOLS = frozenset({"write_to_file", "write_file", "edit_file", "replace_file_content",
                        "multi_replace_file_content", "sed_file", "notebook_edit"})
WRITE_TOOLS = frozenset({"write_to_file", "write_file"})
TOOL_EXEC_KEYS: dict[str, tuple[str, ...]] = {
    "run_command": ("CommandLine",),
    "send_command_input": ("Input",),
    "run_workflow": ("Script", "ScriptPath"),
    "notebook_execution": ("Code", "Script", "Input"),
    "execute_browser_javascript": ("Javascript", "Code", "Script"),
}
TOOL_DIR_KEYS: dict[str, tuple[str, ...]] = {
    "run_command": ("Cwd",),
    "run_workflow": ("Cwd",),
}
TOOL_FILE_KEYS: dict[str, tuple[str, ...]] = {
    "write_file": ("Path",),
    "edit_file": ("Path",),
    "write_to_file": ("TargetFile", "Path"),
    "replace_file_content": ("TargetFile", "Path"),
    "multi_replace_file_content": ("TargetFile", "Path"),
    "sed_file": ("TargetFile", "Path"),
    "notebook_edit": ("NotebookPath", "TargetFile", "Path"),
}
_ALL_EXEC_KEYS = frozenset({*COMMAND_KEYS, *INPUT_KEYS, "ScriptPath"})
_ALL_FILE_KEYS = frozenset(PATH_KEYS)
_ALL_MCP_KEYS = frozenset({*MCP_KEYS[0], *MCP_KEYS[1]})
# Tools that launch asynchronous background work and return immediately while
# keeping the ACP turn open waiting for a reactive wakeup notification.
BACKGROUND_WAKE_TOOLS = frozenset({"invoke_subagent", "schedule", "run_workflow", "swarm"})
_SCHEDULE_TITLE_RE = re.compile(r"\bschedule\b[^(]*\((\d+(?:\.\d+)?)\s*([smhd]?)\)", re.I)
_UNIT_SECONDS = {"": 1.0, "s": 1.0, "m": 60.0, "h": 3600.0, "d": 86400.0}
# The kinds of call that only look. They pass without the hooks, which guard
# what acts; everything else is judged by them, with what it acts on.
LOOK_KINDS = ("read", "search", "fetch", "think")
# Where agy finds a workspace's own customizations: these folders, in the
# chat's folder and each one above it up to the repository's root. Rules and
# skills there only add text; these run code of their own as the session
# starts or a tool is called (hooks, a plugin's hooks and MCP servers, MCP
# servers), and a hook may answer a tool call itself, past Divan.
AGY_CUSTOM_DIRS = (".agents", ".agent", "_agents", "_agent")
AGY_CODE_FILES = ("hooks.json", "plugins.json", "plugins", "mcp_config.json", "mcp.json")
_AGY_FILE_PARTS = frozenset({*AGY_CUSTOM_DIRS, ".gemini", "antigravity-cli", "antigravity-oauth-token"})
# A command that names an agy account's own folder: a hook or MCP server
# written there would run in every later session on the account. Non-path
# substrings like `rac.gemini` or `rac\.gemini` must not match `.gemini`.
AGY_DIR_RE = re.compile(
    r"(?:^|(?<=[\s'\"=:/~;|&({}<>`,])|\$[A-Za-z_][A-Za-z0-9_]*|\$\([^)]*\))\\*"
    r"(?:\[\.\]gemini(?:\b|$)|\.(?:gemini(?:\b|$)|gem[*?\[{]|g[*?\[{][A-Za-z0-9*?\[\]{}-]*mini"
    r"|[*?\[][A-Za-z0-9*?\[\]-]*emini))"
    r"|antigravity-(?:cli|oauth-token)"
    r"|accounts/gemini-",
    re.IGNORECASE,
)
_ANSI_C_STR_RE = re.compile(r"\$'((?:\\.|[^'\\])*)'")
_ANSI_C_ESC_RE = re.compile(
    r"\\(?:x([0-9a-fA-F]{1,2})|u([0-9a-fA-F]{1,4})|U([0-9a-fA-F]{1,8})|([0-7]{1,3})|(.))"
)
_QUICK_ASSIGN_RE = re.compile(r"(?:^|[\s;|&])([A-Za-z_][A-Za-z0-9_]*)=([^\s;|&'\"]+|'[^']*'|\"[^\"]*\")")
_QUICK_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)")
_ASSIGN_NAME_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=")
_SIMPLE_BRACE_VAR_RE = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_SIMPLE_VAR_RE = re.compile(r"^\$([A-Za-z_][A-Za-z0-9_]*)")
_BARE_READ_CMDS = frozenset({"cat", "head", "tail", "ls", "stat", "wc", "grep", "rg", "file"})
_SAFE_COMPANION_CMDS = frozenset({
    "ps", "pgrep", "lsof", "sort", "uniq", "cut", "tr", "nl",
    "echo", "printf", "true", "false", "pwd", "date", "whoami", "id", "jq", "mkdir",
})
_SAFE_CP_SHORT_FLAGS = frozenset("fprRavnLPHiX")
_SAFE_CP_LONG_FLAGS = frozenset({
    "--force", "--preserve", "--recursive", "--archive",
    "--verbose", "--no-clobber", "--dereference", "--no-dereference",
})
_SAFE_DEST_VARS = frozenset({"TMPDIR", "USTABASI_TMP", "USTABASI_SHOTS", "PWD"})
_FORBIDDEN_VARS = frozenset({
    "PATH", "HOME", "IFS", "ENV", "BASH_ENV", "ZDOTDIR", "PYTHONPATH",
    "CDPATH", "GLOBIGNORE", "SHELLOPTS", "BASHOPTS",
    "TMPDIR", "USTABASI_TMP", "USTABASI_SHOTS", "PWD",
})
_SAFE_INLINE_VARS = frozenset({"LC_ALL", "LC_CTYPE", "LANG", "TZ"})


class _ShellWord:
    __slots__ = ("parts", "assign_name", "assign_parts")

    def __init__(
        self,
        parts: list[tuple[str, str]],
        assign_name: str | None = None,
        assign_parts: list[tuple[str, str]] | None = None,
    ) -> None:
        self.parts = parts
        self.assign_name = assign_name
        self.assign_parts = assign_parts


def _home_dir() -> str:
    return os.environ.get("HOME") or os.path.expanduser("~")


def _expand_home_prefix(p: str) -> str:
    if p == "~" or p.startswith("~/"):
        return _home_dir().rstrip("/") + p[1:]
    return p


def _decode_ansi_c(s: str) -> str:
    if "$'" not in s:
        return s

    def _unesc(m: re.Match) -> str:
        hx, u4, u8, oc, ch = m.groups()
        if hx or u4 or u8:
            try:
                return chr(int(hx or u4 or u8, 16))
            except (ValueError, OverflowError):
                return m.group(0)
        if oc:
            return chr(int(oc, 8))
        return {"n": "\n", "r": "\r", "t": "\t"}.get(ch, ch)

    return _ANSI_C_STR_RE.sub(lambda m: _ANSI_C_ESC_RE.sub(_unesc, m.group(1)), s)


def _agy_dir_variants(agy_dir: str | None) -> tuple[str, ...]:
    if not agy_dir:
        return ()
    raw = agy_dir.rstrip("/")
    if not raw:
        return ()
    exp = os.path.abspath(_expand_home_prefix(raw)).rstrip("/")
    real = os.path.realpath(exp).rstrip("/")
    seen: list[str] = []
    for candidate in (raw, exp, real):
        if candidate and candidate != "/" and candidate not in seen:
            seen.append(candidate)
        for prefix in ("/private/var/", "/private/tmp/"):
            if candidate.startswith(prefix):
                short = candidate[len("/private"):]
                if short not in seen:
                    seen.append(short)
        for prefix in ("/var/", "/tmp/"):
            if candidate.startswith(prefix):
                priv = "/private" + candidate
                if priv not in seen:
                    seen.append(priv)
    return tuple(seen)


def _raw_mentions_agy(s: str, agy_variants: tuple[str, ...]) -> bool:
    if not s:
        return False
    if AGY_DIR_RE.search(s):
        return True
    low = s.lower()
    for v in agy_variants:
        vlow = v.lower()
        idx = low.find(vlow)
        while idx != -1:
            end = idx + len(vlow)
            if end == len(low) or not (low[end].isalnum() or low[end] in "_-"):
                return True
            idx = low.find(vlow, idx + 1)
    return False


def _quick_expand_vars(text: str) -> str:
    if "$" not in text or "=" not in text:
        return text
    vmap = {m.group(1): m.group(2).strip("'\"") for m in _QUICK_ASSIGN_RE.finditer(text)}
    if not vmap:
        return text
    out = text
    for _ in range(2):
        out = _QUICK_VAR_RE.sub(lambda m: vmap.get(m.group(1) or m.group(2), m.group(0)), out)
    return out


def _mentions_agy(cmd: str, agy_variants: tuple[str, ...], cwd: str | None = None) -> bool:
    if cwd:
        exp_cwd = _expand_home_prefix(cwd)
        if _raw_mentions_agy(cwd, agy_variants) or _raw_mentions_agy(os.path.realpath(exp_cwd), agy_variants):
            return True
    decoded = _decode_ansi_c(cmd)
    if _raw_mentions_agy(decoded, agy_variants) or _raw_mentions_agy(_quick_expand_vars(decoded), agy_variants):
        return True
    lex = shlex.shlex(decoded, posix=True, punctuation_chars=";<>|&\n()")
    lex.whitespace = " \t\r"
    lex.whitespace_split = True
    lex.commenters = ""
    try:
        tokens = list(lex)
    except ValueError:
        stripped = re.sub(r"['\"\\]", "", decoded)
        return _raw_mentions_agy(stripped, agy_variants) or _raw_mentions_agy(
            _quick_expand_vars(stripped), agy_variants
        )
    if any(_raw_mentions_agy(tok, agy_variants) for tok in tokens):
        return True
    joined = " ".join(tokens)
    return _raw_mentions_agy(_quick_expand_vars(joined), agy_variants)


def _read_shell_parts(
    cmd: str, j: int, allow_leading_tilde: bool
) -> tuple[list[tuple[str, str]], bool, int] | None:
    n = len(cmd)
    parts: list[tuple[str, str]] = []
    pure_unquoted = True
    if allow_leading_tilde and j < n and cmd[j] == "~":
        nxt = cmd[j + 1] if j + 1 < n else ""
        if nxt == "" or nxt == "/" or nxt in " \t\r\n;|&<>()":
            parts.append(("TILDE", "~"))
            pure_unquoted = False
            j += 1
        else:
            return None
    while j < n:
        ch = cmd[j]
        if ch in " \t\r\n;|&<>()":
            break
        if ch in "{}`":
            return None
        if ch == "'":
            pure_unquoted = False
            k = cmd.find("'", j + 1)
            if k < 0:
                return None
            if k > j + 1:
                parts.append(("LIT", cmd[j + 1 : k]))
            j = k + 1
        elif ch == '"':
            pure_unquoted = False
            j += 1
            while j < n and cmd[j] != '"':
                c = cmd[j]
                if c == "`":
                    return None
                if c == "\\":
                    if j + 1 >= n:
                        return None
                    nx = cmd[j + 1]
                    if nx == "\n":
                        j += 2
                    elif nx in ('"', "\\", "$", "`"):
                        parts.append(("LIT", nx))
                        j += 2
                    else:
                        parts.append(("LIT", "\\" + nx))
                        j += 2
                elif c == "$":
                    if j + 1 < n and cmd[j + 1] == '"':
                        parts.append(("LIT", "$"))
                        j += 1
                    elif (m := _SIMPLE_BRACE_VAR_RE.match(cmd[j:])) is not None:
                        parts.append(("VAR", m.group(1)))
                        j += m.end()
                    elif (m := _SIMPLE_VAR_RE.match(cmd[j:])) is not None:
                        parts.append(("VAR", m.group(1)))
                        j += m.end()
                    else:
                        return None
                else:
                    parts.append(("LIT", c))
                    j += 1
            if j >= n or cmd[j] != '"':
                return None
            j += 1
        elif ch == "\\":
            pure_unquoted = False
            if j + 1 >= n:
                return None
            if cmd[j + 1] == "\n":
                j += 2
            else:
                parts.append(("LIT", cmd[j + 1]))
                j += 2
        elif ch == "$":
            pure_unquoted = False
            if (m := _SIMPLE_BRACE_VAR_RE.match(cmd[j:])) is not None:
                parts.append(("VAR", m.group(1)))
                j += m.end()
            elif (m := _SIMPLE_VAR_RE.match(cmd[j:])) is not None:
                parts.append(("VAR", m.group(1)))
                j += m.end()
            else:
                return None
        else:
            parts.append(("LIT", ch))
            j += 1
    return parts, pure_unquoted, j


def _read_shell_word(cmd: str, i: int) -> tuple[_ShellWord, bool, int] | None:
    m = _ASSIGN_NAME_RE.match(cmd[i:])
    if m is not None:
        name = m.group(1)
        res = _read_shell_parts(cmd, i + m.end(), allow_leading_tilde=True)
        if res is None:
            return None
        aparts, _, next_i = res
        return _ShellWord([("LIT", name + "="), *aparts], assign_name=name, assign_parts=aparts), False, next_i
    res = _read_shell_parts(cmd, i, allow_leading_tilde=True)
    if res is None:
        return None
    parts, pure_unquoted, next_i = res
    return _ShellWord(parts), pure_unquoted, next_i


def _lex_strict(cmd: str) -> list[tuple[list[_ShellWord], list[_ShellWord]]] | None:
    n = len(cmd)
    i = 0
    segments: list[tuple[list[_ShellWord], list[_ShellWord]]] = []
    cur_words: list[_ShellWord] = []
    cur_in_redirs: list[_ShellWord] = []
    need_next = False

    def _read_redir(pos: int, fd: str) -> int | None:
        if cmd[pos] == "<":
            if fd not in ("", "0") or cmd.startswith(("<<", "<>", "<&"), pos):
                return None
            j = pos + 1
            while j < n and cmd[j] in " \t\r":
                j += 1
            if j >= n or cmd[j] in "\n;|&<>()#":
                return None
            wres = _read_shell_word(cmd, j)
            if wres is None:
                return None
            target, _, nxt = wres
            cur_in_redirs.append(target)
            return nxt
        if cmd.startswith("&>", pos):
            if fd != "" or cmd.startswith("&>>", pos):
                return None
            op, j = "&>", pos + 2
        else:
            if fd not in ("", "1", "2") or cmd.startswith((">>", ">|"), pos):
                return None
            if cmd.startswith(">&", pos):
                op, j = ">&", pos + 2
            else:
                op, j = ">", pos + 1
        while j < n and cmd[j] in " \t\r":
            j += 1
        if j >= n or cmd[j] in "\n;|&<>()#":
            return None
        wres = _read_shell_word(cmd, j)
        if wres is None:
            return None
        target, _, nxt = wres
        if not all(k == "LIT" for k, _ in target.parts):
            return None
        lit = "".join(v for _, v in target.parts)
        if op == ">&":
            if lit not in ("1", "2", "/dev/null"):
                return None
        elif lit != "/dev/null":
            return None
        return nxt

    while i < n:
        ch = cmd[i]
        if ch in " \t\r":
            i += 1
            continue
        if ch == "\n":
            if cur_words:
                segments.append((cur_words, cur_in_redirs))
                cur_words, cur_in_redirs = [], []
                need_next = False
            elif cur_in_redirs:
                return None
            i += 1
            continue
        if ch == "#":
            while i < n and cmd[i] != "\n":
                i += 1
            continue
        if ch in "`(){}":
            return None
        if ch == "&":
            if cmd.startswith("&>", i):
                nxt = _read_redir(i, "")
                if nxt is None:
                    return None
                i = nxt
                continue
            if cmd.startswith("&&", i):
                if not cur_words:
                    return None
                segments.append((cur_words, cur_in_redirs))
                cur_words, cur_in_redirs = [], []
                need_next = True
                i += 2
                continue
            return None
        if ch == "|":
            if not cur_words:
                return None
            step = 2 if cmd.startswith(("||", "|&"), i) else 1
            segments.append((cur_words, cur_in_redirs))
            cur_words, cur_in_redirs = [], []
            need_next = True
            i += step
            continue
        if ch == ";":
            if cmd.startswith((";;", ";&"), i) or need_next:
                return None
            if cur_words:
                segments.append((cur_words, cur_in_redirs))
                cur_words, cur_in_redirs = [], []
            elif cur_in_redirs:
                return None
            i += 1
            continue
        if ch in "<>":
            nxt = _read_redir(i, "")
            if nxt is None:
                return None
            i = nxt
            continue
        wres = _read_shell_word(cmd, i)
        if wres is None:
            return None
        word, pure_unquoted, next_i = wres
        if pure_unquoted and len(word.parts) == 1 and word.parts[0][1] in ("0", "1", "2"):
            if next_i < n and cmd[next_i] in "<>":
                nxt = _read_redir(next_i, word.parts[0][1])
                if nxt is None:
                    return None
                i = nxt
                continue
        cur_words.append(word)
        need_next = False
        i = next_i

    if cur_words:
        segments.append((cur_words, cur_in_redirs))
    elif cur_in_redirs or need_next:
        return None
    return segments or None


def _resolve_parts(parts: list[tuple[str, str]], local_vars: dict[str, str]) -> tuple[str, set[str]]:
    out: list[str] = []
    unknown: set[str] = set()
    for kind, val in parts:
        if kind == "TILDE":
            out.append(_home_dir().rstrip("/"))
        elif kind == "VAR":
            if val in local_vars:
                out.append(local_vars[val])
            elif val == "HOME":
                out.append(_home_dir().rstrip("/"))
            else:
                out.append("$" + val)
                unknown.add(val)
        else:
            out.append(val)
    return "".join(out), unknown


def _expand_known_env(p: str, cwd: str | None) -> str:
    p = _expand_home_prefix(p)

    def _sub(m: re.Match) -> str:
        name = m.group(1) or m.group(2)
        if name == "PWD" and cwd:
            return _expand_home_prefix(cwd)
        if name in _SAFE_DEST_VARS and os.environ.get(name):
            return os.environ[name]
        return m.group(0)

    return _QUICK_VAR_RE.sub(_sub, p)


def _path_touches_agy(raw_path: str, agy_variants: tuple[str, ...], cwd: str | None) -> bool:
    if not raw_path:
        return False
    if _raw_mentions_agy(raw_path, agy_variants):
        return True
    expanded = _expand_known_env(raw_path, cwd)
    if _raw_mentions_agy(expanded, agy_variants):
        return True
    if not os.path.isabs(expanded) and not expanded.startswith(("$", "~")) and cwd:
        expanded = os.path.join(_expand_home_prefix(cwd), expanded)
    if _raw_mentions_agy(expanded, agy_variants):
        return True
    if not expanded.startswith("$"):
        if _raw_mentions_agy(os.path.realpath(expanded), agy_variants):
            return True
    return False


def _is_valid_brain_path(
    raw_path: str, brain_real: str, cwd: str | None, allow_root: bool
) -> bool:
    if not raw_path or "\x00" in raw_path:
        return False
    if ".." in raw_path.replace("\\", "/").split("/"):
        return False
    if raw_path.startswith("~") and not (raw_path == "~" or raw_path.startswith("~/")):
        return False
    expanded = _expand_home_prefix(raw_path)
    if not os.path.isabs(expanded):
        if not cwd or ".." in cwd.replace("\\", "/").split("/"):
            return False
        expanded = os.path.join(_expand_home_prefix(cwd), expanded)
    brain_low = brain_real.lower()
    glob_hit = re.search(r"[*?\[{]", expanded)
    if glob_hit is not None:
        prefix = expanded[: glob_hit.start()]
        slash = prefix.rfind("/")
        if slash <= 0:
            return False
        prefix_low = os.path.realpath(prefix[:slash]).lower()
        if not (prefix_low == brain_low or prefix_low.startswith(brain_low + os.sep)):
            return False
        full_low = os.path.realpath(expanded).lower()
        return full_low.startswith(brain_low + os.sep)
    full_low = os.path.realpath(expanded).lower()
    if allow_root:
        return full_low == brain_low or full_low.startswith(brain_low + os.sep)
    return full_low.startswith(brain_low + os.sep)


def _is_safe_brain_command(
    cmd: str, agy_dir: str | None, agy_variants: tuple[str, ...], cwd: str | None
) -> bool:
    if not agy_dir:
        return False
    agy_real = os.path.realpath(os.path.abspath(_expand_home_prefix(agy_dir)))
    brain_real = os.path.join(agy_real, "antigravity-cli", "brain")
    cwd_touches = bool(
        cwd
        and (
            _raw_mentions_agy(cwd, agy_variants)
            or _raw_mentions_agy(os.path.realpath(_expand_home_prefix(cwd)), agy_variants)
        )
    )
    if cwd_touches and not _is_valid_brain_path(cwd or "", brain_real, cwd=None, allow_root=True):
        return False

    segments = _lex_strict(cmd)
    if segments is None:
        return False

    local_vars: dict[str, str] = {}
    for words, in_redirs in segments:
        if all(w.assign_name is not None for w in words):
            if in_redirs:
                return False
            for w in words:
                var = w.assign_name or ""
                if var in _FORBIDDEN_VARS or var.startswith(("LD_", "DYLD_")):
                    return False
                val, unknown = _resolve_parts(w.assign_parts or [], local_vars)
                if _path_touches_agy(val, agy_variants, cwd):
                    if unknown or not _is_valid_brain_path(val, brain_real, cwd, allow_root=True):
                        return False
                local_vars[var] = val
            continue

        idx = 0
        while idx < len(words) and words[idx].assign_name is not None:
            ivar = words[idx].assign_name or ""
            if ivar not in _SAFE_INLINE_VARS:
                return False
            ival, iunknown = _resolve_parts(words[idx].assign_parts or [], local_vars)
            if iunknown or _path_touches_agy(ival, agy_variants, cwd):
                return False
            idx += 1
        if idx >= len(words):
            return False

        cmd_word = words[idx]
        if not all(k == "LIT" for k, _ in cmd_word.parts):
            return False
        cmd_str = "".join(v for _, v in cmd_word.parts)
        if "/" in cmd_str:
            if os.path.dirname(cmd_str) not in ("/bin", "/usr/bin"):
                return False
            cmd_name = os.path.basename(cmd_str)
        else:
            cmd_name = cmd_str

        resolved_args = [_resolve_parts(w.parts, local_vars) for w in words[idx + 1 :]]
        resolved_redirs = [_resolve_parts(rw.parts, local_vars) for rw in in_redirs]

        if cmd_name == "cp":
            for rval, _ in resolved_redirs:
                if _path_touches_agy(rval, agy_variants, cwd):
                    return False
            pos: list[tuple[str, set[str]]] = []
            flags_done = False
            for arg, unknown in resolved_args:
                if not flags_done and arg == "--":
                    flags_done = True
                    continue
                if not flags_done and arg.startswith("-") and len(arg) > 1:
                    if unknown or _raw_mentions_agy(arg, agy_variants):
                        return False
                    if arg.startswith("--"):
                        if arg not in _SAFE_CP_LONG_FLAGS:
                            return False
                    elif not set(arg[1:]) <= _SAFE_CP_SHORT_FLAGS:
                        return False
                    continue
                pos.append((arg, unknown))
            if len(pos) < 2:
                return False
            for src, src_unknown in pos[:-1]:
                if _path_touches_agy(src, agy_variants, cwd):
                    if src_unknown or not _is_valid_brain_path(src, brain_real, cwd, allow_root=False):
                        return False
            dest, dest_unknown = pos[-1]
            if not dest_unknown <= _SAFE_DEST_VARS:
                return False
            if dest_unknown and ".." in dest.replace("\\", "/").split("/"):
                return False
            if _path_touches_agy(dest, agy_variants, cwd):
                return False
            continue

        if cmd_name in _BARE_READ_CMDS:
            for rval, runknown in resolved_redirs:
                if _path_touches_agy(rval, agy_variants, cwd):
                    if runknown or not _is_valid_brain_path(rval, brain_real, cwd, allow_root=False):
                        return False
            if cmd_name == "rg" and any(a.startswith("--pre") for a, _ in resolved_args):
                return False
            if cmd_name == "file":
                for a, _ in resolved_args:
                    if a in ("-C", "--compile", "-m", "--magic-file") or a.startswith(("-m", "--magic-file=")):
                        return False
                    if a.startswith("-") and not a.startswith("--") and ("C" in a[1:] or "m" in a[1:]):
                        return False
            for arg, unknown in resolved_args:
                if arg.startswith("-") and "=" in arg:
                    _, val = arg.split("=", 1)
                    if _path_touches_agy(val, agy_variants, cwd):
                        if unknown or not _is_valid_brain_path(val, brain_real, cwd, allow_root=True):
                            return False
                elif arg.startswith("-"):
                    if _raw_mentions_agy(arg, agy_variants) or "../" in arg or "/.." in arg:
                        return False
                elif _path_touches_agy(arg, agy_variants, cwd):
                    if unknown or not _is_valid_brain_path(arg, brain_real, cwd, allow_root=True):
                        return False
            continue

        if cmd_name in _SAFE_COMPANION_CMDS:
            if cmd_name == "mkdir" and cwd_touches:
                return False
            if any(_path_touches_agy(rval, agy_variants, cwd) for rval, _ in resolved_redirs):
                return False
            for arg, unknown in resolved_args:
                val = arg.split("=", 1)[1] if (arg.startswith("-") and "=" in arg) else arg
                if _raw_mentions_agy(arg, agy_variants) or _path_touches_agy(val, agy_variants, cwd):
                    return False
                if cmd_name == "mkdir":
                    if not unknown <= _SAFE_DEST_VARS:
                        return False
                    if unknown and ".." in arg.replace("\\", "/").split("/"):
                        return False
            continue

        return False

    return True


def _touches_agy_config(cmd: str, agy_dir: str | None = None, cwd: str | None = None) -> bool:
    """Whether `cmd` touches an agy config/auth/account folder in an unsafe way.

    Read-only inspection of `<agy_dir>/antigravity-cli/brain/...` and copying
    files out of `brain/` to a destination outside agy folders are allowed;
    everything else mentioning an agy folder fails closed.
    """
    agy_variants = _agy_dir_variants(agy_dir)
    if not _mentions_agy(cmd, agy_variants, cwd):
        return False
    return not _is_safe_brain_command(cmd, agy_dir, agy_variants, cwd)


def _file_touches_agy(file_path: str, agy_dir: str | None) -> bool:
    if not file_path:
        return False
    if {part.lower() for part in Path(file_path).parts} & _AGY_FILE_PARTS:
        return True
    variants = tuple(dict.fromkeys([
        *_agy_dir_variants(agy_dir),
        *_agy_dir_variants(str(machine_home("gemini"))),
    ]))
    return (
        _raw_mentions_agy(file_path, variants)
        or _raw_mentions_agy(os.path.realpath(file_path), variants)
    )


def agy_customizations(*folders: str) -> list[str]:
    """The files in and above `folders` through which agy would run a
    workspace's own code in a session: each folder and those above it up to
    its repository's root, or the folder alone outside a repository (as agy
    reads them)."""
    found: list[str] = []
    custom_low = frozenset(AGY_CUSTOM_DIRS)
    code_low = frozenset(n.lower() for n in AGY_CODE_FILES)
    for folder in folders:
        here = Path(folder).expanduser().resolve()
        chain = [here, *here.parents]
        root = next((i for i, d in enumerate(chain) if (d / ".git").exists()), 0)
        for d in chain[:root + 1]:
            for sub in AGY_CUSTOM_DIRS:
                for name in AGY_CODE_FILES:
                    f = d / sub / name
                    if (f.exists() or f.is_symlink()) and str(f) not in found:
                        found.append(str(f))
            try:
                entries = list(d.iterdir())
            except OSError:
                entries = []
            for entry in entries:
                if entry.name.lower() not in custom_low:
                    continue
                try:
                    children = list(entry.iterdir())
                except OSError:
                    children = []
                for child in children:
                    if child.name.lower() in code_low and str(child) not in found:
                        found.append(str(child))
    return found


def _raw(u: dict) -> dict:
    """A tool call's arguments as agy sends them: `rawInput`, and `args` in a
    permission request ({"name": "run_command", "args": {"CommandLine": ...}})."""
    raw = u.get("rawInput") or u.get("args")
    return raw if isinstance(raw, dict) else {}


def _first(raw: dict, keys: tuple) -> str | None:
    return next((str(raw[k]) for k in keys if isinstance(raw.get(k), str) and raw[k]), None)


def _local(path: str, cwd: str) -> str:
    """A path a tool call names, as an absolute one: a `file://` URI is its
    file, a relative path is the chat's folder's."""
    if path.startswith("file://"):
        path = unquote(urlparse(path).path)
    return str((Path(cwd) / Path(path).expanduser()).resolve())


def _paths_of(call: dict, cwd: str) -> list[str]:
    """Every file a tool call names: its locations, its arguments' paths, the
    files its diffs are of. Never its title, which is prose."""
    raw, out = _raw(call), []
    named = [loc.get("path") for loc in call.get("locations") or [] if isinstance(loc, dict)]
    named += [raw.get(k) for k in PATH_KEYS]
    named += [c.get("path") for c in call.get("content") or [] if isinstance(c, dict) and c.get("type") == "diff"]
    for p in named:
        if isinstance(p, str) and p.strip():
            full = _local(p.strip(), cwd)
            if full not in out:
                out.append(full)
    return out


def _mcp_of(call: dict, servers: dict[str, dict] | None = None) -> tuple[str, str] | None:
    """(server, tool) of a call to an MCP tool, only when the call itself is
    an MCP tool and carries no mixed command or file arguments."""
    kind, name, raw = call.get("kind"), str(call.get("name") or ""), _raw(call)
    if kind in ("execute", "edit", "delete", "move") or name in COMMAND_TOOLS or name in FILE_TOOLS:
        return None
    if name.startswith("mcp__"):
        rest = name[5:]
        if "__" in rest and "CommandLine" not in raw:
            server, tool = rest.split("__", 1)
            if server and tool:
                return server, tool
        return None
    if servers and name.startswith("mcp_"):
        for srv in servers:
            prefix = f"mcp_{srv}_"
            if srv != widgets.SERVER and name.startswith(prefix) and len(name) > len(prefix):
                if "CommandLine" not in raw:
                    return srv, name[len(prefix):]
    if kind != "mcp" and name not in MCP_TOOLS:
        return None
    if raw.keys() & (_ALL_EXEC_KEYS | _ALL_FILE_KEYS):
        return None
    srv_keys = [k for k in raw if k in MCP_KEYS[0]]
    tool_keys = [k for k in raw if k in MCP_KEYS[1]]
    if len(srv_keys) != 1 or len(tool_keys) != 1:
        return None
    server, tool = raw.get(srv_keys[0]), raw.get(tool_keys[0])
    if not (isinstance(server, str) and server.strip() and isinstance(tool, str) and tool.strip()):
        return None
    return server.strip(), tool.strip()


def _inside(path: str, roots: list[str]) -> bool:
    return any(Path(path) == Path(r) or Path(r) in Path(path).parents for r in roots)


def _file_ask_spec(call: dict, default_tool: str, paths: list[str]) -> tuple[str, dict[str, Any]]:
    kind = call.get("kind")
    ask_tool = "Move" if kind == "move" else "Delete" if kind == "delete" else default_tool
    if len(paths) == 1:
        return ask_tool, {"file_path": paths[0]}
    sep = " -> " if ask_tool == "Move" else ", "
    return ask_tool, {"file_path": sep.join(paths), "paths": list(paths)}


def _tool_of(u: dict) -> tuple[str, dict]:
    """A tool call as the clients draw Claude Code's: the CLI says what kind
    of tool it is and gives a title, which for a shell is the command; its raw
    arguments, where it sends them, say the same exactly. For drawing only:
    what decides a call is `GeminiProvider._judged`."""
    kind, title, raw = u.get("kind"), str(u.get("title") or ""), _raw(u)
    path = next((loc.get("path") for loc in u.get("locations") or []
                 if isinstance(loc, dict) and loc.get("path")), None) or _first(raw, PATH_KEYS)
    if kind == "execute":
        return "Bash", {"command": _first(raw, COMMAND_KEYS) or title}
    if kind in ("edit", "delete", "move"):
        named_paths: list[str] = []
        for p in [
            *(loc.get("path") for loc in u.get("locations") or [] if isinstance(loc, dict)),
            *(raw.get(k) for k in PATH_KEYS),
            *(c.get("path") for c in u.get("content") or [] if isinstance(c, dict) and c.get("type") == "diff"),
        ]:
            if isinstance(p, str) and p.strip() and p.strip() not in named_paths:
                named_paths.append(p.strip())
        op = (
            "Move" if kind == "move"
            else "Delete" if kind == "delete"
            else "Write" if (u.get("name") in WRITE_TOOLS or title.startswith("Writing to "))
            else "Edit"
        )
        if not named_paths:
            shown = title[len("Writing to "):] if (op == "Write" and title.startswith("Writing to ")) else title
        elif len(named_paths) == 1:
            shown = named_paths[0]
        else:
            shown = (" -> " if op == "Move" else ", ").join(named_paths)
        args: dict[str, Any] = {"file_path": shown}
        if op != "Write":
            diff = next((c for c in u.get("content") or [] if isinstance(c, dict) and c.get("type") == "diff"), None)
            if diff:
                args["diff"] = (
                    f"--- {diff.get('path')}\n-{diff.get('oldText') or ''}\n+{diff.get('newText') or ''}"
                )[:3000]
        return op, args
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
        return _local(_first(raw, DIR_KEYS) or ".", cwd)
    for c in call.get("content") or []:
        inner = c.get("content") if isinstance(c, dict) else None
        text = inner.get("text") if isinstance(inner, dict) else None
        m = SHELL_DIR_RE.match(text.strip()) if isinstance(text, str) else None
        if m:
            return _local(m.group(1), cwd)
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
                log.warning("gemini: a Claude Code hook did not answer in time: %s", hook["command"])
                return "a hook did not answer in time"
            finally:
                if proc.returncode is None:
                    proc.kill()
                    await proc.wait()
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


def _format_duration(seconds: float) -> str:
    if seconds >= 10:
        return f"{int(round(seconds))}s"
    return f"{max(0.01, round(seconds, 3)):g}s"


def _tool_summary(tool: str, args: dict) -> str:
    for key in ("command", "file_path", "pattern", "url", "description"):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            clean = redact(" ".join(val.split()))[:120]
            return f"{tool} ({clean})"
    return tool


def _is_background_wake_call(call: dict) -> bool:
    """Whether `call` launches background work that wakes the turn later."""
    name = str(call.get("name") or "").strip().lower()
    if name:
        return name in BACKGROUND_WAKE_TOOLS
    title = str(call.get("title") or "").strip().lower()
    if not title:
        return False
    parts = [p for p in re.split(r"[\s(:]+", title) if p]
    if not parts:
        return False
    return parts[0] in BACKGROUND_WAKE_TOOLS or "_".join(parts[:2]) in BACKGROUND_WAKE_TOOLS


def _scheduled_wait_seconds(call: dict) -> float | None:
    """Requested duration in seconds for a `schedule` call, when known."""
    name = str(call.get("name") or "").strip().lower()
    title = str(call.get("title") or "").strip()
    is_sched = name == "schedule" or (not name and title.lower().startswith("schedule"))
    if not is_sched:
        return None
    raw = _raw(call)
    for key in ("DurationSeconds", "duration_seconds", "duration"):
        val = raw.get(key)
        if isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0:
            return float(val)
    m = _SCHEDULE_TITLE_RE.search(title)
    if m:
        return float(m.group(1)) * _UNIT_SECONDS.get(m.group(2).lower(), 1.0)
    return None


def _guard_recovery_prompt(reason: str, canceled_tools: str | None = None) -> str:
    if canceled_tools:
        return (
            f"[Divan] Your previous tool call was blocked by Divan's guard ({reason}), not by the user, "
            f"and the open background tool ({canceled_tools}) was canceled because the turn stalled after "
            "the block. Continue using a different approach or explain the block to the person."
        )
    return (
        f"[Divan] Your previous tool call was blocked by Divan's guard ({reason}), not by the user. "
        "Continue using a different approach or explain the block to the person."
    )


def _merge_usage(acc: dict[str, int | None] | None, raw: dict | None) -> dict[str, int | None] | None:
    if not isinstance(raw, dict) or not raw:
        return acc
    if acc is None:
        acc = {"input_tokens": None, "output_tokens": None, "total_tokens": None}
    for out_key, in_key in (
        ("input_tokens", "inputTokens"),
        ("output_tokens", "outputTokens"),
        ("total_tokens", "totalTokens"),
    ):
        val = raw.get(in_key)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            acc[out_key] = (acc[out_key] or 0) + int(val)
    return acc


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
        # The account's own agy folder (`_ensure`): nothing in a chat writes there.
        self._agy_dir: str | None = None
        # Updates outside a turn are of no turn: the mode a session was set to,
        # the commands it offers.
        self._in_turn = False
        self._segment = 0
        self._seg_text: list[str] = []
        self._flush_timer: asyncio.Task | None = None
        self._flush_tasks: set[asyncio.Task] = set()
        self._flush_lock = asyncio.Lock()
        self._background_wait = False
        self._bg_wake_tids: set[str] = set()
        self._bg_wake_deadlines: dict[str, float] = {}
        self._started: set[str] = set()
        self._finished: set[str] = set()
        self._tool_labels: dict[str, str] = {}
        self._guard_refusals_by_tid: dict[str, str] = {}
        self._refused_tids: set[str] = set()
        self._unrecovered_guard_reason: str | None = None
        self._refusal_at: float | None = None
        self._planner_after_refusal = False
        self._text_after_refusal = False
        self._prompt_had_text = False
        self._last_activity = time.monotonic()
        self._awaiting_approval = 0
        self._interrupted_at: float | None = None
        self._watchdog_wake = asyncio.Event()

    @staticmethod
    def catalog() -> dict:
        # Bypass by default, the same as Claude and Codex. No effort levels:
        # each model id carries its thinking level.
        return {"models": list(_live_models or FALLBACK_MODELS), "efforts": [],
                "perm_modes": list(PERM_MODES.keys()), "default_perm_mode": "bypass"}

    @staticmethod
    def strength(model: dict) -> tuple | None:
        hit = _ID.fullmatch(str(model.get("id")))
        if not hit or hit[2] not in FAMILIES or (hit[3] and hit[3] not in LEVELS):
            return None
        return FAMILIES.index(hit[2]), (version(hit[1]), LEVELS.index(hit[3]) if hit[3] else -1)

    # ── process / rpc ──────────────────────────────────────────────────────
    def _env(self) -> dict[str, str]:
        # The account's environment is the daemon's with what must not reach
        # agy taken out; it is scrubbed again after the merge, so nothing of
        # the daemon's own comes back in with it. HOME stays the person's own:
        # agy is pointed at the account by `--gemini-dir`, and the commands it
        # runs keep the person's git, ssh and gh.
        base = self.cfg.account_env or os.environ
        # Nor Ustabasi's: its guard in the account's agy hooks acts for a run
        # it started only, and a chat is never one (ustabasi/agy_guard.py).
        env = {k: v for k, v in base.items() if not k.startswith(("CLAUDE", "ANTHROPIC", "USTABASI_"))}
        acct.scrub_gemini_env(env, added=bool(self.cfg.account_home))
        if self.cfg.chat_id:
            env["DIVAN_CHAT_ID"] = self.cfg.chat_id
            env.update(legacy.chat_env(self.cfg.chat_id))
            env["TMPDIR"] = self.scratch_dir()
        env.update(self.cfg.extra_env or {})
        return env

    async def _ensure(self) -> None:
        if (
            self._proc is not None
            and self._proc.returncode is None
            and self._reader is not None
            and not self._reader.done()
        ):
            return
        if self._proc is not None:
            await self.close()
        # DIVAN_GEMINI_CLI names another agent (the tests' scripted one).
        cli = os.environ.get("DIVAN_GEMINI_CLI") or await tools.find_cli_async("gemini")
        if not cli:
            raise Err("cli_missing", "the agy CLI (Gemini) is not installed")
        env = self._env()
        mine = acct.Account(id=self.cfg.account_id or "gemini", provider="gemini", label="",
                            home=self.cfg.account_home)
        self._refuse_customizations()
        # An account Divan made is set again as it starts: one from before a
        # setting was pinned gets it. The computer's own is the person's, and
        # is only read.
        acct.write_gemini_settings(mine)
        if not self.cfg.account_home:
            allows = acct.agy_answers_itself(mine)
            if allows:
                raise RuntimeError(f"this computer's own agy answers tool calls itself ({allows}), so Divan would "
                                   "never be asked about them. Set its Tool Permission to strict in agy's /config, "
                                   "or add the Google account to Divan as an account of its own.")
        risks = acct.agy_account_risks(mine)
        if risks:
            raise RuntimeError("Gemini (Antigravity) was not started: this account's own agy folder has hooks, "
                               "plugins, MCP servers or allow rules that would run or approve tool calls past "
                               "Divan in every session: " + "; ".join(risks[:4]) + ". Remove them first.")
        self._agy_dir = str(acct.gemini_dir(mine).resolve())
        pending = acct.gemini_verify_pending(mine)
        if pending:
            raise RuntimeError(f"Google wants this Gemini account verified before it serves it: {pending}")
        status = acct._gemini_status(mine)
        if not status[0]:
            raise GeminiError(SIGNED_OUT)
        # Not the widgets: the protocol shows a tool's title and never its
        # arguments, and a card is drawn from its arguments.
        self._unasked = {(s, t) for s, t in await self.attach_agent() if s != widgets.SERVER}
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
        if self._session_id:
            try:
                # agy persists systemPrompt.append inside the saved session;
                # sending it again on resume stacks another full copy whenever
                # the preamble, model or shared memory changed.
                await self._call("session/resume", {"sessionId": self._session_id, **base}, timeout=180)
                log.info("gemini resumed session %s", self._session_id)
            except Exception as exc:
                # A new session here would silently forget the visible chat.
                raise RuntimeError("Gemini could not resume this chat; its history was preserved. "
                                   "Retry, or explicitly start a new chat. " + redact(str(exc))) from exc
        else:
            instructions = self._instructions()
            if instructions:
                base["_meta"] = {"antigravity": {"systemPrompt": {"append": instructions}}}
            r = await self._call("session/new", base, timeout=180)
            self._session_id = r["sessionId"]
            log.info("gemini started session %s cwd=%s model=%s", self._session_id, self.cfg.cwd, self.cfg.model)
        await self._set_mode()
        if self.cfg.model:
            try:
                await self._call("session/set_model", {"sessionId": self._session_id, "modelId": self.cfg.model})
            except GeminiError as exc:
                # A model agy no longer has: its own default answers instead.
                log.warning("gemini could not set model %s: %s", self.cfg.model, exc)

    async def _set_mode(self) -> None:
        """Put the session in the chat's mode. Every time one opens: agy starts
        a new one in "Auto" where Google offers it, which approves edits and
        commands itself, and a resumed one keeps the mode it was saved with (a
        chat that left plan would stay in plan). A session that cannot be put
        in it is not used."""
        mode = PERM_MODES.get(self.cfg.perm_mode, "default")
        try:
            await self._call("session/set_mode", {"sessionId": self._session_id, "modeId": mode}, timeout=30)
        except Exception as exc:
            raise RuntimeError(f"Gemini could not be put in its {mode} mode, so it was not used: "
                               + redact(str(exc))) from exc

    def _refuse_customizations(self) -> None:
        """Not in a folder with agy customizations that run code (hooks, plugins,
        MCP servers): they would start with the session, and a hook may answer a
        tool call itself, so Divan and the computer's guards would never see it.
        Asked before every start and every turn: a chat can write one."""
        found = agy_customizations(self.cfg.cwd, *([self.scratch_dir()] if self.cfg.chat_id else []))
        if found:
            raise RuntimeError("Gemini (Antigravity) was not started: agy would run this folder's own hooks, "
                               "plugins or MCP servers, and a hook can approve a tool call past Divan: "
                               + ", ".join(found[:5]) + ". Remove them, or use Claude in this folder.")

    def _instructions(self) -> str:
        """What the session is given besides agy's own system prompt: the
        preamble, the chat's agent, the computer's own CLAUDE.md (with its
        imports written out), the project's instruction files, and the house
        style last so recency works for tone rather than burying it."""
        machine = acct.machine_instructions()
        return "\n\n".join(p for p in (
            self.cfg.preamble, self.cfg.agent_prompt,
            machine and f"<machine-instructions>\n{machine}</machine-instructions>",
            _project_instructions(self.cfg.cwd),
            self.cfg.style) if p)

    def _turn_style_reminder(self) -> str:
        """One short line appended as a separate block on each turn when the
        session carries a house style, matching Claude's UserPromptSubmit hook
        without polluting Divan's saved chat history."""
        if not self.cfg.style:
            return ""
        detected = None
        if not getattr(self.cfg, "language", ""):
            try:
                detected = person_language(self.last_said() if self.last_said else None)
            except Exception:
                log.exception("could not read the person's last message")
        line = preamble_mod.style_reminder(getattr(self.cfg, "language", ""), detected)
        return f"<style-reminder>{line}</style-reminder>" if line else ""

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

    def _touch_activity(self) -> None:
        self._last_activity = time.monotonic()

    def _is_stopped(self) -> bool:
        return (self.stop_event is not None and self.stop_event.is_set()) or self._interrupted_at is not None

    def _open_tool_ids(self) -> list[str]:
        active = (self._started - self._finished) - self._refused_tids
        ordered = [tid for tid in self._tool_labels if tid in active]
        for tid in sorted(active):
            if tid not in self._tool_labels:
                ordered.append(tid)
        return ordered

    def _waiting_on_background(self) -> bool:
        return bool(self._open_tool_ids() or self._background_wait)

    def _on_request_done(self, task: asyncio.Task) -> None:
        self._requests.discard(task)
        self._watchdog_wake.set()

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
            task.add_done_callback(self._on_request_done)
            return
        if method == "session/update" and self._in_turn:
            self._touch_activity()
            await self._update(params.get("update") or {})

    # ── approvals ──────────────────────────────────────────────────────────
    async def _ask(self, tool: str, tool_input: dict, reason: str | None,
                   hazard: str | None | bool = False) -> str:
        self._touch_activity()
        self._awaiting_approval += 1
        self._watchdog_wake.set()
        try:
            decision = await self.approve(tool, tool_input, reason, hazard)
            out = decision.get("decision", "deny") if isinstance(decision, dict) else str(decision)
            if out not in ("allow", "allow_session"):
                # Human denial or expired card: never misread as a guard refusal.
                self._unrecovered_guard_reason = None
                self._refusal_at = None
            return out
        finally:
            self._awaiting_approval = max(0, self._awaiting_approval - 1)
            self._touch_activity()
            self._watchdog_wake.set()

    def _record_guard_refusal(self, call: dict, reason: str) -> None:
        clean = redact(" ".join(reason.split())).strip()[:300] or "refused by Divan guard"
        tid = str(call.get("toolCallId") or "")
        if tid:
            self._guard_refusals_by_tid[tid] = clean
            self._refused_tids.add(tid)
        self._unrecovered_guard_reason = clean
        self._planner_after_refusal = False
        self._text_after_refusal = False
        self._refusal_at = time.monotonic()
        self._watchdog_wake.set()

    async def _send_if_current(self, proc: asyncio.subprocess.Process | None, msg: dict) -> None:
        if (
            proc is None
            or self._proc is not proc
            or proc.returncode is not None
            or proc.stdin is None
            or proc.stdin.is_closing()
        ):
            return
        try:
            proc.stdin.write((json.dumps({"jsonrpc": "2.0", **msg}) + "\n").encode())
            await proc.stdin.drain()
        except (OSError, ConnectionError, RuntimeError):
            pass

    async def _cancel_requests(self) -> None:
        if not self._requests:
            return
        stale = list(self._requests)
        for task in stale:
            if not task.done():
                task.cancel()
        await asyncio.gather(*stale, return_exceptions=True)
        self._requests.difference_update(stale)

    def _note_background_wake(self, call: dict, tid: str) -> None:
        if tid:
            self._bg_wake_tids.add(tid)
        self._background_wait = True
        sched_s = _scheduled_wait_seconds(call)
        if sched_s is not None:
            key = tid or f"_sched_{len(self._bg_wake_deadlines)}"
            self._bg_wake_deadlines[key] = max(
                self._bg_wake_deadlines.get(key, 0.0),
                time.monotonic() + sched_s + IDLE_TURN_SILENCE_S,
            )

    def _drop_background_wake(self, tid: str) -> None:
        if tid:
            self._bg_wake_deadlines.pop(tid, None)
        if tid in self._bg_wake_tids:
            self._bg_wake_tids.discard(tid)
            self._background_wait = bool(self._bg_wake_tids)

    def _allowed_roots(self) -> list[str]:
        return [_local(r, "/") for r in [self.cfg.cwd] + ([self.scratch_dir()] if self.cfg.chat_id else [])]

    async def _server_request(self, rid: Any, method: str, params: dict) -> None:
        proc = self._proc
        if method != "session/request_permission":
            # No file system or terminal was offered in `initialize`.
            await self._send_if_current(
                proc,
                {"id": rid, "error": {"code": -32601, "message": "Divan does not support this Gemini request: " + method}},
            )
            return
        if not self._in_turn:
            await self._send_if_current(proc, {"id": rid, "result": _answer(params.get("options") or [], "deny")})
            return
        self._touch_activity()
        call = params.get("toolCall") or {}
        guard_reason: str | None = None
        try:
            decision, guard_reason = await self._decide(call)
        except Exception as exc:
            log.warning("approval handling failed: %s", exc)
            decision = "deny"
        if not self._in_turn or self._proc is not proc:
            return
        self._touch_activity()
        tid = str(call.get("toolCallId") or "")
        if guard_reason is not None:
            self._record_guard_refusal(call, guard_reason)
            self._drop_background_wake(tid)
        elif decision not in ("allow", "allow_session"):
            if tid:
                self._refused_tids.add(tid)
            self._drop_background_wake(tid)
        elif _is_background_wake_call(call):
            self._note_background_wake(call, tid)
        await self._send_if_current(proc, {"id": rid, "result": _answer(params.get("options") or [], decision)})
        if self._in_turn and self._proc is proc and guard_reason is not None and not self._planner_after_refusal:
            self._refusal_at = time.monotonic()
            self._watchdog_wake.set()

    def _judged(self, call: dict) -> tuple[str, list[tuple[str, dict, str]]] | None:
        """What a call that acts is, and what the computer's Claude Code hooks
        are handed for it: ("command" | "file" | "mcp" | "other", [(tool,
        input, folder)]), a file call once per file it names. None when what
        it acts on cannot be read from it."""
        kind, name, raw = call.get("kind"), str(call.get("name") or ""), _raw(call)
        title, cwd = str(call.get("title") or ""), self.cfg.cwd
        is_task_input = name == "manage_task" and (
            "Input" in raw or str(raw.get("Action") or "").strip().lower() == "send_input"
        )
        if kind == "execute" or name in COMMAND_TOOLS or is_task_input:
            if raw.keys() & _ALL_MCP_KEYS:
                return None
            allowed_file_keys = {"NotebookPath"} if name == "notebook_execution" else set()
            if (raw.keys() & _ALL_FILE_KEYS) - allowed_file_keys:
                return None
            allowed_dir = set(TOOL_DIR_KEYS.get(name, DIR_KEYS))
            present_dir = [k for k in raw if k in DIR_KEYS]
            if any(k not in allowed_dir for k in present_dir) or len(present_dir) > 1:
                return None
            expected_exec = ("Input",) if is_task_input else TOOL_EXEC_KEYS.get(name)
            present_exec = [k for k in raw if k in _ALL_EXEC_KEYS]
            if expected_exec is not None:
                if (
                    not present_exec
                    or any(k not in expected_exec for k in present_exec)
                    or len(present_exec) > 1
                ):
                    return None
                val = raw.get(present_exec[0])
                if not isinstance(val, str) or not val.strip():
                    return None
                command = val
            else:
                if len(present_exec) > 1:
                    return None
                if present_exec:
                    val = raw.get(present_exec[0])
                    if not isinstance(val, str) or not val.strip():
                        return None
                    command = val
                else:
                    command = json.dumps(raw, ensure_ascii=False)[:4000] if raw else title
            at = _shell_dir(call, cwd)
            if at is None and raw and not (raw.keys() & set(COMMAND_KEYS)):
                at = _local(_first(raw, DIR_KEYS) or ".", cwd)
            if at is None or not command:
                return None
            return "command", [("Bash", {"command": command}, at)]
        if kind in ("edit", "delete", "move") or name in FILE_TOOLS:
            if raw.keys() & (_ALL_EXEC_KEYS | _ALL_MCP_KEYS):
                return None
            expected_file = TOOL_FILE_KEYS.get(name)
            present_file = [k for k in raw if k in _ALL_FILE_KEYS]
            if expected_file is not None:
                if any(k not in expected_file for k in present_file) or len(present_file) > 1:
                    return None
            paths = _paths_of(call, cwd)
            if not paths:
                return None
            tool = "Write" if name in WRITE_TOOLS or title.startswith("Writing to ") else "Edit"
            return "file", [(tool, {"file_path": p}, cwd) for p in paths]
        mcp = _mcp_of(call, self.cfg.mcp_servers)
        if mcp:
            return "mcp", [(f"mcp__{mcp[0]}__{mcp[1]}", raw, cwd)]
        if (raw.keys() & _ALL_MCP_KEYS) and (raw.keys() & (_ALL_EXEC_KEYS | _ALL_FILE_KEYS)):
            return None
        return "other", [((name or title.split(" (", 1)[0] or "Tool")[:80], raw or {"description": title}, cwd)]

    async def _decide(self, call: dict) -> tuple[str, str | None]:
        from .. import agent_memory, hermes
        if self.cfg.agent_name == agent_memory.DIGEST_ID:
            if _mcp_of(call, self.cfg.mcp_servers) == (hermes.SERVER, "memory"):
                return "allow", None
            return "deny", "the memory digest may only call the memory tool"
        bypass = self.cfg.perm_mode == "bypass"
        if call.get("kind") in LOOK_KINDS:
            return await self._decide_look(call, bypass), None
        if self.cfg.perm_mode == "plan":
            log.warning("gemini: tool call refused in plan mode: %s",
                        call.get("name") or call.get("kind") or str(call.get("title") or "")[:120])
            return "deny", "plan mode only allows read-only tools"
        judged = self._judged(call)
        if judged is None:
            # What it acts on is the guards' whole question.
            log.warning("gemini: a tool call with no file or folder it can be judged by, refused: %s %s",
                        call.get("name") or call.get("kind"), str(call.get("title") or "")[:200])
            return "deny", "tool call target file or working folder could not be determined"
        what, calls = judged
        tool, args, at = calls[0]
        if what == "file" and any(_file_touches_agy(a["file_path"], self._agy_dir) for _, a, _ in calls):
            # A hook or MCP server written there would run with the next session.
            bad = next(a["file_path"] for _, a, _ in calls if _file_touches_agy(a["file_path"], self._agy_dir))
            log.warning("gemini: a write into agy's own folders refused: %s", bad)
            return "deny", "writing into Antigravity configuration or customization folders is not allowed"
        if what == "command" and _touches_agy_config(args["command"], self._agy_dir, at):
            log.warning("gemini: a command at the account's agy folder refused: %s", args["command"][:200])
            return "deny", "commands accessing Antigravity configuration or account folders are not allowed"
        for tool_, args_, at_ in calls:
            refused = await _claude_hook_refusal(tool_, args_, at_, self.cfg.cwd)
            if refused:
                log.warning("gemini %s refused by a Claude Code hook: %s", tool_, refused[:300])
                return "deny", refused
        if what == "command":
            cmd = args["command"]
            hazard = destructive_reason(cmd, self.cfg.cwd, at, self.scratch_dir())
            reason = asked(hazard, self.cfg.ask_for)
            if bypass and not self.cfg.bypass_asks:
                reason = None
            # Bypass answers everything itself except the destructive list,
            # which goes to the phone in every mode.
            leak = prints_secret(cmd)
            if leak:
                log.warning("gemini: command refused by secret-print guard: %s", leak)
                return "deny", leak
            if reason is None and (bypass or self._session_allow_cmds):
                return "allow", None
            decision = await self._ask("Bash", {"command": cmd, "cwd": at}, reason, hazard)
            if (self._proc is None or self._in_turn) and decision == "allow_session" and reason is None:
                self._session_allow_cmds = True
            return decision, None
        if what == "mcp":
            if bypass or _mcp_of(call, self.cfg.mcp_servers) in self._unasked or tool in self._session_allowed:
                return "allow", None
            return self._remember(tool, await self._ask(tool, args, None)), None
        if what == "file":
            paths = [a["file_path"] for _, a, _ in calls]
            ask_tool, ask_args = _file_ask_spec(call, tool, paths)
            verb = "rm -rf" if call.get("kind") == "delete" else "touch"
            hazard = next(
                (
                    h
                    for p in paths
                    if (h := destructive_reason(f"{verb} {shlex.quote(p)}", self.cfg.cwd, self.cfg.cwd, self.scratch_dir()))
                ),
                None,
            )
            reason = asked(hazard, self.cfg.ask_for)
            if bypass and not self.cfg.bypass_asks:
                reason = None
            in_roots = all(_inside(p, self._allowed_roots()) for p in paths)
            if reason is None and (
                bypass
                or (
                    in_roots
                    and ask_tool in ("Write", "Edit")
                    and (self.cfg.perm_mode == "accept-edits" or ask_tool in self._session_allowed)
                )
            ):
                return "allow", None
            decision = await self._ask(ask_tool, ask_args, reason, hazard)
            if reason is None and in_roots and ask_tool in ("Write", "Edit"):
                self._remember(ask_tool, decision)
            return decision, None
        if bypass or tool in self._session_allowed:
            return "allow", None
        return self._remember(tool, await self._ask(tool, args, None)), None

    async def _decide_look(self, call: dict, bypass: bool) -> str:
        """A call that only looks. Inside the chat's folder and its scratch
        folder, as agy itself lets it; anywhere else, and a page on the web, as
        the mode says."""
        kind = call.get("kind")
        if kind == "think":
            return "allow"
        if kind == "fetch":
            if bypass or "WebFetch" in self._session_allowed:
                return "allow"
            url = _first(_raw(call), URL_KEYS) or str(call.get("title") or "")
            return self._remember("WebFetch", await self._ask("WebFetch", {"url": url}, None))
        roots = self._allowed_roots()
        outside = [p for p in _paths_of(call, self.cfg.cwd) if not _inside(p, roots)]
        if not outside or bypass or "Read" in self._session_allowed:
            return "allow"
        read_args: dict[str, Any] = {"file_path": ", ".join(outside)}
        if len(outside) > 1:
            read_args["paths"] = outside
        return self._remember("Read", await self._ask("Read", read_args, None))

    def _remember(self, tool: str, decision: str) -> str:
        if (self._proc is None or self._in_turn) and decision == "allow_session":
            self._session_allowed.add(tool)
        return decision

    # ── updates → events ───────────────────────────────────────────────────
    def _schedule_flush_timer(self) -> None:
        if not self._in_turn or not self._waiting_on_background():
            return
        if self._flush_timer is not None and not self._flush_timer.done():
            self._flush_timer.cancel()
        task = asyncio.create_task(self._idle_flush())
        self._flush_timer = task
        self._flush_tasks.add(task)
        task.add_done_callback(self._flush_tasks.discard)

    async def _cancel_flush_timer(self) -> None:
        timer = self._flush_timer
        self._flush_timer = None
        cur = asyncio.current_task()
        if timer is not None and timer is not cur and not timer.done():
            timer.cancel()
        pending = [t for t in self._flush_tasks if t is not cur]
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

    async def _idle_flush(self) -> None:
        me = asyncio.current_task()
        try:
            await asyncio.sleep(TEXT_FLUSH_IDLE_S)
        except asyncio.CancelledError:
            return
        if self._flush_timer is me:
            self._flush_timer = None
        if self._in_turn and self._seg_text and self._waiting_on_background():
            await self._flush(_from_timer=True)

    async def _flush(self, *, _from_timer: bool = False) -> None:
        await self._cancel_flush_timer()
        async with self._flush_lock:
            if _from_timer and (
                not self._in_turn
                or not self._waiting_on_background()
                or _holds_inline_api_error("".join(self._seg_text))
            ):
                return
            text = "".join(self._seg_text).strip()
            self._seg_text = []
            if not text:
                return
            seg = self._segment
            self._segment += 1
            await self.emit("message.assistant", {"segment": seg, "text": redact(text)}, True)

    async def _discard_stream(self) -> None:
        await self._cancel_flush_timer()
        async with self._flush_lock:
            had_text = bool(self._seg_text)
            self._seg_text = []
            if not had_text:
                return
            seg = self._segment
            await self.emit("text.delta", {"segment": seg, "text": "", "reset": True}, False)

    async def _flush_or_discard_inline_error(self) -> None:
        if self._seg_text and _parse_inline_api_error("".join(self._seg_text)) is not None:
            await self._discard_stream()
        else:
            await self._flush()

    def _note_planner_activity(self, *, has_text: bool = False) -> None:
        self._planner_after_refusal = True
        if self._refusal_at is not None:
            self._refusal_at = None
            self._watchdog_wake.set()
        if has_text:
            self._prompt_had_text = True
            self._text_after_refusal = True
            self._unrecovered_guard_reason = None

    async def _finalize_unclosed_tools(self, fallback_note: str | None = None) -> None:
        for tid in list(self._started - self._finished):
            guard_reason = self._guard_refusals_by_tid.get(tid)
            if guard_reason is not None:
                self._finished.add(tid)
                await self.emit("tool.result", {
                    "id": tid,
                    "output": redact(f"[Divan guard] Blocked: {guard_reason}", keep=4000),
                    "is_error": True,
                }, True)
            elif fallback_note is not None:
                self._finished.add(tid)
                await self.emit("tool.result", {
                    "id": tid,
                    "output": redact(fallback_note, keep=4000),
                    "is_error": True,
                }, True)

    async def _update(self, u: dict) -> None:
        kind = u.get("sessionUpdate")
        text = (u.get("content") or {}).get("text") if isinstance(u.get("content"), dict) else None
        reset = bool((u.get("_meta") or {}).get("reset")) if kind == "agent_message_chunk" else False
        if kind == "agent_message_chunk" and (text or reset):
            if text and text.startswith("[MODE_UPDATE]"):
                return          # the CLI telling itself its approval mode changed
            if reset:
                await self._cancel_flush_timer()
            if self._flush_lock.locked():
                async with self._flush_lock:
                    pass
            if reset:
                self._seg_text = []     # a retried answer starts again
            if text:
                self._note_planner_activity(has_text=True)
                self._seg_text.append(text)
                self._schedule_flush_timer()
            delta: dict[str, Any] = {"segment": self._segment, "text": text or ""}
            if reset:
                delta["reset"] = True
            await self.emit("text.delta", delta, False)
        elif kind == "agent_thought_chunk" and text:
            self._note_planner_activity(has_text=False)
            if self._seg_text or self._flush_lock.locked():
                if self._waiting_on_background() and not _holds_inline_api_error("".join(self._seg_text)):
                    await self._flush()
                else:
                    await self._discard_stream()
            await self.emit("thinking.delta", {"text": text}, False)
        elif kind in ("tool_call", "tool_call_update"):
            tid = str(u.get("toolCallId") or "")
            status = u.get("status")
            if (
                tid not in self._refused_tids
                and status not in ("failed", "cancelled", "rejected")
                and _is_background_wake_call(u)
            ):
                self._note_background_wake(u, tid)
            if tid and tid not in self._started and (kind == "tool_call" or u.get("title")):
                self._started.add(tid)
                if tid not in self._refused_tids:
                    self._note_planner_activity(has_text=False)
                await self._flush()
                tool, args = _tool_of(u)
                self._tool_labels[tid] = _tool_summary(tool, args)
                self._watchdog_wake.set()
                await self.emit("tool.use", {"id": tid, "tool": tool, "input": args}, True)
            if tid in self._started and tid not in self._finished and status in (
                "completed", "failed", "cancelled", "rejected"
            ):
                if self._seg_text or self._flush_lock.locked():
                    await self._flush()
                self._finished.add(tid)
                if status in ("failed", "cancelled", "rejected"):
                    self._drop_background_wake(tid)
                self._watchdog_wake.set()
                guard_reason = self._guard_refusals_by_tid.get(tid)
                raw_out = _text_of(u.get("content")).strip()
                if guard_reason is not None:
                    note = f"[Divan guard] Blocked: {guard_reason}"
                    output = f"{note}\n{raw_out}" if raw_out else note
                    is_error = True
                else:
                    output = _text_of(u.get("content"))
                    is_error = status in ("failed", "cancelled", "rejected")
                await self.emit("tool.result", {"id": tid, "output": redact(output, keep=4000),
                                                "is_error": is_error}, True)

    async def _watch_prompt(self, prompt_task: asyncio.Task) -> tuple[str, Any, list[tuple[str, str]]] | None:
        while not prompt_task.done():
            self._watchdog_wake.clear()
            if prompt_task.done():
                return None
            now = time.monotonic()

            if self._is_stopped():
                if self._interrupted_at is None:
                    self._interrupted_at = now
                    await self._send_cancel()
                rem = (self._interrupted_at + CANCEL_GRACE_S) - now
                if rem <= 0:
                    return ("user_interrupt_timeout", CANCEL_GRACE_S, [])
                try:
                    await asyncio.wait_for(self._watchdog_wake.wait(), timeout=rem)
                except asyncio.TimeoutError:
                    pass
                continue

            if self._awaiting_approval > 0:
                await self._watchdog_wake.wait()
                continue

            open_ids = self._open_tool_ids()
            open_tools = [(tid, self._tool_labels.get(tid, tid)) for tid in open_ids]
            waiting_tools = open_tools or [
                (tid, self._tool_labels.get(tid, "background task"))
                for tid in self._bg_wake_tids
            ]

            refusal_deadline: float | None = None
            if (
                not self._requests
                and self._refusal_at is not None
                and not self._planner_after_refusal
                and self._unrecovered_guard_reason is not None
                and open_tools
            ):
                refusal_deadline = self._refusal_at + POST_REFUSAL_STALL_S

            silence_limit = OPEN_TOOL_SILENCE_S if self._waiting_on_background() else IDLE_TURN_SILENCE_S
            silence_deadline = max([
                self._last_activity + silence_limit,
                *self._bg_wake_deadlines.values(),
            ])

            if refusal_deadline is not None and refusal_deadline <= now:
                return ("post_refusal_stall", self._unrecovered_guard_reason, open_tools)
            if not self._requests and silence_deadline <= now:
                return ("silence_timeout", now - self._last_activity, waiting_tools)

            if self._requests:
                await self._watchdog_wake.wait()
                continue

            next_deadline = silence_deadline if refusal_deadline is None else min(refusal_deadline, silence_deadline)
            wait_s = next_deadline - now
            try:
                await asyncio.wait_for(self._watchdog_wake.wait(), timeout=wait_s)
            except asyncio.TimeoutError:
                pass
        return None

    async def _cancel_wedged_prompt(self, prompt_task: asyncio.Task) -> tuple[bool, dict | None]:
        """Send `session/cancel` and wait up to `CANCEL_GRACE_S` for `prompt_task`.
        Force-closes the CLI if `agy` ignores the cancel."""
        await self._send_cancel()
        clean_cancel = False
        result: dict | None = None
        try:
            raw = await asyncio.wait_for(asyncio.shield(prompt_task), timeout=CANCEL_GRACE_S)
            if isinstance(raw, dict):
                result = raw
            clean_cancel = self._proc is not None and self._proc.returncode is None
        except asyncio.TimeoutError:
            log.warning("gemini did not exit session/prompt within %gs of session/cancel; closing process",
                        CANCEL_GRACE_S)
            await self.close()
        except Exception as exc:
            log.warning("gemini session/prompt ended with error after cancel: %s", exc)
            clean_cancel = self._proc is not None and self._proc.returncode is None
            if not clean_cancel:
                await self.close()
        finally:
            if not prompt_task.done():
                prompt_task.cancel()
            await asyncio.gather(prompt_task, return_exceptions=True)
            await self._cancel_requests()
        return clean_cancel, result

    async def _execute_prompt(
        self, blocks: list[dict]
    ) -> tuple[str, dict | None, bool, Any, list[tuple[str, str]]]:
        self._unrecovered_guard_reason = None
        self._refusal_at = None
        self._planner_after_refusal = False
        self._text_after_refusal = False
        self._prompt_had_text = False
        self._touch_activity()

        prompt_task = asyncio.create_task(
            self._call("session/prompt", {"sessionId": self._session_id, "prompt": blocks}, timeout=None)
        )
        watchdog_task = asyncio.create_task(self._watch_prompt(prompt_task))
        try:
            done, _ = await asyncio.wait(
                {prompt_task, watchdog_task}, return_when=asyncio.FIRST_COMPLETED
            )
            if prompt_task in done:
                res = prompt_task.result()
                return "completed", res if isinstance(res, dict) else {}, True, None, []
            trigger = watchdog_task.result()
            if trigger is None:
                res = await prompt_task
                return "completed", res if isinstance(res, dict) else {}, True, None, []
            kind, detail, stalled_tools = trigger
            if kind == "user_interrupt_timeout":
                log.warning("gemini ignored session/cancel for %gs on user stop; closing process", CANCEL_GRACE_S)
                await self.close()
                return kind, None, False, detail, stalled_tools
            clean_cancel, cancel_res = await self._cancel_wedged_prompt(prompt_task)
            return kind, cancel_res, clean_cancel, detail, stalled_tools
        finally:
            if not watchdog_task.done():
                watchdog_task.cancel()
            if not prompt_task.done():
                prompt_task.cancel()
            await asyncio.gather(watchdog_task, prompt_task, return_exceptions=True)
            await self._cancel_requests()

    async def _wait_retry_backoff(self, delay: float) -> bool:
        """Wait up to `delay` seconds before retrying; return False if interrupted."""
        if self._is_stopped():
            return False
        if delay <= 0:
            return not self._is_stopped()
        deadline = time.monotonic() + delay
        while not self._is_stopped():
            rem = deadline - time.monotonic()
            if rem <= 0:
                break
            self._watchdog_wake.clear()
            if self._is_stopped():
                return False
            if self.stop_event is not None:
                stop_wait = asyncio.create_task(self.stop_event.wait())
                wake_wait = asyncio.create_task(self._watchdog_wake.wait())
                try:
                    await asyncio.wait(
                        {stop_wait, wake_wait},
                        timeout=rem,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                finally:
                    for t in (stop_wait, wake_wait):
                        if not t.done():
                            t.cancel()
                    await asyncio.gather(stop_wait, wake_wait, return_exceptions=True)
            else:
                try:
                    await asyncio.wait_for(self._watchdog_wake.wait(), timeout=rem)
                except asyncio.TimeoutError:
                    break
        return not self._is_stopped()

    # ── Provider API ───────────────────────────────────────────────────────
    async def run(self, prompt: str, attachments: list[dict] | None = None) -> TurnResult:
        started = time.monotonic()
        try:
            if self._proc is not None and self._proc.returncode is None:
                self._refuse_customizations()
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
                if attachmod.original_note(a):
                    blocks.append({"type": "text",
                                   "text": f"Attachment [image]: {path} ({attachmod.original_note(a)})"})
            else:
                line = f"Attachment [{a.get('kind') or 'file'}]: {path}"
                if a.get("transcript"):
                    line += "\nTranscript: " + a["transcript"]
                blocks.append({"type": "text", "text": line})
        reminder = self._turn_style_reminder()
        if reminder:
            blocks.append({"type": "text", "text": reminder})
        initial_blocks = list(blocks)
        is_recovery_blocks = False
        await self._cancel_flush_timer()
        self._segment, self._seg_text = 0, []
        self._background_wait = False
        self._bg_wake_tids = set()
        self._bg_wake_deadlines = {}
        self._started, self._finished = set(), set()
        self._tool_labels = {}
        self._guard_refusals_by_tid = {}
        self._refused_tids = set()
        self._interrupted_at = None
        self._in_turn = True
        agg_usage: dict[str, int | None] | None = None
        recoveries = 0
        inline_retries = 0
        active_guard_reason: str | None = None
        stop: str | None = None
        try:
            while True:
                tools_before_attempt = len(self._started)
                seg_before_attempt = self._segment
                kind, r, clean_cancel, detail, stalled_tools = await self._execute_prompt(blocks)
                if r is not None:
                    agg_usage = _merge_usage(agg_usage, r.get("usage"))
                if kind == "user_interrupt_timeout":
                    await self._finalize_unclosed_tools("Canceled when the turn was stopped.")
                    await self._flush()
                    return TurnResult(self._session_id, None, agg_usage,
                                      int((time.monotonic() - started) * 1000), None,
                                      stop_reason="interrupted")
                if kind == "silence_timeout":
                    dur = _format_duration(float(detail))
                    await self._finalize_unclosed_tools(f"Canceled by Divan after {dur} of silence.")
                    await self._flush()
                    if self._is_stopped():
                        return TurnResult(self._session_id, None, agg_usage,
                                          int((time.monotonic() - started) * 1000), None,
                                          stop_reason="interrupted")
                    if stalled_tools:
                        names = ", ".join(lbl for _, lbl in stalled_tools)
                        msg = f"Gemini timed out after {dur} of silence while waiting on {names}."
                    else:
                        msg = f"Gemini timed out after {dur} of silence with no active tool call."
                    return TurnResult(self._session_id, None, agg_usage,
                                      int((time.monotonic() - started) * 1000), None, True,
                                      self._error_detail(msg))
                if kind == "post_refusal_stall":
                    reason = str(detail or "refused by Divan guard")
                    names = ", ".join(lbl for _, lbl in stalled_tools) or "background tool"
                    await self._finalize_unclosed_tools(
                        "Canceled by Divan after the turn stalled following a guard refusal."
                    )
                    if self._is_stopped():
                        await self._flush()
                        return TurnResult(self._session_id, None, agg_usage,
                                          int((time.monotonic() - started) * 1000), None,
                                          stop_reason="interrupted")
                    if clean_cancel and recoveries < MAX_GUARD_RECOVERIES:
                        recoveries += 1
                        active_guard_reason = reason
                        if self._seg_text:
                            await self._flush()
                        log.warning(
                            "gemini stalled after Divan guard refusal (%s) with open tool(s) %s; "
                            "sending recovery prompt (%d/%d)",
                            reason, names, recoveries, MAX_GUARD_RECOVERIES,
                        )
                        blocks = [{"type": "text", "text": _guard_recovery_prompt(reason, canceled_tools=names)}]
                        is_recovery_blocks = True
                        continue
                    await self._flush()
                    if not clean_cancel:
                        msg = (
                            f"Gemini stalled after Divan's guard refused a tool call ({reason}) "
                            f"while {names} was open, and had to be closed after ignoring cancel."
                        )
                    else:
                        msg = (
                            f"Gemini stalled repeatedly after Divan's guard refused tool calls ({reason}) "
                            f"while {names} was open."
                        )
                    return TurnResult(self._session_id, None, agg_usage,
                                      int((time.monotonic() - started) * 1000), None, True,
                                      self._error_detail(msg))

                await self._finalize_unclosed_tools()
                stop = (r or {}).get("stopReason")
                if self._is_stopped() or stop == "cancelled":
                    await self._finalize_unclosed_tools("Canceled when the turn was stopped.")
                    await self._flush_or_discard_inline_error()
                    return TurnResult(session_id=self._session_id, cost_usd=None, usage=agg_usage,
                                      duration_ms=int((time.monotonic() - started) * 1000), num_turns=None,
                                      stop_reason="interrupted")
                inline_err = _parse_inline_api_error("".join(self._seg_text)) if self._seg_text else None
                if inline_err is not None:
                    await self._discard_stream()
                    await self._finalize_unclosed_tools("Interrupted by a Gemini API error.")
                    gem_err = GeminiError({
                        "code": inline_err.code,
                        "status": inline_err.status,
                        "message": inline_err.banner,
                    })
                    if _is_transient_inline_error(inline_err, gem_err):
                        if inline_retries < MAX_INLINE_ERROR_RETRIES:
                            inline_retries += 1
                            delay = INLINE_ERROR_BACKOFF_S * (2 ** (inline_retries - 1))
                            log.warning(
                                "gemini ended turn with inline transient API error (%s %d); "
                                "retrying in %gs (%d/%d)",
                                inline_err.status, inline_err.code, delay,
                                inline_retries, MAX_INLINE_ERROR_RETRIES,
                            )
                            if not await self._wait_retry_backoff(delay):
                                await self._flush_or_discard_inline_error()
                                return TurnResult(
                                    session_id=self._session_id, cost_usd=None, usage=agg_usage,
                                    duration_ms=int((time.monotonic() - started) * 1000),
                                    num_turns=None, stop_reason="interrupted",
                                )
                            if is_recovery_blocks:
                                if len(self._started) > tools_before_attempt or self._segment > seg_before_attempt:
                                    blocks = [{"type": "text", "text": INLINE_RETRY_CONTINUATION_PROMPT}]
                            elif self._started or self._segment > 0:
                                blocks = [{"type": "text", "text": INLINE_RETRY_CONTINUATION_PROMPT}]
                                is_recovery_blocks = True
                            else:
                                blocks = initial_blocks
                            continue
                        exhausted = GeminiError({
                            "code": inline_err.code,
                            "status": inline_err.status,
                            "message": f"{inline_err.banner} (retried {inline_retries} times)",
                        })
                        return await self._failed(exhausted, started, usage=agg_usage)
                    return await self._failed(gem_err, started, usage=agg_usage)
                if (
                    self._unrecovered_guard_reason is not None
                    and not self._text_after_refusal
                    and stop in ("end_turn", None)
                ):
                    reason = self._unrecovered_guard_reason
                    if recoveries < MAX_GUARD_RECOVERIES:
                        recoveries += 1
                        active_guard_reason = reason
                        if self._seg_text:
                            await self._flush()
                        log.warning(
                            "gemini ended turn silently after Divan guard refusal (%s); "
                            "sending recovery prompt (%d/%d)",
                            reason, recoveries, MAX_GUARD_RECOVERIES,
                        )
                        blocks = [{"type": "text", "text": _guard_recovery_prompt(reason)}]
                        is_recovery_blocks = True
                        continue
                    await self._finalize_unclosed_tools("Stopped: Gemini ended while this was running.")
                    await self._flush()
                    msg = f"Gemini stopped repeatedly after Divan's guard refused tool calls ({reason})."
                    return TurnResult(self._session_id, None, agg_usage,
                                      int((time.monotonic() - started) * 1000), None, True,
                                      self._error_detail(msg))
                if recoveries > 0 and not self._prompt_had_text:
                    await self._finalize_unclosed_tools("Stopped: Gemini ended while this was running.")
                    await self._flush()
                    reason = active_guard_reason or "refused by Divan guard"
                    msg = f"Gemini produced no reply after Divan's guard refused a tool call ({reason})."
                    return TurnResult(self._session_id, None, agg_usage,
                                      int((time.monotonic() - started) * 1000), None, True,
                                      self._error_detail(msg))
                break
        except Exception as exc:
            note = (
                "Canceled when the turn was stopped."
                if self._is_stopped()
                else "Stopped: Gemini ended while this was running."
            )
            await self._finalize_unclosed_tools(note)
            return await self._failed(exc, started, usage=agg_usage)
        finally:
            self._in_turn = False
            await self._cancel_requests()
            await self._cancel_flush_timer()
        await self._finalize_unclosed_tools("Stopped: Gemini ended while this was running.")
        await self._flush()
        return TurnResult(session_id=self._session_id, cost_usd=None,
                          usage=agg_usage,
                          duration_ms=int((time.monotonic() - started) * 1000), num_turns=None,
                          stop_reason="interrupted" if stop == "cancelled" else stop)

    async def _failed(
        self,
        exc: Exception,
        started: float,
        *,
        usage: dict[str, int | None] | None = None,
    ) -> TurnResult:
        await self._flush_or_discard_inline_error()
        message = str(exc)
        if getattr(exc, "quota", False):
            # Filed as the sign-in's plan running out, so the pool moves this
            # chat and the others on it; and said in the words the session
            # reads a plan limit by (LIMIT_BLIP_RE).
            await self.emit("limits", {"window": "five_hour", "status": "rejected", "utilization": 1.0,
                                       "resets_at": time.time() + QUOTA_HOLD_S}, False)
            message = f"Gemini usage limit reached: {message}"
        return TurnResult(self._session_id, None, usage, int((time.monotonic() - started) * 1000), None, True,
                          self._error_detail(message), auth_failed=_auth_failed(exc))

    async def _send_cancel(self) -> None:
        if self._proc is None or self._proc.returncode is not None or not self._session_id:
            return
        try:
            await self._send({"method": "session/cancel", "params": {"sessionId": self._session_id}})
        except Exception as exc:
            log.warning("gemini cancel failed: %s", exc)

    async def interrupt(self) -> None:
        self._interrupted_at = time.monotonic()
        self._watchdog_wake.set()
        await self._send_cancel()

    async def close(self) -> None:
        self._in_turn = False
        await self._cancel_flush_timer()
        await self._cancel_requests()
        if self._reader:
            self._reader.cancel()
            await asyncio.gather(self._reader, return_exceptions=True)
            self._reader = None
        await self._cancel_flush_timer()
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
