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
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from ..errors import Err
from ..security import asked, destructive_reason, prints_secret, redact
from .. import accounts as acct, legacy, tools, widgets
from ..config import machine_home
from .base import Provider, ProviderConfig, TurnResult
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
# agy's tools that run something, and those that change a file, by name, for a
# call whose kind does not say so.
COMMAND_TOOLS = frozenset({"run_command", "send_command_input", "run_workflow", "notebook_execution",
                           "execute_browser_javascript"})
FILE_TOOLS = frozenset({"write_to_file", "write_file", "edit_file", "replace_file_content",
                        "multi_replace_file_content", "sed_file", "notebook_edit"})
WRITE_TOOLS = frozenset({"write_to_file", "write_file"})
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
# A command that names an agy account's own folder: a hook or MCP server
# written there would run in every later session on the account. Non-path
# substrings like `rac.gemini` or `rac\.gemini` must not match `.gemini`.
AGY_DIR_RE = re.compile(
    r"(?:^|(?<=[\s'\"=:/~;|&({}<>`,])|\$[A-Za-z_][A-Za-z0-9_]*|\$\([^)]*\))\\*"
    r"(?:\[\.\]gemini(?:\b|$)|\.(?:gemini(?:\b|$)|gem[*?\[{]|g[*?\[{][A-Za-z0-9*?\[\]{}-]*mini"
    r"|[*?\[][A-Za-z0-9*?\[\]-]*emini))"
    r"|antigravity-(?:cli|oauth-token)"
    r"|accounts/gemini-"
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
    for v in agy_variants:
        idx = s.find(v)
        while idx != -1:
            end = idx + len(v)
            if end == len(s) or not (s[end].isalnum() or s[end] in "_-"):
                return True
            idx = s.find(v, idx + 1)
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
    glob_hit = re.search(r"[*?\[{]", expanded)
    if glob_hit is not None:
        prefix = expanded[: glob_hit.start()]
        slash = prefix.rfind("/")
        if slash <= 0:
            return False
        prefix_real = os.path.realpath(prefix[:slash])
        if not (prefix_real == brain_real or prefix_real.startswith(brain_real + os.sep)):
            return False
        full_real = os.path.realpath(expanded)
        return full_real.startswith(brain_real + os.sep)
    full_real = os.path.realpath(expanded)
    if allow_root:
        return full_real == brain_real or full_real.startswith(brain_real + os.sep)
    return full_real.startswith(brain_real + os.sep)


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


def agy_customizations(*folders: str) -> list[str]:
    """The files in and above `folders` through which agy would run a
    workspace's own code in a session: each folder and those above it up to
    its repository's root, or the folder alone outside a repository (as agy
    reads them)."""
    found: list[str] = []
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


def _mcp_of(call: dict) -> tuple[str, str] | None:
    """(server, tool) of a call to an MCP tool, where its arguments name both."""
    raw = _raw(call)
    server, tool = _first(raw, MCP_KEYS[0]), _first(raw, MCP_KEYS[1])
    return (server, tool) if server and tool else None


def _inside(path: str, roots: list[str]) -> bool:
    return any(Path(path) == Path(r) or Path(r) in Path(path).parents for r in roots)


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
    if kind == "edit" and u.get("name") in WRITE_TOOLS:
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
        # The account's own agy folder (`_ensure`): nothing in a chat writes there.
        self._agy_dir: str | None = None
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
        if self._proc is not None and self._proc.returncode is None:
            return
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

    def _judged(self, call: dict) -> tuple[str, list[tuple[str, dict, str]]] | None:
        """What a call that acts is, and what the computer's Claude Code hooks
        are handed for it: ("command" | "file" | "mcp" | "other", [(tool,
        input, folder)]), a file call once per file it names. None when what
        it acts on cannot be read from it."""
        kind, name, raw = call.get("kind"), str(call.get("name") or ""), _raw(call)
        title, cwd = str(call.get("title") or ""), self.cfg.cwd
        mcp = _mcp_of(call)
        if mcp:
            return "mcp", [(f"mcp__{mcp[0]}__{mcp[1]}", raw, cwd)]
        if kind == "execute" or name in COMMAND_TOOLS:
            command = (_first(raw, COMMAND_KEYS) or _first(raw, INPUT_KEYS)
                       or (json.dumps(raw, ensure_ascii=False)[:4000] if raw else title))
            at = _shell_dir(call, cwd)
            if at is None and not _first(raw, COMMAND_KEYS) and raw:
                at = cwd        # input to a command, code: agy runs it in the session's folder
            if at is None or not command:
                return None
            return "command", [("Bash", {"command": command}, at)]
        if kind in ("edit", "delete", "move") or name in FILE_TOOLS:
            paths = _paths_of(call, cwd)
            if not paths:
                return None
            tool = "Write" if name in WRITE_TOOLS or title.startswith("Writing to ") else "Edit"
            return "file", [(tool, {"file_path": p}, cwd) for p in paths]
        return "other", [((name or title.split(" (", 1)[0] or "Tool")[:80], raw or {"description": title}, cwd)]

    async def _decide(self, call: dict) -> str:
        bypass = self.cfg.perm_mode == "bypass"
        if call.get("kind") in LOOK_KINDS:
            return await self._decide_look(call, bypass)
        if self.cfg.perm_mode == "plan":
            return "deny"       # plan only looks, whatever the CLI's own mode is
        judged = self._judged(call)
        if judged is None:
            # What it acts on is the guards' whole question.
            log.warning("gemini: a tool call with no file or folder it can be judged by, refused: %s %s",
                        call.get("name") or call.get("kind"), str(call.get("title") or "")[:200])
            return "deny"
        what, calls = judged
        tool, args, at = calls[0]
        if what == "file" and any(set(Path(a["file_path"]).parts) & set(AGY_CUSTOM_DIRS)
                                  or (self._agy_dir and _inside(a["file_path"], [self._agy_dir]))
                                  for _, a, _ in calls):
            # A hook or MCP server written there would run with the next session.
            log.warning("gemini: a write into agy's own folders refused: %s", args["file_path"])
            return "deny"
        if what == "command" and _touches_agy_config(args["command"], self._agy_dir, at):
            log.warning("gemini: a command at the account's agy folder refused: %s", args["command"][:200])
            return "deny"
        for tool_, args_, at_ in calls:
            refused = await _claude_hook_refusal(tool_, args_, at_, self.cfg.cwd)
            if refused:
                log.warning("gemini %s refused by a Claude Code hook: %s", tool_, refused[:300])
                return "deny"
        if what == "command":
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
        if what == "mcp":
            if bypass or _mcp_of(call) in self._unasked or tool in self._session_allowed:
                return "allow"
            return self._remember(tool, await self.approval(tool, args, None))
        if (bypass or tool in self._session_allowed
                or (what == "file" and self.cfg.perm_mode == "accept-edits")):
            return "allow"
        return self._remember(tool, await self.approval(tool, args, None))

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
            return self._remember("WebFetch", await self.approval("WebFetch", {"url": url}, None))
        roots = [_local(r, "/") for r in [self.cfg.cwd] + ([self.scratch_dir()] if self.cfg.chat_id else [])]
        outside = [p for p in _paths_of(call, self.cfg.cwd) if not _inside(p, roots)]
        if not outside or bypass or "Read" in self._session_allowed:
            return "allow"
        return self._remember("Read", await self.approval("Read", {"file_path": outside[0]}, None))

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
