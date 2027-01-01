"""Finding and installing the `claude`, `codex` and `agy` (Gemini) CLIs.

Two problems this solves on a fresh machine (Windows especially):

* the daemon is started by a service manager with a minimal PATH, so a CLI
  installed by npm into %APPDATA%\\npm or ~/.npm-global is invisible to it;
* the user wants to install a missing CLI from the phone.

Installs go through npm, or for Gemini through Homebrew's cask of Google's own
binary, with a fixed package name. Nothing here ever downloads a script and
pipes it into a shell.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Awaitable, Callable

from .errors import Err
from .processes import owned

PACKAGES = {"claude": "@anthropic-ai/claude-code", "codex": "@openai/codex"}
# Gemini is Google's Antigravity CLI (`agy`): a signed binary, not an npm
# package. Homebrew's cask puts it where every person's daemon on a shared Mac
# finds it (/opt/homebrew/bin) and turns its self-update off; `brew upgrade`
# updates it.
CASKS = {"gemini": "antigravity-cli"}
BIN_NAMES = {"claude": "claude", "codex": "codex", "gemini": "agy"}
INSTALL_TIMEOUT = 15 * 60
PROBE_TIMEOUT = 5

_cache: dict[str, str] = {}
_bad: set[tuple[str, int, int]] = set()
_npm_prefix: tuple[str | None] | None = None


def _candidate_dirs() -> list[Path]:
    """Where a globally installed CLI can land, beyond PATH."""
    home = Path.home()
    dirs = [home / ".local" / "bin", home / "bin", home / ".npm-global" / "bin"]
    if sys.platform == "win32":
        dirs += [Path(os.environ.get("APPDATA", home)) / "npm",
                 home / "AppData" / "Roaming" / "npm"]
    else:
        dirs += [Path("/opt/homebrew/bin"), Path("/usr/local/bin")]
    prefix = npm_prefix()
    if prefix:
        dirs.append(Path(prefix) / ("" if sys.platform == "win32" else "bin"))
    return dirs


def npm_prefix() -> str | None:
    global _npm_prefix
    if _npm_prefix is not None:
        return _npm_prefix[0]
    npm = shutil.which("npm")
    if not npm:
        _npm_prefix = (None,)
        return None
    try:
        r = subprocess.run([npm, "prefix", "-g"], capture_output=True, text=True, timeout=10)
        out = (r.stdout or "").strip() or None
        _npm_prefix = (out,)
        return out
    except Exception:
        _npm_prefix = (None,)
        return None


def _candidates(provider: str) -> list[str]:
    """Every place the CLI might be, most specific first; duplicates removed."""
    name = BIN_NAMES[provider]
    out: list[str] = []
    w = shutil.which(name)
    if w:
        out.append(w)
    exts = [".cmd", ".exe", ""] if sys.platform == "win32" else [""]
    for d in _candidate_dirs():
        for ext in exts:
            p = d / (name + ext)
            if p.exists():
                out.append(str(p))
    if provider == "claude":
        b = _bundled_claude()
        if b:
            out.append(b)
    seen: set[str] = set()
    return [c for c in out if not (c.lower() in seen or seen.add(c.lower()))]


def _file_stamp(path: str) -> tuple[str, int, int] | None:
    try:
        rp = str(Path(path).resolve())
        st = os.stat(rp)
        return (rp, st.st_mtime_ns, st.st_ctime_ns)
    except OSError:
        return None


def _probe(path: str) -> str | None:
    """`<cli> --version` → first output line, or None if it does not actually run.
    On managed Windows PCs AppLocker lets an npm `claude.cmd` exist on PATH but
    refuses to execute it ("blocked by group policy"), and on macOS a quarantined
    cask binary waits on a screen prompt, so existence is not enough. A path that
    fails is remembered until its file or attributes change on disk."""
    stamp = _file_stamp(path)
    if stamp is not None and stamp in _bad:
        return None
    try:
        r = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=PROBE_TIMEOUT)
    except Exception:
        if stamp is not None:
            _bad.add(stamp)
        return None
    line = ((r.stdout or "") + (r.stderr or "")).strip().splitlines()
    first = line[0][:60] if line else ""
    if r.returncode != 0 or not any(ch.isdigit() for ch in first):
        if stamp is not None:
            _bad.add(stamp)
        return None
    return first


_versions: dict[str, str] = {}


def find_cli(provider: str) -> str | None:
    """Absolute path to a CLI that runs, or None. Cached; call forget() after installing."""
    if provider in _cache and Path(_cache[provider]).exists():
        return _cache[provider]
    for cand in _candidates(provider):
        ver = _probe(cand)
        if ver:
            _cache[provider] = cand
            _versions[provider] = ver
            return cand
    return None


async def find_cli_async(provider: str) -> str | None:
    """`find_cli` for async code. A miss runs `<cli> --version` for every
    candidate (and `npm prefix -g`), seconds on a busy machine, so it runs in a
    thread: the event loop answers the phone's pings meanwhile."""
    return await asyncio.to_thread(find_cli, provider)


def _bundled_claude() -> str | None:
    """The Claude Code CLI shipped inside claude_agent_sdk. ClaudeProvider runs
    exactly this binary, so login state and version reported here match what
    chats use even when no `claude` was installed with npm."""
    try:
        import claude_agent_sdk
        p = Path(claude_agent_sdk.__file__).parent / "_bundled" / ("claude.exe" if sys.platform == "win32" else "claude")
        return str(p) if p.is_file() else None
    except Exception:
        return None


def forget(provider: str | None = None) -> None:
    global _npm_prefix
    _bad.clear()
    _npm_prefix = None
    if provider:
        _cache.pop(provider, None)
        _versions.pop(provider, None)
    else:
        _cache.clear()
        _versions.clear()


def version(provider: str) -> str | None:
    if not find_cli(provider):
        return None
    return _versions.get(provider)


async def version_async(provider: str) -> str | None:
    """`version` for async code, off the event loop like `find_cli_async`."""
    return await asyncio.to_thread(version, provider)


async def _unquarantine(brew: str, cask: str) -> None:
    """A cask's binary arrives marked as downloaded from the internet, and its
    first run waits on the computer's screen for somebody to say it may open;
    every chat waits behind it. Homebrew has no switch against that any more,
    so the mark is taken off its folder."""
    if sys.platform != "darwin":
        return
    # brew is <prefix>/bin/brew (a link, so not resolved): /opt/homebrew, or /usr/local
    folder = Path(brew).parent.parent / "Caskroom" / cask
    if folder.is_dir():
        proc = await asyncio.create_subprocess_exec("/usr/bin/xattr", "-dr", "com.apple.quarantine", str(folder),
                                                    stdout=asyncio.subprocess.DEVNULL,
                                                    stderr=asyncio.subprocess.DEVNULL)
        await proc.wait()


def npm_available() -> bool:
    return shutil.which("npm") is not None


def brew_available() -> bool:
    return _brew() is not None


def _brew() -> str | None:
    return shutil.which("brew") or next(
        (p for p in ("/opt/homebrew/bin/brew", "/usr/local/bin/brew") if Path(p).exists()), None)


async def install(provider: str, on_output: Callable[[str], Awaitable[None]]) -> dict:
    """`npm install -g <package>`, or `brew install --cask <cask>`, streaming
    its output. Returns the new version."""
    if provider in CASKS:
        brew = _brew()
        if not brew:
            raise Err("brew_missing", "Homebrew was not found — install it on the computer first (brew.sh)")
        argv = [brew, "install", "--cask", CASKS[provider]]
    elif provider in PACKAGES:
        npm = shutil.which("npm")
        if not npm:
            raise Err("npm_missing", "npm was not found — install Node.js on the computer first (nodejs.org)")
        argv = [npm, "install", "-g", PACKAGES[provider]]
    else:
        raise Err("unknown_tool", "unknown tool")
    await on_output(f"$ {Path(argv[0]).name} {' '.join(argv[1:])}\n")
    async with owned(
        *argv,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
    ) as proc:
        assert proc.stdout is not None
        try:
            async def pump() -> None:
                while True:
                    line = await proc.stdout.readline()
                    if not line:
                        break
                    await on_output(line.decode(errors="replace"))
            await asyncio.wait_for(asyncio.gather(pump(), proc.wait()), INSTALL_TIMEOUT)
        except asyncio.TimeoutError:
            raise Err("install_timeout", "the installation timed out")
        if proc.returncode != 0:
            raise Err("install_failed", f"{Path(argv[0]).name} exited with code {proc.returncode}")
    if provider in CASKS:
        await _unquarantine(argv[0], CASKS[provider])
    forget(provider)
    ver = await version_async(provider)
    if not ver:
        raise Err("install_no_cli", "the installation finished but the command was not found — check PATH")
    await on_output(f"\n{provider} {ver}\n")
    return {"provider": provider, "version": ver, "path": await find_cli_async(provider)}
