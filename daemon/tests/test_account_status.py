"""What a sign-in check makes of a CLI that gives no status, and where agy runs
when it needs no project. Nothing here reaches a real CLI."""
import asyncio
import json
import os
import stat
import subprocess
import tempfile
from dataclasses import replace
from types import SimpleNamespace

import pytest

from divan import accounts as acct
from divan.providers import gemini

SIGNED_IN = {
    "claude": json.dumps({"loggedIn": True, "authMethod": "claude.ai", "email": "dummy@example.com",
                          "subscriptionType": "max", "loginExpiresAt": "2030-03-17T17:46:40Z"}),
    "codex": "Logged in using ChatGPT (pro)",
}


def printed(stdout):
    return lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stdout, "")


def raises(exc):
    def run(cmd, **kw):
        raise exc
    return run


def signed_in(tmp_path, monkeypatch, provider):
    """An account the CLI has said is signed in."""
    monkeypatch.setattr(acct.tools, "find_cli", lambda name: "/dummy/" + name)
    monkeypatch.setattr(acct.subprocess, "run", printed(SIGNED_IN[provider]))
    a = acct.refresh(acct.Account("a1", provider, "Work", home=str(tmp_path / "a1")))
    assert a.logged_in and a.detail and a.plan
    return a


def known(a):
    return a.logged_in, a.detail, a.plan, a.expires_at


NO_STATUS = {
    "timed out": raises(subprocess.TimeoutExpired(["claude"], 25)),
    "could not start": raises(OSError(26, "Text file busy")),
    "printed nothing": printed(""),
}


@pytest.mark.parametrize("provider,how", [
    *((p, h) for p in ("claude", "codex") for h in NO_STATUS),
    ("claude", "printed no JSON"), ("claude", "printed JSON with no status"),
])
def test_a_status_the_cli_does_not_give_is_not_a_sign_out(tmp_path, monkeypatch, provider, how):
    a = signed_in(tmp_path, monkeypatch, provider)
    before = known(a)
    monkeypatch.setattr(acct.subprocess, "run", NO_STATUS.get(how) or printed(
        "Error: loading" if how == "printed no JSON" else json.dumps({"configDirectory": "x"})))
    acct.refresh(a)
    assert known(a) == before
    # A copy made to try a new sign-in on is not the account the CLI answered for.
    fresh = acct.refresh(replace(a))
    assert known(fresh) == (False, "", "", None)
    # And an answer is still an answer.
    monkeypatch.setattr(acct.subprocess, "run", printed(
        json.dumps({"loggedIn": False, "authMethod": "none"}) if provider == "claude" else "Not logged in"))
    acct.refresh(a)
    assert not a.logged_in


def test_a_sign_in_being_made_is_not_taken_as_working_when_the_cli_gives_no_status(tmp_path, monkeypatch):
    a = signed_in(tmp_path, monkeypatch, "codex")
    monkeypatch.setattr(acct, "check_api_key", lambda *args: (True, ""))

    def run(cmd, **kw):
        if cmd[1:] == ["login", "--with-api-key"]:
            return subprocess.CompletedProcess(cmd, 0, "", "")
        raise subprocess.TimeoutExpired(cmd, 25)

    monkeypatch.setattr(acct.subprocess, "run", run)
    got, ok, _ = acct.login_with_key(a, "dummy-codex-key")
    assert not ok and got is a and a.api_key is None
    assert not acct._cred_path(a).exists()


@pytest.mark.parametrize("command", ["usage", "models"])
def test_agy_runs_in_a_folder_nobody_else_can_put_anything_in(tmp_path, monkeypatch, command):
    seen = {}

    def look(cwd):
        st = os.stat(cwd)
        seen.update(cwd=cwd, mode=stat.S_IMODE(st.st_mode), owner=st.st_uid, empty=not os.listdir(cwd))

    account = acct.Account("g1", "gemini", "Gemini", home=str(tmp_path / "g1"))
    if command == "usage":
        monkeypatch.setattr(acct.tools, "find_cli", lambda name: "/dummy/agy")
        monkeypatch.setattr(acct.subprocess, "run", lambda cmd, **kw: (
            look(kw["cwd"]), subprocess.CompletedProcess(cmd, 1, "", ""))[1])
        acct.agy_usage(account)
    else:
        async def find(name):
            return "/dummy/agy"

        async def spawn(*cmd, cwd=None, **kw):
            look(cwd)

            async def communicate():
                return b"", b""
            return SimpleNamespace(communicate=communicate, returncode=0)

        monkeypatch.setattr(gemini.tools, "find_cli_async", find)
        monkeypatch.setattr(gemini.asyncio, "create_subprocess_exec", spawn)
        asyncio.run(gemini.live_models(account))
    shared = os.path.realpath(tempfile.gettempdir())
    assert seen and os.path.realpath(seen["cwd"]) != shared
    assert seen["mode"] == 0o700 and seen["owner"] == os.getuid() and seen["empty"]
    assert not os.path.exists(seen["cwd"])
