"""Cleanup inside the chat's folder from Git Bash on Windows does not ask.

Claude Code's Bash tool is Git Bash on Windows, where `/c/Users/y/chat` is
`C:/Users/y/chat`. Read the native way it is `\\c\\Users\\y\\chat` on the
current drive, outside the chat's folder, so `rm -rf /c/Users/y/chat/build`
went to the phone. Only a shell known to be Git Bash reads the drive prefix;
PowerShell, cmd, an unknown shell and an explicit `bash -c` keep the native
reading, which asks.

The classifier runs here with Windows path rules (ntpath and PureWindowsPath)
in place of the host's, so the test means the same on macOS and Linux.
"""
from __future__ import annotations

import asyncio
import ntpath
import os
from pathlib import PureWindowsPath

import pytest

from divan import security
from divan.providers.base import ProviderConfig
from divan.providers.claude import ClaudeProvider
from divan.providers.codex import CodexProvider
from divan.security import destructive_reason

CHAT = r"C:\Users\y\chat"


class _WindowsOs:
    """`os` as the classifier sees it on Windows."""
    name = "nt"
    path = ntpath
    sep = "\\"

    def __getattr__(self, attr):
        return getattr(os, attr)


@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setattr(security, "os", _WindowsOs())
    monkeypatch.setattr(security, "Path", PureWindowsPath)
    monkeypatch.setenv("USERPROFILE", r"C:\Users\y")


IN_FOLDER = [
    "rm -rf /c/Users/y/chat/build",
    "rm -rf /C/Users/y/chat/node_modules /c/Users/y/chat/dist",
    "rm -rf /c/Users/y/chat/build/*",
    "cd /c/Users/y/chat && rm -rf build",
    "find /c/Users/y/chat/build -delete",
    "rm -rf C:/Users/y/chat/build",
    "rm -rf build",
]

OUTSIDE = [
    "rm -rf /c/Users/y/chat",        # the chat's root
    "rm -rf /c/Users/y/chat/*",      # emptying it
    "rm -rf /c",                     # a drive root
    "rm -rf /c/",
    "rm -rf /d/*",
    "rm -rf /c/Users/y/other-project",
    "rm -rf /c/Users/y/chat/../other-project",
    "cd /c/Users/y && rm -rf other-project",
    "find /c/Users/y -delete",
    "rm -rf //host/share/chat/build",
]


@pytest.mark.parametrize("cmd", IN_FOLDER)
def test_git_bash_cleans_inside_the_chat(windows, cmd):
    assert destructive_reason(cmd, CHAT, shell="bash") is None


@pytest.mark.parametrize("cmd", OUTSIDE)
def test_git_bash_still_asks_outside(windows, cmd):
    reason = destructive_reason(cmd, CHAT, shell="bash")
    assert reason and reason.startswith(security.DESTRUCTION), (cmd, reason)


def test_git_bash_reads_where_the_shell_stands(windows):
    # The hook's cwd may come in Git Bash spelling as well.
    assert destructive_reason("rm -rf build", CHAT, "/c/Users/y/chat/app", shell="bash") is None
    assert destructive_reason("rm -rf build", CHAT, "/c/Users/y/other", shell="bash")


@pytest.mark.parametrize("shell", [None, "powershell", "cmd"])
@pytest.mark.parametrize("cmd", ["rm -rf /c/Users/y/chat/build", "find /c/Users/y/chat/build -delete",
                                 "cd /c/Users/y/chat && rm -rf build"])
def test_native_and_unknown_shells_still_ask(windows, shell, cmd):
    # Natively /c/Users/y/chat is \c\Users\y\chat on the current drive: not the chat's folder.
    assert destructive_reason(cmd, CHAT, shell=shell)


def test_native_windows_paths_unchanged(windows):
    # Quoted: the classifier splits words the POSIX way, where a bare backslash escapes.
    for shell in (None, "bash"):
        assert destructive_reason(r"rm -rf 'C:\Users\y\chat\build'", CHAT, shell=shell) is None
        assert destructive_reason(r"rm -rf 'C:\Users\y\other'", CHAT, shell=shell)
        assert destructive_reason(r"rm -rf 'C:\Users\y\chat'", CHAT, shell=shell)


@pytest.mark.parametrize("wrapper", ["bash -c", "bash -lc", "sh -c", "/usr/bin/bash -c", "eval"])
def test_explicit_shell_wrapper_reads_natively(windows, wrapper):
    # Which bash a wrapper starts is not known (WSL's has no /c drive), so even
    # inside a Git Bash session its paths are read the native way, and ask.
    cmd = f"{wrapper} 'rm -rf /c/Users/y/chat/build'"
    assert destructive_reason(cmd, CHAT, shell="bash")
    assert destructive_reason(f"{wrapper} 'rm -rf build'", CHAT, shell="bash") is None


def test_bash_on_a_posix_host_keeps_slash_c_literal():
    # Off Windows a /c folder is just a folder.
    assert destructive_reason("rm -rf /c/project/build", "/c/project", shell="bash") is None
    assert destructive_reason("rm -rf /c/other", "/tmp/project", shell="bash")


# The provider entry points: Claude's Bash hook is Git Bash on Windows, Codex
# names no shell and keeps the native reading.

def _provider(cls, asked):
    async def approval(tool, tool_input, reason):
        asked.append(reason)
        return "deny"

    async def emit(*_):
        pass

    cfg = ProviderConfig(model="m", effort=None, perm_mode="bypass", cwd=CHAT,
                         session_id=None, chat_id=None)
    return cls(cfg, emit, approval)


def _claude(cmd):
    asked: list = []
    p = _provider(ClaudeProvider, asked)
    hook = {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": CHAT}
    out = asyncio.run(p._pre_tool_hook(hook, "t1", None))
    return asked, out


@pytest.mark.parametrize("cmd", ["rm -rf /c/Users/y/chat/build", "cd /c/Users/y/chat && rm -rf build"])
def test_claude_hook_allows_git_bash_cleanup_in_the_chat(windows, cmd):
    asked, out = _claude(cmd)
    assert asked == [] and out == {}, (asked, out)


@pytest.mark.parametrize("cmd", ["rm -rf /c/Users/y/chat", "rm -rf /c", "rm -rf /c/Users/y/other",
                                 "bash -c 'rm -rf /c/Users/y/chat/build'"])
def test_claude_hook_still_asks(windows, cmd):
    asked, out = _claude(cmd)
    assert asked and asked[0].startswith(security.DESTRUCTION), asked
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"


@pytest.mark.parametrize("cmd", ["rm -rf /c/Users/y/chat/build", "bash -lc 'rm -rf /c/Users/y/chat/build'"])
def test_codex_on_windows_still_asks(windows, cmd):
    asked: list = []
    p = _provider(CodexProvider, asked)
    sent: list = []

    async def send(msg):
        sent.append(msg)

    p._send = send
    asyncio.run(p._server_request(1, "item/commandExecution/requestApproval",
                                  {"command": cmd, "cwd": CHAT}))
    assert asked and asked[0].startswith(security.DESTRUCTION), asked
    assert sent[-1]["result"]["decision"] == "decline"
