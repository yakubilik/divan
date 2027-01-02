"""Ustabasi's guard for Gemini (Antigravity) runs: a PreToolUse hook in the account's agy hooks
(supervisor._install_gemini_guard). Before a call that runs or changes something it runs the
computer's Claude Code PreToolUse hooks, the main-checkout guard among them, on the call as
Claude Code would hand it to them, as a Claude worker's own run does.

agy lets a call pass when its hook fails, times out or prints something it cannot read, so this
answers on stdout and exits 0 whatever happens, and anything that goes wrong is a refusal:

  {"decision": "deny", "reason": ...}  a hook refused, or could not say
  {"decision": "allow"}                the worker's call, which its run approves anyway
  {"decision": "ask"}                  not one of Ustabasi's runs: a Divan chat on the same
                                       account, which runs these hooks itself when agy asks it

A verifier only reads, so whatever it would run or change is refused here as well.

Standard library only, run with `python -I`: it is started by agy, with the account's folder as
HOME, so the computer's own HOME is handed in (`--home`) for the hooks it runs.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import unquote, urlparse

#: The whole judgement stays inside this, below the time agy gives the hook
#: (supervisor.GEMINI_GUARD_TIMEOUT_S), so it is this that answers, never agy's timeout.
DEADLINE_S = 240
HOOK_TIMEOUT_S = 60
COMMAND_KEYS = ("CommandLine", "command", "cmd")
INPUT_KEYS = ("Input", "Code", "Script", "Javascript", "input", "code")
DIR_KEYS = ("Cwd", "cwd", "dir_path", "directory", "working_directory")
PATH_KEYS = ("TargetFile", "AbsolutePath", "Path", "FilePath", "File", "NotebookPath", "SourcePath",
             "DestinationPath", "Source", "Destination", "SearchPath", "DirectoryPath", "SearchDirectory",
             "file_path", "path", "target_file")
COMMAND_TOOLS = frozenset({"run_command", "send_command_input", "run_workflow", "notebook_execution",
                           "execute_browser_javascript"})
FILE_TOOLS = frozenset({"write_to_file", "write_file", "edit_file", "replace_file_content",
                        "multi_replace_file_content", "sed_file", "notebook_edit"})
AGY_CUSTOM_DIRS = (".agents", ".agent", "_agents", "_agent")
AGY_CODE_FILES = ("hooks.json", "plugins.json", "plugins", "mcp_config.json", "mcp.json")
_AGY_FILE_PARTS = frozenset({*AGY_CUSTOM_DIRS, ".gemini", "antigravity-cli", "antigravity-oauth-token"})
#: A command that names an agy account's own folder: a hook written there would answer for
#: every later session on the account, Divan's chats included. Non-path substrings like
#: `rac.gemini` or `rac\.gemini` must not match `.gemini`.
AGY_DIR_RE = re.compile(
    r"(?:^|(?<=[\s'\"=:/~;|&({}<>`,])|\$[A-Za-z_][A-Za-z0-9_]*|\$\([^)]*\))\\*"
    r"(?:\[\.\]gemini(?:\b|$)|\.(?:gemini(?:\b|$)|gem[*?\[{]|g[*?\[{][A-Za-z0-9*?\[\]{}-]*mini"
    r"|[*?\[][A-Za-z0-9*?\[\]-]*emini))"
    r"|antigravity-(?:cli|oauth-token)"
    r"|accounts/gemini-",
    re.IGNORECASE,
)
WRITE_TOOLS = frozenset({"write_to_file", "write_file"})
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
    """Whether `cmd` touches an agy config/auth/account folder in an unsafe way."""
    agy_variants = _agy_dir_variants(agy_dir)
    if not _mentions_agy(cmd, agy_variants, cwd):
        return False
    return not _is_safe_brain_command(cmd, agy_dir, agy_variants, cwd)


def _file_touches_agy(
    file_path: str,
    agy_dir: str | None = None,
    extra_dirs: tuple[str, ...] = (),
    cwd: str | None = None,
) -> bool:
    if not file_path:
        return False
    if {part.lower() for part in Path(file_path).parts} & _AGY_FILE_PARTS:
        return True
    variants = tuple(dict.fromkeys([
        *_agy_dir_variants(agy_dir),
        *(v for d in extra_dirs for v in _agy_dir_variants(d)),
    ]))
    return (
        _path_touches_agy(file_path, variants, cwd)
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
        if not folder:
            continue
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


def _first(raw: dict, keys: tuple) -> str | None:
    return next((str(raw[k]) for k in keys if isinstance(raw.get(k), str) and raw[k]), None)


def _local(path: str, cwd: str) -> str:
    if path.startswith("file://"):
        path = unquote(urlparse(path).path)
    return str((Path(cwd) / Path(path).expanduser()).resolve())


def claude_calls(call: dict, cwd: str) -> list[tuple[str, dict, str]] | None:
    """(tool, input, folder) for each thing agy's call does, as Claude Code names it; None when
    what it acts on cannot be read from it."""
    name, raw = str(call.get("name") or ""), call.get("args")
    raw = raw if isinstance(raw, dict) else {}
    if name in COMMAND_TOOLS:
        command = _first(raw, COMMAND_KEYS) or _first(raw, INPUT_KEYS) or json.dumps(raw, ensure_ascii=False)
        return [("Bash", {"command": command}, _local(_first(raw, DIR_KEYS) or ".", cwd))]
    if name in FILE_TOOLS:
        paths = [_local(raw[k], cwd) for k in PATH_KEYS if isinstance(raw.get(k), str) and raw[k].strip()]
        tool = "Write" if name in WRITE_TOOLS else "Edit"
        return [(tool, {"file_path": p}, cwd) for p in dict.fromkeys(paths)] or None
    return [(name or "Tool", raw, cwd)]


def pre_tool_hooks(claude_dir: Path) -> list:
    groups: list = []
    for name in ("settings.json", "settings.local.json"):
        path = claude_dir / name
        if path.exists():
            found = (json.loads(path.read_text(encoding="utf-8")).get("hooks") or {}).get("PreToolUse") or []
            groups += found if isinstance(found, list) else []
    return groups


def refusal(tool: str, tool_input: dict, at: str, project: str, groups: list, home: str,
            deadline: float) -> str | None:
    """Why the hooks refuse this, or None. Exit 2, an answer that blocks or denies, a hook that
    fails or does not answer in time: each is a refusal."""
    payload = json.dumps({"hook_event_name": "PreToolUse", "tool_name": tool,
                          "tool_input": tool_input, "cwd": at}).encode()
    env = {**os.environ, "HOME": home, "CLAUDE_PROJECT_DIR": project}
    for group in groups:
        matcher = str(group.get("matcher") or "*") if isinstance(group, dict) else ""
        try:
            hit = matcher == "*" or re.fullmatch(matcher, tool)
        except re.error:
            hit = False
        for hook in (group.get("hooks") or []) if hit else []:
            if not isinstance(hook, dict) or hook.get("type") != "command" or not hook.get("command"):
                continue
            left = deadline - time.monotonic()
            if left <= 0:
                return "the hooks did not all answer in time"
            try:
                r = subprocess.run(str(hook["command"]), shell=True, cwd=project, env=env, input=payload,
                                   capture_output=True, timeout=min(float(hook.get("timeout") or HOOK_TIMEOUT_S), left))
            except subprocess.TimeoutExpired:
                return f"a hook did not answer in time: {hook['command']}"
            said = r.stderr.decode("utf-8", "replace").strip()
            if r.returncode == 2:
                return said or "refused by a hook"
            if r.returncode != 0:
                return said[-500:] or f"a hook failed (exit {r.returncode})"
            try:
                answer = json.loads(r.stdout or b"{}")
            except ValueError:
                answer = {}
            spec = answer.get("hookSpecificOutput") if isinstance(answer, dict) else None
            spec = spec if isinstance(spec, dict) else {}
            if isinstance(answer, dict) and (answer.get("decision") == "block"
                                             or spec.get("permissionDecision") == "deny"):
                return str(answer.get("reason") or spec.get("permissionDecisionReason") or "refused by a hook")
    return None


def decide(payload: dict, role: str, claude_dir: Path, home: str) -> dict:
    if not role:
        return {"decision": "ask"}
    if role != "worker":
        return {"decision": "deny", "reason": "this run only reads"}
    cwd = str(payload.get("cwd") or os.getcwd())
    calls = claude_calls(payload.get("toolCall") or {}, cwd)
    if calls is None:
        return {"decision": "deny", "reason": "no file or folder this call acts on could be read from it"}
    # agy runs with the account's folder as HOME: its own agy folder is not the worker's to change,
    # and neither is any other one — the computer's own ~/.gemini, another Gemini account's —
    # by a file tool any more than by a command. The variants hold the folder a symlinked
    # .gemini points at, which is where a resolved file path lands.
    agy_dir = str(Path(os.environ.get("HOME") or "/nonexistent").resolve() / ".gemini")
    extra_dirs = (str(Path(home).expanduser() / ".gemini"),) if home else ()
    for tool, tool_input, at in calls:
        if tool == "Bash" and _touches_agy_config(tool_input["command"], agy_dir, at):
            return {"decision": "deny", "reason": "the account's own agy folder is not the run's to touch"}
        if tool in ("Write", "Edit") and _file_touches_agy(tool_input["file_path"], agy_dir, extra_dirs, at):
            return {"decision": "deny", "reason": "an agy folder is not the run's to change"}
    groups, deadline = pre_tool_hooks(claude_dir), time.monotonic() + DEADLINE_S
    for tool, tool_input, at in calls:
        why = refusal(tool, tool_input, at, cwd, groups, home, deadline)
        if why:
            return {"decision": "deny", "reason": why}
    return {"decision": "allow"}


def main() -> None:
    try:
        ap = argparse.ArgumentParser()
        ap.add_argument("--claude-dir", required=True)
        ap.add_argument("--home", required=True)
        a = ap.parse_args()
        payload = json.loads(sys.stdin.read() or "{}")
        answer = decide(payload, os.environ.get("USTABASI_ROLE", ""), Path(a.claude_dir), a.home)
    except BaseException as e:  # noqa: BLE001  anything at all is a refusal, never a pass
        answer = {"decision": "deny", "reason": f"Ustabasi's guard failed: {e!r}"[:500]}
    sys.stdout.write(json.dumps(answer) + "\n")
    sys.stdout.flush()


if __name__ == "__main__":
    main()
