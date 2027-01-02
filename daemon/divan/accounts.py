"""Multiple Claude / Codex / Gemini logins on one computer.

Each account is a separate CLI configuration home:
  Claude → CLAUDE_CONFIG_DIR, Codex → CODEX_HOME, Gemini (Google's Antigravity
  CLI, `agy`) → the `.gemini` folder of the account's own folder, which agy is
  given as `--gemini-dir`, or as HOME where a command takes no such flag.
The machine's own existing login is exposed as the built-in "default" account,
which uses the CLI's normal home (no env override).

Logging in works from the phone: the CLI is run on a pty, the login URL (and,
for Codex, the one-time code) is streamed to the app, and for Claude the code
the user pastes back is written into the pty (Gemini works the same way).
"""
from __future__ import annotations

import asyncio
import calendar
import codecs
import getpass
import hashlib
import json
from datetime import datetime
import logging
import os
import re
import shlex
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
import unicodedata
import tempfile
from contextlib import contextmanager

if sys.platform != "win32":
    import pty
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import urlsplit

from .config import CONFIG_DIR, machine_home, machine_home_moved
from .errors import Err
from . import claude_memory, mail_signin, tools
from . import keychain as keychain_file

log = logging.getLogger("rac.accounts")

ACCOUNTS_DIR = CONFIG_DIR / "accounts"
DEFAULT_ID = "default"

# BEL ends an OSC 8 hyperlink's target, which `setup-token` prints right
# before the same link as text: without it in the set the two ran together.
URL_RE = re.compile(r"https://[^\s\x1b\]\x07]+")
CODE_RE = re.compile(r"\b([A-Z0-9]{4}-[A-Z0-9]{4,6})\b")
# What `claude setup-token` prints around the token, wrapped over as many lines
# as the terminal is narrow. Matched with any spacing: an Ink screen places its
# words with cursor moves, which become spaces here (CURSOR_RE).
TOKEN_START = re.compile(r"\(valid\s+for\s+1\s+year\):")
TOKEN_END = re.compile(r"Store\s+this\s+token")
TOKEN_RE = re.compile(r"sk-ant-[A-Za-z0-9_-]*")
#: How long a `claude setup-token` token works, as the CLI says when it prints one.
TOKEN_LIFE_S = 365 * 24 * 3600
# Only these hosts may be shown to the phone as a login destination.
LOGIN_HOSTS = {"claude.ai", "claude.com", "www.claude.com", "platform.claude.com",
               "console.anthropic.com", "auth.anthropic.com",
               "auth.openai.com", "chatgpt.com", "platform.openai.com",
               "accounts.google.com"}
MAX_LOGINS = 3            # concurrent login sessions per daemon
VERIFY_POLL_S = 10        # between two asks whether Google has verified a new Gemini account
TYPE_ENTER_AFTER_S = 0.4  # between a code typed into `setup-token` and its Enter


def clean_key(key: str | None) -> str:
    """A pasted key or token with every space and line break removed. Keys never
    contain whitespace, and a long `claude setup-token` token copied from a
    terminal often arrives wrapped over two lines."""
    return "".join((key or "").split())


def login_host(url: str) -> str | None:
    """The host a browser would open for `url`, if it is a login host; else None.

    Parsed the way a browser reads it, and strict: an authority with a user,
    a port or a backslash is refused outright, so `https://evil?@claude.ai`,
    `https://evil#@claude.ai` and `https://evil\\@claude.ai` (all of which open
    evil) cannot borrow a login host's name."""
    if "\\" in url:
        return None
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return None
    if parts.scheme != "https" or not host or parts.netloc.lower() != host:
        return None
    return host if host in LOGIN_HOSTS else None

# Every way each tool can be signed in. The app shows these; the ids are the
# contract. `code` means the phone hands a code back, `key` means the phone
# sends a key instead of driving a browser, `here` means the browser opens on
# the computer itself and the phone only waits.
LOGIN_METHODS: dict[str, list[dict]] = {
    "claude": [
        # `claude setup-token`: the same page and code as a subscription
        # sign-in, but what comes back is a token that works for a year where
        # a sign-in ends after 30 days (is_oauth_token). First, so the default.
        # No address: the link goes to the phone or panel, whose browser a
        # person approves in. The consent page now waits on an invisible
        # hCaptcha check that the computer's own browser does not clear.
        {"id": "token", "needs_code": True},
        {"id": "subscription", "wants_email": True, "needs_code": True},
        {"id": "console", "wants_email": True, "needs_code": True},
        {"id": "sso", "wants_email": True, "needs_code": True},
        {"id": "api_key", "needs_key": True},
    ],
    "codex": [
        {"id": "device", "needs_code": False},
        {"id": "browser_here", "needs_code": False, "here": True},
        {"id": "api_key", "needs_key": True},
    ],
    # Antigravity CLI's own Google sign-in (`agy acp --login`): it prints a
    # Google page, whose last step shows a code to paste back. That is the
    # sign-in a Google AI subscription's quota comes with; a key has none.
    "gemini": [
        {"id": "google", "needs_code": True},
    ],
}

# What every Gemini account Divan made has in its agy settings, whatever was
# there: ask before every edit and command, so each one comes to Divan to
# answer (providers/gemini.py). "strict" is the one setting agy's "Auto" and
# "accept-edits" modes do not overrule, and "agentMode" "" keeps a session
# from starting in Auto (agy 1.5.7 made Auto the default); no allow rules of
# its own past that; no telemetry.
AGY_SETTINGS = {"toolPermission": "strict", "agentMode": "", "permissions": {}, "enableTelemetry": False}
# The settings of the computer's own agy under which it approves tool calls
# itself, never asking Divan (`agy_answers_itself`).
AGY_SELF_APPROVING = {"toolPermission": ("always-proceed", "proceed-in-sandbox")}
# What the daemon's environment must not hand agy for an account Divan made: a
# key, Application Default Credentials, Vertex AI or a gateway would sign it in
# as something other than its own Google sign-in (the computer's own account
# may use them).
GEMINI_ADDED_SCRUB = ("GEMINI_API_KEY", "GOOGLE_API_KEY", "AGY_ADC_AUTH", "AGY_ACCOUNT",
                      "GOOGLE_GENAI_USE_VERTEXAI", "GOOGLE_GENAI_USE_GCA", "GOOGLE_CLOUD_ACCESS_TOKEN",
                      "GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_CLOUD_PROJECT", "GOOGLE_CLOUD_PROJECT_ID",
                      "GOOGLE_CLOUD_LOCATION", "GOOGLE_CLOUD_QUOTA_PROJECT", "GOOGLE_GEMINI_BASE_URL")
# How long `agy usage` may take: it asks Google, and a binary macOS holds at a
# "downloaded from the internet" prompt never answers at all.
AGY_TIMEOUT_S = 45


def scrub_gemini_env(env: dict[str, str], added: bool) -> dict[str, str]:
    """`env` without what would sign agy in as anybody else, and with agy's own
    updater off: it is Homebrew's to update (`tools.CASKS`), and a binary that
    replaces itself under a running chat is not one to run. `added`: an account
    Divan made, not the computer's own; its sign-in stays in its own folder's
    token file, never in the login keychain all of them would share."""
    if added:
        for k in [*GEMINI_ADDED_SCRUB, *(k for k in env if k.startswith("AGY_LLM_GATEWAY_"))]:
            env.pop(k, None)
        env["AGY_CLI_FORCE_FILE_TOKEN_STORAGE"] = "true"
    env["AGY_CLI_DISABLE_AUTO_UPDATE"] = "true"
    return env


def gemini_dir(acc: Account) -> Path:
    """The `.gemini` folder agy keeps an account's sign-in, settings and
    conversations in."""
    return Path(acc.home) / ".gemini" if acc.home else machine_home("gemini")


def agy_env(acc: Account) -> dict[str, str]:
    """The environment for an agy command that takes no `--gemini-dir`
    (`usage`, `models`, `-p`): HOME is the account's folder, so its `.gemini` is
    the account's."""
    env = acc.env()
    if acc.home:
        env["HOME"] = acc.home
    return env


@contextmanager
def agy_workdir():
    """A private, empty folder (0700) inside the daemon's own home, made afresh
    and removed after, for an agy command that runs outside any project: agy
    reads the folder it runs in and its parents for project settings and
    customizations."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    base = CONFIG_DIR / "agy-workdir"
    base.mkdir(exist_ok=True, mode=0o700)
    base.chmod(0o700)
    with tempfile.TemporaryDirectory(prefix="divan-agy-", dir=base) as folder:
        yield folder


def agy_usage(acc: Account) -> tuple[dict | None, str]:
    """`agy usage --json` for this account: (the answer, or None where there
    was none, and what it printed). It costs no model turn."""
    cli = tools.find_cli("gemini")
    if not cli:
        return None, "the agy CLI is not installed"
    try:
        with agy_workdir() as folder:
            r = subprocess.run([cli, "usage", "--json"], capture_output=True, text=True,
                               timeout=AGY_TIMEOUT_S, env=agy_env(acc), cwd=folder,
                               stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return None, "agy did not answer in time"
    except OSError as exc:
        return None, str(exc)
    said = (r.stdout or "") + (r.stderr or "")
    try:
        data = json.loads(r.stdout or "")
    except ValueError:
        return None, said
    groups = ((data.get("command") or {}).get("data") or {}).get("groups") if isinstance(data, dict) else None
    return (data, said) if r.returncode == 0 and isinstance(groups, list) else (None, said)


VERIFY_RE = re.compile(r"eligib|verify", re.I)
GOOGLE_LINK_RE = re.compile(r"https://accounts\.google\.com/[^\s\"'<>]+")


# Beside agy's token: the page Google wants a newly signed-in account verified
# at (a phone number), while it has not been. Such an account is not served,
# so it reads as signed out until `agy usage` answers for it.
VERIFY_FILE = "divan-verify.json"
VERIFY_RECHECK_S = 60
_verify_checked: dict[str, float] = {}


def gemini_verify_pending(acc: Account) -> str | None:
    """The page this Gemini account still has to be verified at, or None."""
    data = _read_json(_cred_path(acc).parent / VERIFY_FILE)
    return str(data.get("url") or "the Google account's page") if data else None


def set_gemini_verify(acc: Account, url: str | None) -> None:
    """Remember (or, with None, forget) that Google wants this account verified."""
    path = _cred_path(acc).parent / VERIFY_FILE
    if url:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"url": url, "since": time.time()}), encoding="utf-8")
    else:
        path.unlink(missing_ok=True)


def _recheck_verify(acc: Account) -> None:
    """Forget a pending verification once Google serves the account. Asked at
    most once a minute per account: it is a request to Google."""
    if not gemini_verify_pending(acc) or time.time() - _verify_checked.get(acc.id, 0) < VERIFY_RECHECK_S:
        return
    _verify_checked[acc.id] = time.time()
    data, _ = agy_usage(acc)
    if data is not None:
        set_gemini_verify(acc, None)


def agy_answers_itself(acc: Account) -> str:
    """The setting under which the computer's own agy approves tool calls
    itself ("toolPermission: always-proceed", allow rules), or "" when it
    asks."""
    data = _read_json(_cred_path(acc).parent / "settings.json")
    for key, values in AGY_SELF_APPROVING.items():
        if data.get(key) in values:
            return f"{key}: {data[key]}"
    allow = (data.get("permissions") or {}).get("allow") if isinstance(data.get("permissions"), dict) else None
    return f"allow rules: {', '.join(map(str, allow))[:200]}" if allow else ""


# Ustabasi's guard in a Gemini account's agy hooks (ustabasi/ustabasi/agy_guard.py,
# supervisor._install_gemini_guard): the one hook an account may have. It is
# taken as Ustabasi's only in the form Ustabasi writes, run by an interpreter
# no run can have replaced (root's) from this repository's own copy of it: in
# a chat it answers "ask", so Divan judges the call; a look-alike could answer
# "allow".
USTABASI_GUARD_NAME = "ustabasi-guard"
USTABASI_GUARD = Path(__file__).resolve().parents[2] / "ustabasi" / "ustabasi" / "agy_guard.py"
# Settings agy takes as approving a tool call itself, wherever it reads them.
AGY_ASKING = ("strict", "request-review")


def _ustabasi_guard(entry: Any) -> bool:
    try:
        (group,) = entry["PreToolUse"]
        (hook,) = group["hooks"]
        argv = shlex.split(hook["command"])
        ok = set(entry) == {"PreToolUse"} and hook.get("type", "command") == "command"
    except (KeyError, TypeError, ValueError):
        return False
    if not ok or len(argv) != 7 or (argv[1], argv[3], argv[5]) != ("-I", "--claude-dir", "--home"):
        return False
    try:
        interp = Path(argv[0]).resolve().stat()
    except OSError:
        return False
    return (interp.st_uid == 0 and not interp.st_mode & 0o022
            and Path(argv[2]).resolve() == USTABASI_GUARD)


def _approving(data: Any, where: str, out: list[str]) -> None:
    """Allow rules and self-approving tool settings anywhere in one of agy's
    JSON files."""
    if isinstance(data, dict):
        for k, v in data.items():
            if k == "allow" and v:
                out.append(f"{where}: allow rules")
            elif k == "toolPermission" and v not in AGY_ASKING:
                out.append(f"{where}: toolPermission {v}")
            else:
                _approving(v, where, out)
    elif isinstance(data, list):
        for v in data:
            _approving(v, where, out)


def agy_account_risks(acc: Account) -> list[str]:
    """What in this Gemini account's own agy folder would run code in a session
    or approve a tool call past Divan: any hook but Ustabasi's guard, MCP
    servers, plugins, allow rules. agy loads them in every session on the
    account, so one written there by a chat or a run would answer for every
    chat after it."""
    root, out = gemini_dir(acc), []

    def parsed(f: Path) -> Any:
        """The file's JSON, {} when it is empty, None when it cannot be read as JSON."""
        try:
            text = f.read_text(encoding="utf-8-sig").strip()
            return json.loads(text) if text else {}
        except (OSError, ValueError):
            return None
    hooks = root / "config" / "hooks.json"
    if hooks.exists():
        data = parsed(hooks)
        foreign = (["unreadable"] if not isinstance(data, dict) else
                   [k for k, v in data.items() if not (k == USTABASI_GUARD_NAME and _ustabasi_guard(v))])
        if foreign:
            out.append(f"{hooks} ({', '.join(foreign)})")
    for f in (root / "antigravity-cli" / "hooks.json", root / "config" / "plugins.json"):
        if f.exists():
            out.append(str(f))
    plugins = root / "config" / "plugins"
    if plugins.is_dir() and any(plugins.iterdir()):
        out.append(str(plugins))
    mcp = root / "config" / "mcp_config.json"
    if mcp.exists():
        data = parsed(mcp)
        if not isinstance(data, dict) or data.get("mcpServers"):
            out.append(f"{mcp} (MCP servers)")
    for f in [root / "config" / "config.json", *sorted((root / "config" / "projects").glob("*.json"))]:
        if f.is_file():
            data = parsed(f)
            if data is None:
                out.append(f"{f} (unreadable)")
            _approving(data, str(f), out)
    return out


def gemini_unverified(acc: Account) -> str | None:
    """The Google page a newly signed-in account has to verify itself at (a
    phone number) before Antigravity serves it, or None when it is served, or
    when what stands in the way is something else."""
    data, said = agy_usage(acc)
    if data is not None or not VERIFY_RE.search(said):
        return None
    m = GOOGLE_LINK_RE.search(said)
    return m.group(0).rstrip(").,") if m else None
# The config folder variable each tool reads.
HOME_VARS = {"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME", "gemini": "GEMINI_CLI_HOME"}


def methods_for(provider: str) -> list[dict]:
    return [dict(m) for m in LOGIN_METHODS.get(provider, [])]


def default_method(provider: str) -> str:
    return LOGIN_METHODS[provider][0]["id"] if provider in LOGIN_METHODS else ""


def method_spec(provider: str, method: str) -> dict:
    for m in LOGIN_METHODS.get(provider, []):
        if m["id"] == method:
            return m
    raise Err("unknown_method", "that sign-in method is not available")
# An OSC 8 hyperlink may carry parameters before its target (`8;id=x;https://…`).
# The CLI's exit resets keyboard modes (`ESC[>4m`, `ESC[<u`), the charset (`ESC(B`) and
# the cursor (`ESC 7`/`ESC 8`); unstripped they became the error shown (21 Dec 2026).
ANSI_RE = re.compile(r"\x1b\[[0-9;?<>=]*[a-zA-Z]|\x1b[()][0-9A-Za-z]|\x1b[78]|\x1b\]8;[^;\x07\x1b]*;[^\x07\x1b]*(\x07|\x1b\\)?")
# Cursor moves to a column, or forward: how an Ink screen spaces its words.
CURSOR_RE = re.compile(r"\x1b\[[0-9]*[GC]")


class _PosixPty:
    """The CLI on a real pty (macOS / Linux)."""

    def __init__(self, cmd: list[str], env: dict[str, str]):
        self.master, slave = pty.openpty()
        self.proc = subprocess.Popen(cmd, stdin=slave, stdout=slave, stderr=slave,
                                     close_fds=True, env=env, start_new_session=True)
        os.close(slave)

    def read(self) -> bytes | None:
        """Blocking. b"" at EOF."""
        try:
            return os.read(self.master, 65536)
        except OSError:
            return b""

    def write(self, data: bytes) -> None:
        os.write(self.master, data)

    def alive(self) -> bool:
        return self.proc.poll() is None

    def kill(self) -> None:
        if self.alive():
            try:
                os.killpg(os.getpgid(self.proc.pid), signal.SIGTERM)
            except Exception:
                self.proc.terminate()
            try:
                self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(self.proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                self.proc.wait(timeout=2)

    def close(self) -> None:
        try:
            os.close(self.master)
        except OSError:
            pass


class _WinPty:
    """The CLI on a ConPTY through pywinpty (Windows has no `pty` module).
    `.cmd` shims (npm installs) need cmd.exe in front; the SDK-bundled
    claude.exe runs directly."""

    def __init__(self, cmd: list[str], env: dict[str, str]):
        from winpty import PtyProcess
        if cmd[0].lower().endswith((".cmd", ".bat")):
            cmd = ["cmd.exe", "/c", *cmd]
        # Wide enough that the sign-in link (about 400 characters) stays on one
        # line: at 160 columns ConPTY wrapped it and the phone got a link cut
        # before its scope ("Missing scope parameter", 21 Dec 2026).
        self.proc = PtyProcess.spawn(cmd, env=env, dimensions=(40, 2000))

    def read(self) -> bytes | None:
        """b"" at EOF, None when there is nothing to read yet."""
        try:
            s = self.proc.read(65536)
        except EOFError:
            return b""
        except Exception:
            return b"" if not self.proc.isalive() else None
        if not s:
            if not self.proc.isalive():
                return b""
            time.sleep(0.05)
            return None
        return s.encode("utf-8", "replace")

    def write(self, data: bytes) -> None:
        self.proc.write(data.decode("utf-8", "replace"))

    def alive(self) -> bool:
        return self.proc.isalive()

    def kill(self) -> None:
        if self.alive():
            try:
                self.proc.terminate(force=True)
            except Exception:
                pass

    def close(self) -> None:
        try:
            self.proc.close()
        except Exception:
            pass


def _spawn_pty(cmd: list[str], env: dict[str, str]):
    return _WinPty(cmd, env) if sys.platform == "win32" else _PosixPty(cmd, env)


@dataclass
class Account:
    id: str
    provider: str                 # claude | codex | gemini
    label: str
    created_at: float = field(default_factory=time.time)
    # None for the built-in account: it uses the CLI's own home
    home: str | None = None
    # a sign-in copied from another computer: revoking it there would sign that
    # computer out too, so this account is only ever cleared locally
    imported: bool = False
    # signed in with a key rather than an account: the tool reads it from the
    # environment, so it is kept here rather than in the tool's own store
    api_key: str | None = None
    # When that key stops working, where it is known: a year after a
    # `claude setup-token` run here made it (the token method). A pasted key
    # says nothing about its own age, so None there.
    key_expires_at: float | None = None
    # The people of a shared Mac whose own daemons were given this sign-in
    # (`account.share`), so the admin's list can say who has it.
    shared_with: list[str] = field(default_factory=list)
    # A rejected browser login must stay rejected across refreshes and restarts.
    expected_email: str | None = None
    # filled in by refresh()
    logged_in: bool = False
    detail: str = ""              # e-mail or plan, whatever the CLI reports
    # the tier the sign-in is on ("max", "pro", "team", "api", …). The phone
    # shows it above the chat, so what is being spent is visible before it
    # is spent; empty when the CLI does not say.
    plan: str = ""
    # when this sign-in stops working and has to be made again, where the tool
    # writes one down. None on a sign-in with no end (a key), on a tool that
    # keeps its credentials somewhere this cannot read (a keychain), and on one
    # that does not say — which is not the same as a sign-in that never expires,
    # so the panel says nothing rather than guessing.
    expires_at: float | None = None
    # When a turn on this sign-in was refused as "OAuth session expired" even
    # after a fresh CLI process tried again (`ChatSession._turn`). The CLI's
    # own `auth status` only reads whether a token is on disk, so it keeps
    # saying "logged in" about a sign-in whose refresh token is dead — and
    # every chat opened on it failed. Held here, in memory, until the stored
    # sign-in changes (a new login, or a refresh that worked) or AUTH_HOLD_S
    # passes; until then `refresh` reports the account as signed out.
    auth_failed_at: float | None = None
    # The refusal whose hold last ran out, while nothing since says the
    # sign-in works again: no credentials written after it, no turn that
    # worked on it, no new sign-in. A refusal while this stands is held for
    # AUTH_REPEAT_HOLD_S instead of AUTH_HOLD_S.
    auth_lapsed_at: float | None = None
    # What the fields above `refresh` fills in are: the CLI's own last answer
    # for this sign-in. Never copied (`replace` leaves it False), so a copy
    # made to try a new sign-in on is not taken for the account it was made
    # from, and cleared where the sign-in is changed in place.
    answered: bool = field(default=False, init=False, repr=False, compare=False)

    def env(self) -> dict[str, str]:
        """Environment for running this account's CLI."""
        e = dict(os.environ)
        e.pop("CLAUDE_CODE_ENTRYPOINT", None)
        if self.provider != "claude":
            e.pop(HOME_VARS[self.provider], None)
        # The built-in account uses the tool's own folder, which the tool finds
        # by itself — unless this daemon was pointed at another (`machine_home`).
        home = self.home or machine_home_moved(self.provider)
        if home:
            Path(home).mkdir(parents=True, exist_ok=True)
            # agy has no variable for its folder: it is given `--gemini-dir`,
            # or HOME where a command takes no flag (`agy_env`)
            if self.provider != "gemini":
                e[HOME_VARS[self.provider]] = home
        if self.provider == "gemini":
            scrub_gemini_env(e, added=bool(self.home))
        if self.provider == "claude":
            # an inherited key or token would silently sign in an account that is not
            e.pop("ANTHROPIC_API_KEY", None)
            e.pop("CLAUDE_CODE_OAUTH_TOKEN", None)
            if self.api_key:
                e["CLAUDE_CODE_OAUTH_TOKEN" if is_oauth_token(self.api_key)
                  else "ANTHROPIC_API_KEY"] = self.api_key
        return e

    def public(self) -> dict:
        return {"id": self.id, "provider": self.provider, "label": self.label,
                "logged_in": self.logged_in, "detail": self.detail, "plan": self.plan,
                "imported": self.imported, "has_key": bool(self.api_key),
                "expires_at": self.expires_at, "shared_with": list(self.shared_with),
                "is_default": self.home is None}


def default_accounts() -> list[Account]:
    return [
        Account(id=DEFAULT_ID + "-claude", provider="claude", label="This computer's account"),
        Account(id=DEFAULT_ID + "-codex", provider="codex", label="This computer's account"),
        Account(id=DEFAULT_ID + "-gemini", provider="gemini", label="This computer's account"),
    ]


def sign_in_expiry(acc: Account) -> float | None:
    """When this sign-in has to be made again, in epoch seconds.

    The tools keep two tokens: a short-lived one they renew by themselves every
    few hours, and a long-lived one that *is* the sign-in. Only the second is
    worth telling anybody about — a panel warning every morning that something
    expires in three hours would be a panel nobody reads — so this is the
    refresh token's own end and nothing else.

    Claude writes that date next to the tokens; Codex keeps its own inside the
    token, and a token is not a thing this opens. Never raises, and never reads
    anything but that one number: what is beside it is not touched, logged or
    sent anywhere. A key has no end unless a token method run here gave it one
    (`key_expires_at`), a sign-in kept in a keychain cannot be read
    from here, and a tool that says nothing gets None — which is not the same
    as a sign-in that never expires, so the panel then says nothing about one.
    """
    if acc.api_key:
        return getattr(acc, "key_expires_at", None)
    if acc.provider != "claude":
        return None
    try:
        data = json.loads(_cred_path(acc).read_text())
        at = (data.get("claudeAiOauth") or {}).get("refreshTokenExpiresAt")
        # Written in milliseconds by the tool, and only believed when it is a
        # date rather than a zero or a string.
        return float(at) / 1000 if isinstance(at, (int, float)) and at > 0 else None
    except Exception:
        return None


# How long a sign-in that failed to authenticate stays signed out when its
# stored credentials were not rewritten since. 13 Nov 2026: both signed-in
# Claude accounts were refused once within a minute (11:19), worked again a
# moment later, and stayed held for the six hours this used to be; every new
# chat failed with "no account is signed in". Half an hour lets a passing
# refusal heal; a sign-in that is really dead costs one more refused try.
AUTH_HOLD_S = 30 * 60
# How long a sign-in is held when it is refused again after a hold ran out,
# with nothing in between saying it works. 26 Dec 2026: a revoked token still
# read as "logged in", the half-hour hold forgot it each time, and nearly every
# new chat started on it: 26 account switches in a day, up to 93 s lost each.
AUTH_REPEAT_HOLD_S = 6 * 3600


def auth_broken(acc: Account, now: float | None = None) -> bool:
    """Whether a failed authentication still stands against this sign-in.

    Cleared, and False, once the stored credentials were written after the
    failure — somebody signed in again, or a refresh got through — or once the
    hold runs out: AUTH_HOLD_S for a first refusal, AUTH_REPEAT_HOLD_S for one
    that came again after an earlier hold ran out (`auth_lapsed_at`)."""
    at = acc.auth_failed_at
    if at is None:
        return False
    now = time.time() if now is None else now
    written = _cred_written_at(acc)
    if written is not None and written > at:
        acc.auth_failed_at = acc.auth_lapsed_at = None
        return False
    lapsed = acc.auth_lapsed_at
    if lapsed is not None and (lapsed >= at or (written is not None and written > lapsed)):
        acc.auth_lapsed_at = lapsed = None
    if now - at > (AUTH_HOLD_S if lapsed is None else AUTH_REPEAT_HOLD_S):
        acc.auth_failed_at, acc.auth_lapsed_at = None, at
        return False
    return True


def refresh(acc: Account) -> Account:
    """Ask the CLI whether this account is signed in. Never raises.

    Asked on a copy, and the answer written back in one step. The account
    used to be set to signed out first and filled in once the CLI answered,
    and whatever read it meanwhile (an overlapping `account.list`, a chat
    choosing its sign-in) saw a signed-in account as signed out: two of them
    read as {logged_in: False} (8 Dec 2026).

    A CLI that gives no answer (it timed out, could not be started, or printed
    no status) is not a CLI saying "signed out": an account the CLI has
    answered for (`answered`) keeps what it last said, and the log says why.
    Anything else, a copy made for a new sign-in among them, is then not known
    to be signed in."""
    found = _status(replace(acc), acc)
    acc.__dict__.update({k: getattr(found, k) for k in UNKNOWN})
    acc.answered = acc.answered or found.answered
    return acc


#: What `refresh` says of a sign-in, as it reads before anything is known.
UNKNOWN = {"logged_in": False, "detail": "", "plan": "", "expires_at": None}


class _NoAnswer(Exception):
    """The status command ran and said nothing it could be read by."""


def _ask(acc: Account) -> tuple[bool, str, str, dict]:
    """The CLI's answer for `acc`: (signed in, whose, plan, what `claude auth
    status` printed). Raises where there is no answer to give."""
    if acc.provider == "claude":
        cli = tools.find_cli("claude")
        if not cli:
            return False, "the claude CLI is not installed", "", {}
        r = subprocess.run([cli, "auth", "status"], capture_output=True, text=True,
                           timeout=25, env=acc.env())
        data = json.loads(r.stdout or "null")
        if not isinstance(data, dict) or "loggedIn" not in data:
            raise _NoAnswer("no status in what it printed")
        logged_in = bool(data.get("loggedIn"))
        detail = data.get("email") or data.get("authMethod") or ""
        # a key bills API usage and has no tier at all; saying "api" is
        # the honest answer there, not a blank.
        plan = str(data.get("subscriptionType") or "").strip().lower()
        if not plan and logged_in and is_oauth_token(acc.api_key):
            plan = "subscription"
        if not plan and logged_in:
            plan = "api" if (acc.api_key or data.get("apiProvider") not in (None, "firstParty")
                             or data.get("authMethod") not in (None, "claude.ai")) else ""
        return logged_in, detail, plan, data
    if acc.provider == "gemini":
        if not tools.find_cli("gemini"):
            return False, "the agy CLI (Gemini) is not installed", "", {}
        _recheck_verify(acc)
        return (*_gemini_status(acc), {})
    cli = tools.find_cli("codex")
    if not cli:
        return False, "the codex CLI is not installed", "", {}
    if acc.home:
        Path(acc.home).mkdir(parents=True, exist_ok=True)
    r = subprocess.run([cli, "login", "status"], capture_output=True, text=True,
                       timeout=25, env=acc.env())
    out = (r.stdout or "") + (r.stderr or "")
    if not out.strip():
        raise _NoAnswer("it printed nothing")
    logged_in = "Logged in" in out
    detail = out.strip().splitlines()[0][:80]
    m = re.search(r"\(([^)]{1,20})\)", detail)
    plan = ""
    if logged_in:
        plan = ("api" if acc.api_key or "api key" in out.lower()
                else m.group(1).strip().lower() if m else "")
    return logged_in, detail, plan, {}


def _status(acc: Account, real: Account) -> Account:
    """`refresh`'s asking, done on `acc`, a copy of `real`. A failed
    authentication that no longer stands is cleared on `real` itself."""
    try:
        logged_in, detail, plan, data = _ask(acc)
    except Exception as exc:
        why = (f"no answer in {exc.timeout:g} s" if isinstance(exc, subprocess.TimeoutExpired)
               else str(exc)[:120] or type(exc).__name__)
        log.warning("account=%s: the %s CLI gave no sign-in status (%s); %s", acc.id, acc.provider, why,
                    "keeping its last answer" if real.answered else "not known to be signed in")
        if not real.answered:
            acc.__dict__.update(UNKNOWN)
        answered, data = False, {}
    else:
        answered = acc.answered = True
        acc.logged_in, acc.detail, acc.plan, acc.expires_at = logged_in, detail, plan, None
    if acc.logged_in and auth_broken(real):
        acc.logged_in = False
        acc.detail = "sign-in expired — sign in again"
    if (acc.logged_in and acc.expected_email
            and acc.detail.strip().casefold() != acc.expected_email.strip().casefold()):
        acc.logged_in = False
        acc.detail = "sign-in identity does not match — sign in again"
    if answered and acc.logged_in:
        acc.expires_at = sign_in_expiry(acc)
        if acc.expires_at is None and acc.provider == "claude":
            # On a Mac the tokens sit in the keychain, out of sign_in_expiry's
            # reach; the CLI reports the same end itself (25 Nov 2026: a
            # 30-day sign-in ran out with no warning).
            acc.expires_at = _iso_epoch(data.get("loginExpiresAt"))
    return acc


def _gemini_status(acc: Account) -> tuple[bool, str, str]:
    """(signed in, whose, plan) of a Gemini account. agy keeps its Google
    sign-in in one file (`_cred_path`), the address it is for beside the token,
    so that file is the answer. Like `claude auth status`, this cannot tell a
    revoked token from a good one; a turn refused for it is (`auth_broken`).
    The computer's own agy may be set to a key instead ("modelProvider":
    "gemini"), which bills per call."""
    data = _read_json(_cred_path(acc))
    token = data.get("token") if isinstance(data.get("token"), dict) else {}
    if token.get("refresh_token") and gemini_verify_pending(acc):
        return False, f"{data.get('id_token_email') or 'Google account'}: Google wants it verified first", ""
    if token.get("refresh_token"):
        return True, str(data.get("id_token_email") or "Google account"), ""
    keyed = (not acc.home and bool(os.environ.get("GEMINI_API_KEY"))
             and _read_json(_cred_path(acc).parent / "settings.json").get("modelProvider") == "gemini")
    return (True, "API key", "api") if keyed else (False, "", "")


def write_gemini_settings(acc: Account) -> None:
    """Pin `AGY_SETTINGS` in the agy settings of a Gemini account Divan made,
    and take a key out of them: such an account is its Google sign-in. The
    computer's own account is the person's, and left as it is."""
    if not acc.home:
        return
    path = _cred_path(acc).parent / "settings.json"
    data = _read_json(path)
    merged = {**data, **AGY_SETTINGS}
    merged.pop("modelProvider", None)
    if merged == data and path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(merged, indent=2), encoding="utf-8")


IMPORT_RE = re.compile(r"^@(\S+)\s*$")


def machine_instructions() -> str:
    """The computer's own CLAUDE.md with its whole-line `@path` imports written
    out in place; empty where there is none."""
    src = machine_home("claude") / "CLAUDE.md"
    return _expand_imports(src, 0, set()) if src.is_file() else ""


def _expand_imports(path: Path, depth: int, seen: set) -> str:
    try:
        real = path.resolve()
        text = real.read_text(encoding="utf-8")
    except OSError:
        return ""
    if real in seen or depth > 5:
        return ""
    seen.add(real)
    out = []
    for line in text.splitlines():
        m = IMPORT_RE.match(line.strip())
        if m:
            target = Path(m.group(1)).expanduser()
            out.append(_expand_imports(target if target.is_absolute() else real.parent / target, depth + 1, seen))
        else:
            out.append(line)
    return "\n".join(out) + "\n"


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def google_refresh_token(acc: Account) -> str | None:
    """The Google token a Gemini sign-in renews itself with. Google keeps one
    valid across renewals (agy writes only a new access token beside it), so
    copies of it work side by side: this is what sharing a Gemini sign-in hands
    to a person's daemon (`agy_token`)."""
    token = (_read_json(_cred_path(acc)).get("token") or {}).get("refresh_token")
    return token if isinstance(token, str) and token else None


def agy_token(blob: dict) -> dict | None:
    """A Gemini sign-in as agy's token file holds it, from that file as it is
    or from a refresh token alone (`google_refresh_token`, what a person's
    daemon is given when one is shared); None when it is neither. An access
    token that has already expired is renewed on first use."""
    token = blob.get("token")
    if isinstance(token, dict) and isinstance(token.get("refresh_token"), str) and token["refresh_token"]:
        return blob
    rt = blob.get("refresh_token")
    if not isinstance(rt, str) or not rt:
        return None
    return {"token": {"access_token": "", "token_type": "Bearer", "refresh_token": rt,
                      "expiry": "1970-01-01T00:00:00Z"}, "auth_method": "consumer"}


def _iso_epoch(value) -> float | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


async def complete_on_cancel(operation):
    """Keep ownership until blocking credential work really stops.

    Cancelling to_thread only cancels its waiter, not a CLI or a file write.
    Repeated request cancellations must not release the account.
    """
    task = asyncio.ensure_future(operation)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        # Retrieve failures even when the caller can no longer receive them.
        if not task.cancelled():
            task.exception()
        raise


class LoginSession:
    """One in-flight CLI login, driven from the phone.

    The pty is read by a dedicated thread — an event-loop read with a timeout
    abandons a blocked `os.read` and loses whatever it later returns, which
    matters because Codex prints nothing for minutes while it polls.
    """

    def __init__(self, account: Account, emit: Callable[[str, dict], Awaitable[None]],
                 email: str | None = None, method: str | None = None,
                 api_key: str | None = None, captchas=None, install=None, keep_key=None):
        self.account = account
        self.install = install
        # The token method's store: (token, expires_at) -> (account, ok, why),
        # the server's own path for a pasted key.
        self.keep_key = keep_key
        # The token `claude setup-token` printed, once whole, and when it runs
        # out; and the lines of it while they arrive, which never reach
        # `lines` (or any log).
        self._token: str | None = None
        self._token_ends: float | None = None
        self._token_buf: list[str] | None = None
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._candidate: Account | None = None
        self._keep_candidate = False
        # The page Google last wanted this Gemini sign-in verified at, while it
        # still does (`_gemini_verified`).
        self._verify_link: str | None = None
        # The daemon's captcha desk (captcha.py): a check claude.ai puts up in
        # the computer's browser is handed to the phone through it.
        self.captchas = captchas
        self.captcha_id: str | None = None
        self._captcha_tried = 0.0
        self._mail_prompt: dict | None = None
        self.emit = emit
        # The token method needs somewhere to keep what it makes (`keep_key`);
        # a session given none can only be one where the CLI keeps its own.
        ways = [m["id"] for m in LOGIN_METHODS.get(account.provider, []) if keep_key or m["id"] != "token"]
        self.method = method or (ways[0] if ways else "")
        if self.method not in ways:
            raise Err("unknown_method", "that sign-in method is not available")
        self.spec = method_spec(account.provider, self.method)
        self.api_key = clean_key(api_key) or None
        if self.spec.get("needs_key") and not self.api_key:
            raise Err("key_required", "paste the key for that sign-in method")
        # Pre-fills the address on the sign-in page, so the code goes to the
        # right mailbox and the user does not type it on a phone keyboard.
        self.email = (email or "").strip() or None
        self.pty: _PosixPty | _WinPty | None = None
        self.lines: list[str] = []     # complete lines only; partials wait
        self._partial = ""
        self.url: str | None = None
        self.url_host: str | None = None
        self.code: str | None = None
        self.needs_code = bool(self.spec.get("needs_code"))
        self.done = False
        self.started_at = time.time()
        self.ok = False
        self.error: str | None = None
        self.error_code: str | None = None
        self.expires_at = 0.0
        self._queue: asyncio.Queue[bytes | None] = asyncio.Queue()
        self._task: asyncio.Task | None = None
        self._reader: threading.Thread | None = None
        # The computer drives the sign-in page itself and asks the phone only
        # for the e-mailed code or link (mail_signin.py). None when it is not
        # in use or has given up, and the page went to the phone instead.
        self.mail: mail_signin.MailSignIn | None = None
        self.mailed = False

    # ── lifecycle ──────────────────────────────────────────────────────────
    async def start(self) -> None:
        cli = await tools.find_cli_async(self.account.provider)
        if not cli:
            raise Err("cli_missing", f"the {self.account.provider} CLI is not installed")
        cmd = self._command(cli)
        home = _cred_path(self.account).parent / ".divan-login"
        self._candidate = replace(self.account, home=str(home), api_key=None,
                                  expected_email=None, auth_failed_at=None, auth_lapsed_at=None)
        if home.exists():
            try:
                request = json.loads((home / "verified-request.json").read_text())
            except (OSError, ValueError):
                request = None
            # The identity reads the keychain (a `security` run): off the loop.
            staged = (await asyncio.to_thread(_staged_token, home)) if self.method == "token" else None
            if (request == await asyncio.to_thread(self._signin_request)
                    and (self.method != "token" or staged)):
                # Only a verified attempt for this identity may skip login, or
                # a token `setup-token` printed for it that could not be kept.
                if staged:
                    self._token, self._token_ends = staged
                self._keep_candidate = True
                await self._finish()
                return
            await asyncio.to_thread(self._cleanup_candidate)
            self._candidate = replace(self.account, home=str(home), api_key=None,
                                      expected_email=None, auth_failed_at=None, auth_lapsed_at=None)
        home.mkdir(parents=True, mode=0o700)
        env = self._candidate.env()
        env.update({"TERM": "xterm-256color", "FORCE_COLOR": "0", "NO_COLOR": "1"})
        if self.account.provider == "gemini":
            # agy's sign-in takes no folder flag: the staged home is its HOME
            write_gemini_settings(self._candidate)
            env["HOME"] = str(home)
        if self.spec.get("here"):
            # the point of this method is the browser opening on the computer
            env.pop("BROWSER", None)
        else:
            # keep the sign-in inside the phone: no window should pop up there
            env.update({"BROWSER": "/usr/bin/true", "DISPLAY": ""})
        # a key belonging to the shell must never leak into an account's login
        env.pop("ANTHROPIC_API_KEY", None)
        env.pop("OPENAI_API_KEY", None)
        log.info("login start account=%s method=%s cmd=%s", self.account.id, self.method, cmd[1:])
        try:
            self.pty = _spawn_pty(cmd, env)
        except BaseException:
            await asyncio.to_thread(self._cleanup_candidate)
            raise
        self.expires_at = time.time() + 15 * 60
        if self.spec.get("needs_key"):
            # `codex login --with-api-key` reads the key from its input
            self.pty.write((self.api_key + "\n").encode())
        loop = asyncio.get_running_loop()
        self._reader = threading.Thread(target=self._read_forever, args=(loop, self.pty), daemon=True)
        self._reader.start()
        self._task = asyncio.create_task(self._pump())

    def _command(self, cli: str) -> list[str]:
        p = self.account.provider
        if p == "gemini":
            # It prints Google's page, takes the code (or the page's whole
            # address) on its input, says whose sign-in it is and ends.
            return [cli, "acp", "--login", "--disable-telemetry"]
        if p == "claude":
            if self.method == "token":
                # It takes no address; the link goes to the phone or panel.
                return [cli, "setup-token"]
            flag = {"subscription": "--claudeai", "console": "--console", "sso": "--sso"}.get(self.method)
            if flag is None:
                # a key is not a browser flow; the server stores it instead
                raise Err("unknown_method", "that sign-in method is not available")
            return [cli, "auth", "login", flag] + (["--email", self.email] if self.email else [])
        if self.method == "api_key":
            return [cli, "login", "--with-api-key"]
        if self.method == "browser_here":
            return [cli, "login"]
        return [cli, "login", "--device-auth"]

    def _read_forever(self, loop: asyncio.AbstractEventLoop, tty) -> None:
        """Blocking reads on their own thread; every byte reaches the queue."""
        try:
            while True:
                chunk = tty.read()
                if chunk is None:          # nothing yet (Windows), keep polling
                    continue
                if not chunk:
                    break
                loop.call_soon_threadsafe(self._queue.put_nowait, chunk)
        finally:
            loop.call_soon_threadsafe(self._queue.put_nowait, None)

    async def _pump(self) -> None:
        try:
            while True:
                if self.pty and not self.pty.alive():
                    await asyncio.sleep(0.2)          # let the last output arrive
                    await self._drain_nowait()
                    await self._gemini_verified()
                    await self._finish()
                    return
                try:
                    chunk = await asyncio.wait_for(self._queue.get(), 2)
                except asyncio.TimeoutError:
                    if time.time() > self.expires_at:
                        self.error, self.error_code = "the sign-in timed out", "login_timeout"
                        await self._finish(force=True)
                        return
                    continue
                if chunk is None:
                    await self._finish()
                    return
                self._feed(chunk)
                await self._scan()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.error = str(exc)[:200]
            await self._finish(force=True)

    async def _gemini_verified(self) -> None:
        """Signed in is not yet served: Google has a new account verify itself
        (a phone number) before Antigravity serves it, at a page `agy usage`
        names. That page is the sign-in's next step on the phone, as its own
        prompt, and the sign-in ends once Google says yes, or at the session's
        own end, still signed in (a turn then says why it is refused)."""
        if (self.account.provider != "gemini" or self._candidate is None or self.done
                or not _cred_path(self._candidate).exists()):
            return
        shown = None
        while not self.done and time.time() < self.expires_at:
            link = await asyncio.to_thread(gemini_unverified, self._candidate)
            self._verify_link = link
            if link is None:
                return
            if link != shown:
                shown = link
                log.info("login account=%s: Google asks the account to verify itself", self.account.id)
                await self.emit("account.login.prompt", {
                    "account_id": self.account.id, "provider": self.account.provider,
                    "url": link, "url_host": login_host(link), "code": None, "needs_code": False,
                    "verify": True, "expires_at": self.expires_at})
            await asyncio.sleep(VERIFY_POLL_S)

    async def _drain_nowait(self) -> None:
        while not self._queue.empty():
            c = self._queue.get_nowait()
            if c:
                self._feed(c)
        await self._scan()

    def _feed(self, chunk: bytes) -> None:
        # Cut into lines before the escapes are read: a read can end inside an
        # escape or a character, and half of either inside the token is a
        # wrong token.
        self._partial += self._decoder.decode(chunk)
        *complete, self._partial = re.split(r"\r\n?|\n", self._partial)
        for raw in complete:
            # Whatever the markers missed (a redraw, a second token after the
            # end marker) is masked all the same.
            line = TOKEN_RE.sub("[token]", self._divert(ANSI_RE.sub("", CURSOR_RE.sub(" ", raw))))
            if line.strip():
                self.lines.append(line)

    def _divert(self, line: str) -> str:
        """`line` with the token `claude setup-token` prints taken out of it.

        The token arrives wrapped, so a pattern finds only its first piece;
        everything from the line that announces it (or that starts it) to the
        line after it is kept aside here instead. What would reach a log or the
        phone — `lines`, the error made of the last one — never holds it. Lines
        after a token with no end to it stay aside too: losing those is better
        than showing it."""
        head = ""
        if self._token_buf is None:
            m = TOKEN_START.search(line) or TOKEN_RE.search(line)
            if not m:
                return line
            cut = m.end() if m.re is TOKEN_START else m.start()
            head, line = line[:cut], line[cut:]
            self._token_buf = []
        end = TOKEN_END.search(line)
        if not end:
            self._token_buf.append(line)
            return head
        self._token_buf.append(line[:end.start()])
        token = "".join("".join(self._token_buf).split())
        self._token_buf = None
        if re.fullmatch(r"sk-ant-oat[A-Za-z0-9_-]+", token):
            self._token = token
        return head + " [token] " + line[end.start():]

    # ── parsing ────────────────────────────────────────────────────────────
    async def _scan(self) -> None:
        changed = False
        if not self.url:
            for line in self.lines:
                for m in URL_RE.finditer(line):
                    u = m.group(0).rstrip(").,")
                    host = login_host(u)
                    if host:
                        self.url, self.url_host, changed = u, host, True
                        break
                if self.url:
                    break
        if not self.code and self.account.provider == "codex":
            for i, line in enumerate(self.lines):
                if "one-time code" in line.lower():
                    for cand in self.lines[i:i + 3]:
                        m = CODE_RE.search(cand)
                        if m:
                            self.code, changed = m.group(1), True
                            break
                if self.code:
                    break
        if changed and self.url and self._start_mail():
            return
        if changed:
            log.info("login prompt account=%s after=%.1fs url=%s code=%s",
                     self.account.id, time.time() - self.started_at,
                     bool(self.url), bool(self.code))
            await self.emit("account.login.prompt", {
                "account_id": self.account.id, "provider": self.account.provider,
                "url": self.url, "url_host": self.url_host,
                "code": self.code, "needs_code": self.needs_code,
                "expires_at": self.expires_at,
            })

    # ── the computer signs in, the phone brings the e-mail ─────────────────
    def _start_mail(self) -> bool:
        """Hand the sign-in page to a browser on this computer instead of the
        phone. Only for a claude.ai subscription with an address to fill in,
        and only when a browser is there to do it."""
        if (self.mail is not None or self.mailed or self.account.provider != "claude"
                or self.method != "subscription" or not self.email
                or os.environ.get("DIVAN_MAIL_SIGNIN") == "0"):
            return False
        browser = mail_signin.find_browser()
        if not browser:
            return False
        log.info("login account=%s: the computer drives the sign-in page", self.account.id)
        self.mail = mail_signin.MailSignIn(
            self.url, self.email, CONFIG_DIR,
            on_waiting=self._mail_waiting, on_code=self._mail_code,
            on_give_up=self._mail_give_up, on_captcha=self._mail_captcha, browser=browser)
        self.mailed = True
        self.mail.start()
        return True

    async def _mail_emit(self, **extra) -> None:
        self._mail_prompt = {
            "account_id": self.account.id, "provider": self.account.provider,
            # No page: the phone has nothing to open, only a box to fill.
            "url": None, "url_host": None, "code": None, "needs_code": True,
            "mail": True, "email": self.email, "expires_at": self.expires_at, **extra,
        }
        await self.emit("account.login.prompt", self._mail_prompt)

    async def _mail_waiting(self, error: str | None) -> None:
        await self._mail_emit(mail_error=error)

    async def _mail_code(self, code: str) -> None:
        if self.pty is None or self.done:
            return
        log.info("login account=%s: authorization code from the computer's browser", self.account.id)
        await self._mail_emit(finishing=True)
        await self._type_code(code)

    async def _type_code(self, code: str) -> None:
        if self.method != "token":
            # Enter is a carriage return: a ConPTY never submits on "\n", so on
            # Windows the code sat typed and the sign-in timed out (21 Dec 2026).
            self.pty.write((code.strip() + "\r").encode())
            return
        # `setup-token`'s paste box keeps an Enter that arrives with the code
        # as part of the paste; only one on its own submits it.
        self.pty.write(code.strip().encode())
        await asyncio.sleep(TYPE_ENTER_AFTER_S)
        if self.pty is not None and not self.done:
            self.pty.write(b"\r")

    async def _mail_captcha(self, port: int) -> None:
        """claude.ai put a captcha up in the computer's browser: the phone gets
        it to solve (a push, and a button on the sign-in screen). Once per box;
        a box that is gone and comes back is a new one."""
        if self.captchas is None or self.done:
            return
        if self.captcha_id:
            try:
                if self.captchas.get(self.captcha_id).state == "open":
                    return
            except Exception:
                pass
        # A page that shows a box the desk cannot find is not asked every second.
        if time.time() - self._captcha_tried < 10:
            return
        self._captcha_tried = time.time()
        c = await self.captchas.open(port=port, url_match="claude")
        self.captcha_id = c.id
        log.info("login account=%s: captcha %s handed to the phone", self.account.id, c.id)
        if self._mail_prompt is not None:
            await self.emit("account.login.prompt", {**self._mail_prompt, "captcha_id": c.id})

    async def _mail_give_up(self, reason: str) -> None:
        """The page goes to the phone after all, exactly as before."""
        self.mail = None
        if self.done or not self.url:
            return
        log.info("login account=%s: page handed to the phone (%s)", self.account.id, reason)
        await self.emit("account.login.prompt", {
            "account_id": self.account.id, "provider": self.account.provider,
            "url": self.url, "url_host": self.url_host,
            "code": self.code, "needs_code": self.needs_code,
            "expires_at": self.expires_at,
        })

    async def submit_code(self, code: str) -> None:
        if self.mail is not None and not self.done:
            # the e-mailed code or link, for the browser on this computer
            await self.mail.reply(code)
            return
        # A wrong code ends the CLI's session for good, so obvious rubbish is
        # refused here rather than spent: `true` is the authorize URL's own
        # `code=true` flag, which a client can mistake for the real thing.
        head = code.strip().split("#", 1)[0]
        if len(head) < 10 or head == "true":
            log.warning("refused a code that cannot be an authorization code: %r", head[:20])
            raise Err("bad_code", "that is not the authorization code")
        log.info("code submitted account=%s length=%d has_state=%s",
                 self.account.id, len(code.strip()), "#" in code)
        """Claude asks the user to paste the authorization code."""
        if self.pty is None or self.done:
            raise Err("no_login_session", "no sign-in is in progress")
        if not self.needs_code:
            raise Err("no_code_needed", "this tool does not ask for a code")
        await self._type_code(code)

    # ── finish ─────────────────────────────────────────────────────────────
    async def _finish(self, force: bool = False) -> None:
        if self.done:
            return
        self.done = True
        await self._stop_mail()
        if force:
            await complete_on_cancel(asyncio.to_thread(self._kill))
        if self.method == "token":
            await self._keep_token()
        else:
            await self._keep_signin()
        if not self.ok and not self.error:
            self.error = (self.lines[-1][:200] if self.lines else "")
            if not self.error:
                self.error, self.error_code = "the sign-in did not complete", "login_incomplete"
        if self.ok:
            log.info("login ok account=%s detail=%s", self.account.id, self.account.detail)
        else:
            # Without the CLI's own words a failed sign-in is undiagnosable.
            log.warning("login failed account=%s code=%s error=%s", self.account.id,
                        self.error_code, (self.error or "")[:200])
            for line in self.lines[-12:]:
                log.warning("  cli| %s", line[:200])
        await self.emit("account.login.done", {
            "account_id": self.account.id, "ok": self.ok,
            "detail": self.account.detail,
            "error": None if self.ok else self.error,
            "error_code": None if self.ok else self.error_code,
            # a failed CLI login exits for good; the app must start a fresh session
            "retryable": not self.ok,
        })
        self._close()

    async def _keep_signin(self) -> None:
        """Install what the CLI's browser sign-in wrote, once it proves to be
        the account asked for."""
        # refresh() shells out; keep it off the event loop.
        candidate = self._candidate or replace(self.account, expected_email=None)
        await complete_on_cancel(asyncio.to_thread(refresh, candidate))
        self.ok = candidate.logged_in
        expected = self.email or self.account.expected_email
        # The address is only a pre-fill on the sign-in form. A browser that is
        # already signed in as somebody else is never shown that form: the
        # authorize page honours the session it has and hands back a code for
        # THEM, so a second account silently became a copy of the first. The
        # CLI has just said whose sign-in this is, so it is caught here rather
        # than discovered later in the account list.
        if (self.ok and expected
                and ("@" in candidate.detail or self.account.expected_email)
                and candidate.detail.strip().casefold() != expected.strip().casefold()):
            log.warning("login account mismatch account=%s asked=%s got=%s",
                        self.account.id, expected, candidate.detail)
            self.ok = False
            self._keep_candidate = False
            self.error = f"signed in as {candidate.detail}, not {expected}"
            self.error_code = "wrong_account"
            candidate.expected_email = expected
            candidate.logged_in = False
        elif not self.ok:
            candidate.expected_email = self.account.expected_email
        if self.ok and self._candidate is not None:
            # Keep the new login recoverable if installation is refused or fails.
            self._keep_candidate = True
            try:
                blob = await asyncio.to_thread(export_credentials, candidate)
                await asyncio.to_thread(_write_credentials, candidate, blob)
                marker = Path(candidate.home) / "verified-request.json"
                marker.write_text(json.dumps(await asyncio.to_thread(self._signin_request)))
                if self.install:
                    await complete_on_cancel(self.install(candidate, blob))
                else:
                    await complete_on_cancel(asyncio.to_thread(_install_credentials, self.account, blob))
            except (Err, OSError) as exc:
                self.ok, self.error_code, self.error = False, getattr(exc, "code", "cleanup_failed"), str(exc)
            else:
                self._keep_candidate = False
        if self.ok or self._candidate is None:
            # Legacy callers without a staged home must quarantine a mismatch;
            # staged failures leave the previous live identity untouched.
            for name in ("logged_in", "detail", "plan", "expires_at", "auth_failed_at",
                         "auth_lapsed_at", "expected_email", "api_key", "answered"):
                setattr(self.account, name, getattr(candidate, name))
        if self.ok:
            # A genuine sign-in on this machine can be revoked here again.
            self.account.imported = False
            if self.account.provider == "gemini":
                # Still waiting on Google's verification as the sign-in ends:
                # the account reads as signed out until Google serves it.
                await asyncio.to_thread(set_gemini_verify, self.account, self._verify_link)
                if self._verify_link:
                    await asyncio.to_thread(refresh, self.account)
        await complete_on_cancel(asyncio.to_thread(self._cleanup_candidate))

    async def _keep_token(self) -> None:
        """`claude setup-token` stores nothing itself: the token it printed
        is the sign-in, kept the way a pasted one is, with the year it
        has to run.

        It is printed once. Where it cannot be kept yet (a chat on the account
        is busy) or its check could not be made (no answer in time, no
        connection), it stays in the staged home (`_stage_token`), and the
        next sign-in with the token method for this account tries it again
        instead of asking for another. One the service refused is dropped."""
        self._feed(b"\n")                 # a last line the CLI left unended
        token, self._token = self._token, None
        again = False
        if token:
            ends = self._token_ends or time.time() + TOKEN_LIFE_S
            try:
                account, ok, why = await complete_on_cancel(self.keep_key(token, ends))
            except (Err, OSError) as exc:
                ok, self.error_code, why = False, getattr(exc, "code", "bad_key"), str(exc)
                again = self.error_code == "busy"
            else:
                # Not checked is not refused: it is the sign-in left undone.
                self.error_code = None if ok else "login_incomplete" if ok is None else "bad_key"
                again = ok is None
            self.ok = bool(ok)
            if self.ok:
                self.account = account
            else:
                self.error = (why or "the service did not accept that token").replace(token, "[token]")
            if again:
                again = await complete_on_cancel(asyncio.to_thread(self._stage_token, token, ends))
                log.info("login account=%s: the token is kept for the next try: %s", self.account.id, again)
        self._keep_candidate = again
        await complete_on_cancel(asyncio.to_thread(self._cleanup_candidate))

    def _stage_token(self, token: str, ends: float) -> bool:
        """Keep a printed token in the staged home, readable by this user
        alone, with the request it answers; False where it could not be."""
        if self._candidate is None:
            return False
        home = Path(self._candidate.home)
        try:
            home.mkdir(parents=True, mode=0o700, exist_ok=True)
            path = home / STAGED_TOKEN
            path.unlink(missing_ok=True)
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"token": token, "expires_at": ends}, fh)
            (home / "verified-request.json").write_text(json.dumps(self._signin_request()))
        except (OSError, Err):
            return False
        return True

    def _signin_request(self) -> dict:
        return {"provider": self.account.provider, "method": self.method,
                "email": (self.email or self.account.expected_email or "").casefold(),
                "destination": _signin_identity(self.account)}

    def _cleanup_candidate(self) -> None:
        if self._candidate is not None and not self._keep_candidate:
            forget_credentials(self._candidate)
            if Path(self._candidate.home).exists():
                shutil.rmtree(self._candidate.home)
            self._candidate = None

    def _kill(self) -> None:
        if self.pty is not None:
            self.pty.kill()

    def _close(self) -> None:
        if self.pty is not None:
            self.pty.close()
            self.pty = None

    async def _stop_mail(self) -> None:
        if self.mail is not None:
            m, self.mail = self.mail, None
            await m.stop()
        if self.captcha_id and self.captchas is not None:
            await self.captchas.finish(self.captcha_id, "cancelled")

    async def cancel(self) -> None:
        self.done = True
        await self._stop_mail()
        if self._task:
            self._task.cancel()
        await complete_on_cancel(asyncio.to_thread(self._kill))
        self._close()
        if self._task:
            # The pump may still be waiting for auth status in a worker thread.
            # Do not let a subsequent import/delete race that CLI's writes.
            await asyncio.gather(self._task, return_exceptions=True)
        await complete_on_cancel(asyncio.to_thread(self._cleanup_candidate))


# Everything here is configuration, never credentials: linking it means a second
# subscription sees the same instructions, skills and MCP servers as the first.
SHARED_CLAUDE = ["CLAUDE.md", "settings.json", "skills", "agents", "commands", "plugins"]
SHARED_CODEX = ["config.toml", "AGENTS.md", "prompts", "skills"]
# Nothing: agy's settings in an account are Divan's (`AGY_SETTINGS`), the
# computer's instructions reach a session with its system prompt
# (providers/gemini.py), and its plugins, hooks and MCP servers would bring
# their own past Divan's approvals.
SHARED_GEMINI: list[str] = []


#: Where a printed token waits in the staged home for its next try (`_stage_token`).
STAGED_TOKEN = "setup-token.json"


def _staged_token(home: Path) -> tuple[str, float] | None:
    """The token a token sign-in kept for another try in `home`, and when it
    runs out; None where there is none."""
    try:
        data = json.loads((home / STAGED_TOKEN).read_text(encoding="utf-8"))
        token, ends = data["token"], float(data["expires_at"])
    except (OSError, ValueError, TypeError, KeyError):
        return None
    return (token, ends) if isinstance(token, str) and is_oauth_token(token) and ends > time.time() else None


def _link_shared(provider: str, home: Path) -> None:
    src_root = machine_home(provider)
    names = {"claude": SHARED_CLAUDE, "codex": SHARED_CODEX, "gemini": SHARED_GEMINI}[provider]
    if provider == "gemini":
        home = home / ".gemini"
        home.mkdir(exist_ok=True)
    for name in names:
        src, dst = src_root / name, home / name
        if src.exists() and not dst.exists():
            try:
                dst.symlink_to(src, target_is_directory=src.is_dir())
            except OSError:
                pass
    if provider == "claude":
        # memory is shared per project folder, never projects/ as a whole: the
        # transcripts in there belong to the account that wrote them
        try:
            claude_memory.link_all_known(home)
        except OSError as e:
            log.warning("could not link shared memory into %s: %s", home, e)


def share_memory(home: str | None, cwd: str) -> None:
    """Before a Claude chat starts in cwd: point this account's memory for that
    folder at the one every account shares. The machine's own account (no
    home) already uses the shared place. Never stops a chat from starting."""
    if not home or not cwd:
        return
    if Path(home).resolve() == claude_memory.default_claude_home().resolve():
        return                          # the shared place itself (`machine_home_moved`)
    try:
        claude_memory.link_project(home, cwd, rollback_dir=CONFIG_DIR / "rollback")
    except OSError as e:
        log.warning("could not share memory for %s in %s: %s", cwd, home, e)


def new_account(provider: str, label: str, aid: str | None = None) -> Account:
    """A new account. `aid` is the id it has on the admin's daemon when it is a
    sign-in shared from there (`divan-person account NAME --add`), so taking
    it back finds it; it is a path below, so only that one shape is taken."""
    if provider not in LOGIN_METHODS:
        raise Err("unknown_provider", "unknown tool")
    if aid is not None and not re.fullmatch(rf"{provider}-[0-9a-f]{{6,16}}", aid):
        raise Err("bad_request", "not an account id")
    aid = aid or f"{provider}-{secrets.token_hex(3)}"
    home = (ACCOUNTS_DIR / aid).resolve()          # absolute, no "~": the keychain
    home.mkdir(parents=True, exist_ok=True)        # item name hashes this string
    _link_shared(provider, home)
    acc = Account(id=aid, provider=provider, label=label or provider.capitalize(), home=str(home))
    if provider == "gemini":
        write_gemini_settings(acc)
    return acc


def logout(acc: Account) -> None:
    """Revoke the stored login. On macOS the OAuth token lives in the keychain
    under a per-config-dir name, so deleting the folder alone would orphan it.

    An imported sign-in shares its token with the computer it came from, so it
    is only removed locally — asking the CLI to log out could revoke the token
    for that computer as well.

    A sign-in made with a key is only the key: dropping it is the whole of
    signing out. Asking the CLI as well would sign out whatever login the
    account's folder holds, which for this computer's own account is the
    computer's own login."""
    discard_staged_signins(acc)
    if acc.api_key:
        acc.api_key = acc.key_expires_at = None
        acc.answered = False
        refresh(acc)
        return
    if acc.imported or acc.provider == "gemini":
        # Gemini's CLI has no sign-out command, and revoking its token at
        # Google would sign out every daemon it was shared with as well.
        forget_credentials(acc)
        return
    try:
        cli = tools.find_cli(acc.provider)
        if not cli:
            return
        cmd = [cli, "auth", "logout"] if acc.provider == "claude" else [cli, "logout"]
        subprocess.run(cmd, capture_output=True, text=True, timeout=30, env=acc.env())
    except Exception:
        pass
    acc.logged_in, acc.detail, acc.plan = False, "", ""


def delete_account_dir(acc: Account) -> None:
    """Log out first (frees the keychain item), then remove the folder."""
    if not acc.home:
        raise Err("default_account", "this computer's own account cannot be removed")
    logout(acc)
    shutil.rmtree(acc.home, ignore_errors=True)


# ── moving a sign-in between computers ────────────────────────────────────
#
# A CLI login is an OAuth refresh token in a small JSON blob, and it is not
# tied to the machine that obtained it, so moving that blob signs the CLI in
# elsewhere. This is the way out when the browser round-trip cannot be
# completed from the phone: sign in where a browser is easy, then move it.
#
# It is a MOVE, never a copy. Both CLIs use single-use refresh tokens: the
# first machine to refresh gets a new token and the other one's copy is dead
# ("your refresh token was already used"). So the source is cleared as soon as
# the destination has proved the sign-in works — sharing one login between two
# computers breaks both of them.

KEYCHAIN_SERVICE = "Claude Code-credentials"


def keychain_service(acc: Account) -> str:
    """The keychain item a Claude sign-in lives in: the CLI's own name, and for
    a config folder that is not its usual one, that folder's hash after it."""
    home = acc.home or machine_home_moved("claude")
    if not home:
        return KEYCHAIN_SERVICE
    return KEYCHAIN_SERVICE + "-" + hashlib.sha256(home.encode()).hexdigest()[:8]


_KEYCHAIN_MDAT = re.compile(r'"mdat"<timedate>=\S+\s+"(\d{14})Z')


def _cred_written_at(acc: Account) -> float | None:
    """When this sign-in's stored credentials were last written: the file's
    mtime, or on a Mac, where the claude CLI keeps them in the login keychain
    and writes no file, the keychain item's modification date. None when
    neither can be read."""
    try:
        return _cred_path(acc).stat().st_mtime
    except OSError:
        pass
    if sys.platform != "darwin" or acc.provider != "claude" or acc.api_key:
        return None
    try:
        r = subprocess.run(["security", "find-generic-password", "-s", keychain_service(acc),
                            *keychain_file.args()],
                           capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    m = _KEYCHAIN_MDAT.search(r.stdout or "")
    if r.returncode != 0 or not m:
        return None
    return calendar.timegm(time.strptime(m.group(1), "%Y%m%d%H%M%S"))


def _cred_path(acc: Account) -> Path:
    if acc.provider == "gemini":
        return gemini_dir(acc) / "antigravity-cli" / "antigravity-oauth-token"
    if acc.provider == "claude":
        root = Path(acc.home) if acc.home else machine_home("claude")
        return root / ".credentials.json"
    root = Path(acc.home) if acc.home else machine_home("codex")
    return root / "auth.json"


def _keychain_delete(service: str) -> None:
    if sys.platform != "darwin":
        return
    try:
        result = subprocess.run(["security", "delete-generic-password", "-s", service, *keychain_file.args()],
                                capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError) as exc:
        raise Err("cleanup_failed", "the stored sign-in could not be removed; retry source cleanup") from exc
    # security maps errSecItemNotFound (-25300) to exit status 44. An already
    # absent item is success too, so a lost response can be retried safely.
    if result.returncode not in (0, 44):
        raise Err("cleanup_failed", "the stored sign-in could not be removed; retry source cleanup")


def _keychain_exists(service: str) -> bool:
    """Look up item metadata without unlocking or reading its secret."""
    if sys.platform != "darwin":
        return False
    try:
        result = subprocess.run(["security", "find-generic-password", "-s", service, *keychain_file.args()],
                                capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError) as exc:
        raise Err("cleanup_failed", "the stored sign-in could not be checked; unlock the Keychain and retry") from exc
    if result.returncode not in (0, 44):
        raise Err("cleanup_failed", "the stored sign-in could not be checked; unlock the Keychain and retry")
    return result.returncode == 0


def _signin_identity(acc: Account) -> str:
    """A retry must not resurrect staging from before a later replacement."""
    try:
        blob = export_credentials(acc)
    except Err as exc:
        if exc.code not in ("no_credentials", "bad_credentials"):
            raise
        blob = None
    return hashlib.sha256(json.dumps([acc.api_key, blob], sort_keys=True).encode()).hexdigest()


def discard_staged_signins(acc: Account) -> None:
    for name in (".divan-login", ".divan-import"):
        home = _cred_path(acc).parent / name
        if home.is_dir():
            candidate = replace(acc, home=str(home))
            _cred_path(candidate).unlink(missing_ok=True)
            if acc.provider == "claude":
                _keychain_delete(keychain_service(candidate))
            shutil.rmtree(home)


def forget_credentials(acc: Account) -> Account:
    """Drop the stored sign-in locally without telling the service. Used on the
    computer a sign-in was moved AWAY from: a real logout would revoke the token
    the destination is now using."""
    discard_staged_signins(acc)
    try:
        _cred_path(acc).unlink(missing_ok=True)
    except OSError as exc:
        raise Err("cleanup_failed", "the stored sign-in could not be removed; retry source cleanup") from exc
    if acc.provider == "claude":
        _keychain_delete(keychain_service(acc))
    acc.logged_in, acc.detail, acc.plan = False, "", ""
    return acc


def _keychain_read(service: str = KEYCHAIN_SERVICE) -> str | None:
    if sys.platform != "darwin":
        return None
    try:
        r = subprocess.run(["security", "find-generic-password", "-s", service, "-w", *keychain_file.args()],
                           capture_output=True, text=True, timeout=15)
        return r.stdout.strip() or None
    except Exception:
        return None


def export_credentials(acc: Account) -> dict:
    """The account's stored sign-in, as JSON. Raises if there is nothing to copy."""
    raws = []
    p = _cred_path(acc)
    if p.exists():
        try:
            raws.append(p.read_text(encoding="utf-8"))
        except OSError:
            pass
    if acc.provider == "claude":
        kept = _keychain_read(keychain_service(acc))
        if kept:
            raws.append(kept)
    if not raws:
        raise Err("no_credentials", "this account has no sign-in stored on this computer")
    candidates = []
    for raw in raws:
        try:
            blob = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(blob, dict) and blob:
            candidates.append(blob)
    if not candidates:
        raise Err("bad_credentials", "the stored sign-in could not be read")
    # Like usage._token, prefer the renewed OAuth record when both stores
    # exist. A custom Claude home can use the keychain too.
    def expiry(blob):
        try:
            return float((blob.get("claudeAiOauth") or {}).get("expiresAt") or 0)
        except (ValueError, TypeError, AttributeError):
            return 0
    blob = max(candidates, key=expiry)
    blob.pop("mcpOAuth", None)          # per-server MCP tokens are not part of a login
    return blob


def _transfer_path(acc: Account) -> Path:
    return CONFIG_DIR / "signin-transfers" / (hashlib.sha256(acc.id.encode()).hexdigest() + ".json")


def _transfer_state(acc: Account) -> dict:
    try:
        state = json.loads(_transfer_path(acc).read_text())
    except FileNotFoundError:
        return {}
    except (ValueError, UnicodeError):
        # Unreadable proof is no authority to remove a login. A deliberate new
        # sign-in must still work; its next export replaces the damaged journal.
        return {}
    if not isinstance(state, dict) or any(
            not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{64}", key)
            or not isinstance(receipt, dict)
            or receipt.get("status") not in ("pending", "cleaning", "done", "superseded")
            or (receipt["status"] in ("pending", "cleaning") and not isinstance(receipt.get("snapshot"), dict))
            for key, receipt in state.items()):
        return {}
    return state


def _save_transfer_state(acc: Account, state: dict) -> None:
    path = _transfer_path(acc)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(state, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
        if sys.platform != "win32":
            directory = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    finally:
        Path(name).unlink(missing_ok=True)


def invalidate_transfers(acc: Account) -> None:
    """A new login attempt is a new generation even if it restores identical bytes.

    Called under the server's account lock, before any credential writer starts.
    Completed receipts survive so a lost ACK never acts on a later sign-in.
    """
    state = _transfer_state(acc)
    changed = False
    for receipt in state.values():
        if receipt["status"] in ("pending", "cleaning"):
            receipt.clear()
            receipt["status"] = "superseded"
            changed = True
    if changed:
        _save_transfer_state(acc, state)


def _transfer_snapshot(acc: Account) -> dict:
    """Read both real stores; inability to read one is never evidence of absence.

    File identity detects even an identical rewrite. Keychain reads include the
    native modification metadata. Any refresh is conservatively a replacement.
    No credential or digest is returned to the phone.
    """
    path = _cred_path(acc)
    try:
        with path.open("rb") as f:
            raw = f.read()
            stat = os.fstat(f.fileno())
        file = [hashlib.sha256(raw).hexdigest(), stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns]
    except FileNotFoundError:
        file = None
    keychain = None
    if acc.provider == "claude" and sys.platform == "darwin":
        command = ["security", "find-generic-password", "-s", keychain_service(acc)]
        metadata = subprocess.run([*command, *keychain_file.args()], capture_output=True, text=True, timeout=15)
        if metadata.returncode == 0:
            secret = subprocess.run([*command, "-w", *keychain_file.args()], capture_output=True, text=True,
                                    timeout=15)
            if secret.returncode != 0 or not secret.stdout.strip():
                raise Err("cleanup_failed", "Unlock the Keychain and retry source cleanup.")
            keychain = hashlib.sha256((metadata.stdout + secret.stdout).encode()).hexdigest()
        elif metadata.returncode != 44:
            raise Err("cleanup_failed", "Unlock the Keychain and retry source cleanup.")
    return {"scope": [acc.provider, str(path.absolute()), keychain_service(acc) if acc.provider == "claude" else None],
            "key": hashlib.sha256(acc.api_key.encode()).hexdigest() if acc.api_key else None,
            "file": file, "keychain": keychain}


def export_transfer(acc: Account) -> tuple[dict, str]:
    before = _transfer_snapshot(acc)
    blob = export_credentials(acc)
    if before != _transfer_snapshot(acc):
        raise Err("cleanup_failed", "The source sign-in changed during export; retry the move.")
    token = secrets.token_hex(32)
    state = _transfer_state(acc)
    state[hashlib.sha256(token.encode()).hexdigest()] = {"status": "pending", "snapshot": before}
    # Old/evicted proof fails closed. Never accumulate an unbounded credential
    # history; recent completed receipts still acknowledge lost-ACK retries.
    while len(state) > 64:
        del state[next(iter(state))]
    _save_transfer_state(acc, state)
    return blob, token


def check_transfer(acc: Account, token: Any, *, start: bool = False) -> bool:
    """Validate before touching chats/login sessions; True means already completed.

    After a crash or partial deletion only absent stores may differ, and only
    for a receipt durably marked cleaning before the first deletion.
    """
    if not isinstance(token, str) or not re.fullmatch(r"[0-9a-f]{64}", token):
        raise Err("cleanup_failed", "Missing transfer proof. Update the app and daemon; review the source sign-in manually.")
    state = _transfer_state(acc)
    receipt = state.get(hashlib.sha256(token.encode()).hexdigest())
    if receipt and receipt["status"] == "done":
        return True
    if not receipt or receipt["status"] == "superseded":
        raise Err("cleanup_failed", "The source sign-in changed. Keep its current login and review the old transfer manually.")
    current, expected = _transfer_snapshot(acc), receipt["snapshot"]
    for key, value in current.items():
        if value != expected.get(key) and not (receipt["status"] == "cleaning" and key in ("file", "keychain") and value is None):
            raise Err("cleanup_failed", "The source sign-in changed. Keep its current login and review the old transfer manually.")
    if start and receipt["status"] != "cleaning":
        receipt["status"] = "cleaning"
        _save_transfer_state(acc, state)
    return False


def finish_transfer(acc: Account, token: str) -> None:
    # Recheck after draining chats: a CLI may have renewed its token meanwhile.
    if check_transfer(acc, token):
        return
    forget_credentials(acc)
    state = _transfer_state(acc)
    receipt = state[hashlib.sha256(token.encode()).hexdigest()]
    receipt.clear()
    receipt["status"] = "done"
    _save_transfer_state(acc, state)


def import_credentials(acc: Account, blob: dict) -> Account:
    """Write a sign-in copied from another computer into this account."""
    if not acc.home:
        # The built-in account is the computer's own login. On macOS the CLI
        # reads it from the keychain, so a file written here would be ignored,
        # and `imported` is not persisted for it — a later sign-out would then
        # revoke the token for the computer it was copied from.
        raise Err("default_account", "copy the sign-in into an account you added, not this computer's own")
    if not isinstance(blob, dict) or not blob:
        raise Err("bad_credentials", "the copied sign-in is empty")
    if acc.provider == "claude" and "claudeAiOauth" not in blob:
        raise Err("wrong_provider", "that sign-in is not a Claude sign-in")
    if acc.provider == "codex" and "tokens" not in blob and "OPENAI_API_KEY" not in blob:
        raise Err("wrong_provider", "that sign-in is not a Codex sign-in")
    if acc.provider == "gemini":
        blob = agy_token(blob)
        if blob is None:
            raise Err("wrong_provider", "that sign-in is not a Gemini sign-in")
    _install_credentials(acc, blob)
    acc.api_key = None
    acc.expected_email = None
    acc.auth_failed_at = acc.auth_lapsed_at = None
    acc.imported = True
    acc.answered = False
    return refresh(acc)


def _write_credentials(acc: Account, blob: dict) -> None:
    p = _cred_path(acc)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.unlink(missing_ok=True)
    # 0600 from creation: a crash must never leave a world-readable token behind
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(blob))
            fh.flush()
            os.fsync(fh.fileno())
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    try:
        os.replace(tmp, p)
    except PermissionError:
        # Windows refuses the swap while the CLI holds the file open
        tmp.unlink(missing_ok=True)
        raise Err("credentials_locked", "the tool is using that file — close it and try again")


def _mcp_signins(acc: Account) -> dict:
    """The sign-ins of MCP servers that a Claude account's credential store
    keeps beside its own login (`mcpOAuth`), from the file and the keychain
    item both; the keychain's where they name the same server, as the CLI
    reads that one first."""
    raws = []
    try:
        raws.append(_cred_path(acc).read_text(encoding="utf-8"))
    except OSError:
        pass
    raws.append(_keychain_read(keychain_service(acc)) or "")
    found: dict = {}
    for raw in raws:
        try:
            kept = json.loads(raw).get("mcpOAuth")
        except (ValueError, AttributeError):
            continue
        if isinstance(kept, dict):
            found.update(kept)
    return found


def _install_credentials(acc: Account, blob: dict) -> None:
    # The CLI prefers Keychain to the file, even when it names another login.
    # Install the file before removing that item; a failed write must leave
    # the active login alone. If removal fails, restore the previous file too.
    if acc.provider == "gemini":
        write_gemini_settings(acc)
    if acc.provider == "claude":
        # The store holds the account's MCP servers' sign-ins too, and a login
        # does not carry them (`export_credentials`): the new login goes in
        # beside them rather than over them.
        servers = _mcp_signins(acc)
        if servers:
            blob = {**blob, "mcpOAuth": {**servers, **(blob.get("mcpOAuth") or {})}}
    service = keychain_service(acc)
    if acc.provider != "claude" or not _keychain_exists(service):
        _write_credentials(acc, blob)
        return
    path = _cred_path(acc)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".divan-signin-", dir=path.parent) as backup_home:
        backup = Path(backup_home) / path.name
        if path.exists():
            shutil.copy2(path, backup)
        _write_credentials(acc, blob)
        try:
            _keychain_delete(service)
        except BaseException:
            if backup.exists():
                os.replace(backup, path)
            else:
                path.unlink(missing_ok=True)
            raise


@contextmanager
def _signin_home(acc: Account):
    with tempfile.TemporaryDirectory(prefix="divan-signin-") as home:
        # Capture the disposable home's name before a successful candidate is
        # rebound to its active home. Removing the directory does not remove
        # the OAuth item a Claude validation/refresh wrote into Keychain.
        service = keychain_service(replace(acc, home=home))
        try:
            yield home
        finally:
            if acc.provider == "claude" and _keychain_exists(service):
                _keychain_delete(service)


def verified_import(acc: Account, blob: dict) -> tuple[Account, bool, str]:
    """Validate in a recoverable home before replacing the account's sign-in."""
    if not acc.home:
        raise Err("default_account", "copy the sign-in into an account you added, not this computer's own")
    # Keep the latest token in an account-local recovery home until installation
    # succeeds. Verification can consume a single-use refresh token even when
    # the subsequent file swap or Keychain operation fails.
    home = Path(acc.home) / ".divan-import"
    source = {"source": hashlib.sha256(json.dumps(blob, sort_keys=True).encode()).hexdigest(),
              "destination": _signin_identity(acc)}
    marker = home / "source"
    candidate = replace(acc, home=str(home), api_key=None, auth_failed_at=None, auth_lapsed_at=None,
                        expected_email=None, imported=True)
    if home.exists():
        try:
            previous = json.loads(marker.read_text())
        except (OSError, ValueError):
            previous = None
        if previous != source:
            raise Err("busy", "A previous sign-in import needs recovery; retry that transfer first.")
        refresh(candidate)
    else:
        home.mkdir(parents=True, mode=0o700)
        try:
            import_credentials(candidate, blob)
            marker.write_text(json.dumps(source))
        except BaseException:
            shutil.rmtree(home)
            raise
    ok, why = verify_signed_in(candidate)
    if not ok:
        # An unchanged rejected copy has no recovery value. A rotated copy
        # stays available for the same request to retry, including Keychain.
        if export_credentials(candidate) == blob:
            forget_credentials(candidate)
            shutil.rmtree(home)
        return acc, False, why
    verified = export_credentials(candidate)
    _write_credentials(candidate, verified)
    if candidate.provider == "claude" and _keychain_exists(keychain_service(candidate)):
        _keychain_delete(keychain_service(candidate))
    _install_credentials(acc, verified)
    candidate.home = acc.home
    shutil.rmtree(home)
    return candidate, True, ""


def is_metered(account: Account) -> bool:
    return account.plan == "api" or bool(account.api_key and not is_oauth_token(account.api_key))


def is_oauth_token(key: str | None) -> bool:
    """A `claude setup-token` token: a year-long sign-in on the subscription,
    where an ordinary one ends after 30 days (bedriyan's did, 25 Nov 2026). The
    CLI wants it in CLAUDE_CODE_OAUTH_TOKEN; as an API key it is refused."""
    return bool(key) and key.strip().startswith("sk-ant-oat")


def check_api_key(key: str, provider: str = "claude") -> tuple[bool, str]:
    """Ask the service whether the key is real. Listing models costs nothing and
    answers in a second, where running the CLI takes a minute to time out — and
    the Codex CLI stores a key without checking it at all, so a wrong one would
    look signed in until the first message failed."""
    import urllib.error
    import urllib.request
    if provider == "claude":
        req = urllib.request.Request(
            "https://api.anthropic.com/v1/models?limit=1",
            headers={"x-api-key": key, "anthropic-version": "2023-06-01"})
    else:
        req = urllib.request.Request(
            "https://api.openai.com/v1/models",
            headers={"Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return (200 <= r.status < 300), ""
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            return False, "the service did not accept that key"
        return False, f"the service answered {e.code}"
    except Exception as exc:
        return False, str(exc)[:120]


def login_with_key(acc: Account, key: str, expires_at: float | None = None) -> tuple[Account, bool | None, str]:
    """Sign in with a key. Claude reads it from the environment, so it is kept
    with the account; Codex has a command that stores it itself — and that
    command wants the key piped in, not typed at a terminal. `expires_at` is
    when a token made here stops working; a pasted one has none.

    The middle of the answer is None, not False, where a `setup-token` token
    could not be checked at all (`verify_signed_in`): it may well work."""
    key = clean_key(key)
    if not key:
        raise Err("key_required", "paste the key for that sign-in method")
    if acc.provider == "claude" and is_oauth_token(key):
        # The models list takes keys, not this token; a real round-trip through
        # the CLI is the check that means something.
        # This token is supplied through CLAUDE_CODE_OAUTH_TOKEN, not saved
        # as a native OAuth login. No Keychain item belongs to this attempt.
        with tempfile.TemporaryDirectory(prefix="divan-signin-") as home:
            candidate = replace(acc, home=home, api_key=key, key_expires_at=expires_at,
                                auth_failed_at=None, auth_lapsed_at=None, expected_email=None)
            ok, why = verify_signed_in(candidate)
            if not ok:
                return acc, ok, why or "the service did not accept that token"
            refresh(candidate)
        candidate.home = acc.home
        return candidate, True, ""
    ok, why = check_api_key(key, acc.provider)
    if not ok:
        return acc, False, why
    if acc.provider == "claude":
        return set_api_key(replace(acc, key_expires_at=None, auth_failed_at=None, auth_lapsed_at=None, expected_email=None), key), True, ""
    cli = tools.find_cli("codex")
    if not cli:
        return acc, False, "the codex CLI is not installed"
    with tempfile.TemporaryDirectory(prefix="divan-signin-") as home:
        candidate = replace(acc, home=home, api_key=None, auth_failed_at=None, auth_lapsed_at=None)
        try:
            r = subprocess.run([cli, "login", "--with-api-key"], input=key + "\n",
                               capture_output=True, text=True, timeout=60, env=candidate.env())
            refresh(candidate)
            if r.returncode == 0 and candidate.logged_in:
                _write_credentials(acc, export_credentials(candidate))
                candidate.home = acc.home
                candidate.plan = "api"
                return candidate, True, ""
        except Exception as exc:
            return acc, False, str(exc)[:160]
        out = ((r.stderr or "") + (r.stdout or "")).strip()
        return acc, False, (out.splitlines()[-1][:160] if out else "the tool did not accept that key")


def set_api_key(acc: Account, key: str) -> Account:
    """Sign an account in with a key. The Claude CLI has no command for this —
    it reads the key from the environment — so it is kept with the account."""
    key = clean_key(key)
    if not key:
        raise Err("key_required", "paste the key for that sign-in method")
    if acc.provider != "claude":
        raise Err("unknown_method", "that sign-in method is not available")
    acc.api_key = key
    acc.answered = False
    return refresh(acc)


#: What the CLI says when the account is signed in but out of usage: "You've
#: hit your 5-hour limit · resets 2:10am", "… monthly spend limit …".
USAGE_LIMIT_RE = re.compile(r"hit your [\w -]*limit|usage limit|spend limit", re.I)
#: What a CLI says when it could not reach its service at all: "API Error:
#: Can't reach the API server (ENOTFOUND)". It says nothing about a sign-in.
NET_LOST_RE = re.compile(
    r"ENOTFOUND|EAI_AGAIN|ENETUNREACH|EHOSTUNREACH|ECONNRESET|ECONNREFUSED|ETIMEDOUT"
    r"|can't reach the API server|connection error|network issue|error sending request"
    r"|stream disconnected|getaddrinfo|could not resolve host|fetch failed", re.I)


def verify_signed_in(acc: Account, timeout: int = 90) -> tuple[bool | None, str]:
    """Ask the CLI to actually talk to the service. `auth status` only reads a
    local file, so it reports a revoked or rotated token as a healthy login;
    only a real round-trip proves a copied sign-in works.

    (True, "") where the service took the sign-in, (False, why) where it
    refused it, and (None, why) where it could not be asked: the CLI did not
    answer in time, could not be run, or could not reach the service. That
    last says nothing about the sign-in either way."""
    if acc.provider == "gemini":
        # Nothing short of a model turn tells a revoked Google token from a
        # good one, and that spends the plan; the first turn is the check.
        return (True, "") if refresh(acc).logged_in else (False, "no Google sign-in was found")
    try:
        cli = tools.find_cli(acc.provider)
        if not cli:
            return False, f"the {acc.provider} CLI is not installed"
        cmd = ([cli, "-p", "Reply with the word ok.", "--output-format", "text"]
               if acc.provider == "claude" else [cli, "exec", "--skip-git-repo-check", "Reply with the word ok."])
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=acc.env())
        if r.returncode == 0:
            return True, ""
        out = ((r.stderr or "") + (r.stdout or "")).strip()
        # A usage limit is the service answering a signed-in account: refusing
        # it would throw away a token `setup-token` printed once.
        if USAGE_LIMIT_RE.search(out):
            return True, ""
        if NET_LOST_RE.search(out):
            return None, out.splitlines()[-1][:160]
        return False, out.splitlines()[-1][:160] if out else "the tool refused the sign-in"
    except subprocess.TimeoutExpired:
        return None, "the tool did not answer in time"
    except Exception as exc:
        return None, str(exc)[:160]


# ── a token for the people of a shared Mac ────────────────────────────────
#
# On a Mac where everybody has a daemon of their own (ops/people), the admin's
# daemon hands a token sign-in to theirs through the root helper the admin may
# run without a password. Only a token or key Divan keeps can go: a browser
# sign-in's refresh token is single-use, and two daemons holding copies of one
# sign each other out (see "moving a sign-in" above). Gemini's Google sign-in
# is the exception: Google's refresh token stays valid across renewals, so its
# copies work side by side (`google_refresh_token`).

#: The helper, through a sudo that may not ask for a password: a person's
#: daemon has no such rule, so there it fails, and that is the whole test of
#: being the admin's daemon. A tuple, so a test can put a stand-in in its place.
PERSON_TOOL: tuple[str, ...] = ("/usr/bin/sudo", "-n", "/usr/local/sbin/divan-person")
PERSON_NAME_RE = re.compile(r"[a-z][a-z0-9]{1,14}")     # divan-person's valid_name


async def person_tool(*args: str, stdin: str | None = None,
                      timeout: float = 180) -> tuple[int, str, str]:
    """Run the helper without holding up the loop: (status, stdout, stderr).
    A secret goes on stdin, never on its command line, which every user of
    the Mac can read."""
    proc = await asyncio.create_subprocess_exec(
        *PERSON_TOOL, *args,
        stdin=asyncio.subprocess.DEVNULL if stdin is None else asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(
            proc.communicate(None if stdin is None else stdin.encode()), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return 124, "", "divan-person did not answer in time"
    return proc.returncode, out.decode(errors="replace"), err.decode(errors="replace")


async def mac_people() -> list[str] | None:
    """Everyone with a daemon of their own on this Mac, by `divan-person
    list`; None where this daemon may not run it — a person's, or a Mac that
    is not shared at all, where nothing is run. A person whose user may sudo
    without a password can run it too, so a daemon whose user is on the list
    is a person's all the same."""
    if not Path(PERSON_TOOL[-1]).exists():
        return None
    try:
        status, out, _ = await person_tool("list", timeout=30)
    except OSError:
        return None
    if status != 0:
        return None
    names = [line.split()[0] for line in out.splitlines() if line.split()]
    names = [n for n in names if PERSON_NAME_RE.fullmatch(n)]
    return None if getpass.getuser() in names else names


def person_label(label: str, fallback: str) -> str:
    """An account's name as divan-person takes it (a letter or digit, then
    letters, digits, space, `.`, `_` and `-`): a letter loses its accent,
    anything else is a space."""
    folded = unicodedata.normalize("NFKD", label.translate({0x131: "i"}))
    folded = folded.encode("ascii", "ignore").decode()
    words = " ".join(re.sub(r"[^A-Za-z0-9 ._-]", " ", folded).split())
    return re.sub(r"^[^A-Za-z0-9]+", "", words)[:40].strip() or fallback
