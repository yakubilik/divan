"""The token method and sharing a token on a shared Mac (docs/PROTOCOL.md,
"The token method" and "Sharing a sign-in").

The token method is driven end to end through a real pty against a stand-in
`claude` that prints what `claude setup-token` (2.1.334) prints: an Ink screen
whose words are placed with cursor moves, the link inside an OSC 8 hyperlink
with an `id=` parameter, and at the end the token wrapped over several lines.
Sharing runs a stand-in `divan-person` that writes down its arguments and its
stdin. Nothing here reaches a real CLI, sudo, keychain or the service."""
import asyncio
import json
import logging
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from divan import accounts as acct
from divan.config import Config
from divan.errors import Err
from divan.server import Server

URL = "https://claude.ai/oauth/authorize?code=true&x=dummy"
CODE = "dummy-authorization-code#dummy-state"
# Built here rather than written out, so the secret scanner sees no token.
TOKEN = "sk-ant-oat01-" + "Zq9_x-" * 15

FAKE_CLAUDE = r'''#!{python}
import json, os, sys
url, token = os.environ["FAKE_URL"], os.environ["FAKE_TOKEN"]
signed_in = os.environ.get("CLAUDE_CODE_OAUTH_TOKEN") == token and not os.environ.get("FAKE_REJECT")
args = sys.argv[1:]
if args == ["setup-token"]:
    if os.environ.get("FAKE_RUNS"):
        with open(os.environ["FAKE_RUNS"], "a") as runs:
            runs.write("setup-token\n")
    w = sys.stdout.write
    w("\x1b[?25l\x1b[2KWelcome\x1b[9Gto\x1b[12GClaude\x1b[19GCode\x1b[24Gv2.1.334\r\n")
    w("This\x1b[6Gwill guide you through long-lived (1-year) auth token setup for your Claude account.\r\n")
    w("Opening browser to sign in…\r\n")
    w("Browser didn't open? Use the URL below to sign in (c to copy)\r\n")
    w("\x1b]8;id=uvsbcf;" + url + "\x07" + url + "\x1b]8;;\x07\r\n")
    w("Paste code here if prompted\r\n> ")
    sys.stdout.flush()
    if sys.stdin.readline().strip() != os.environ["FAKE_CODE"]:
        print("OAuth error: invalid code")
        sys.exit(1)
    w("\r\n\x1b[32m✓\x1b[39m Long-lived authentication token created successfully!\r\n\r\n")
    w("Your\x1b[6GOAuth token (valid\x1b[24Gfor 1 year):\r\n\r\n")
    for i in range(0, len(token), 24):
        w("\x1b[2G" + token[i:i + 24] + "\r\n")
    # FAKE_ECHO: the token once more after the end marker, as a hint or a
    # redraw might put it.
    echo = (" export CLAUDE_CODE_OAUTH_TOKEN=" + token) if os.environ.get("FAKE_ECHO") else ""
    w("\r\nStore\x1b[7Gthis token securely. You won't be able to see it again." + echo + "\r\n")
    sys.stdout.flush()
elif args[:1] == ["-p"]:
    if os.environ.get("FAKE_OFFLINE"):
        print("API Error: Connection error.")
        sys.exit(1)
    if signed_in and os.environ.get("FAKE_LIMIT"):
        print("You've hit your 5-hour limit · resets 2:10am (Europe/Istanbul)")
        sys.exit(1)
    print("ok" if signed_in else "Invalid API key · Please run /login")
    sys.exit(0 if signed_in else 1)
elif args == ["auth", "status"]:
    print(json.dumps({{"loggedIn": signed_in, "authMethod": "oauth_token" if signed_in else "none"}}))
'''


@pytest.fixture
def fake_claude(tmp_path, monkeypatch):
    cli = tmp_path / "claude"
    cli.write_text(FAKE_CLAUDE.format(python=sys.executable))
    cli.chmod(0o755)
    monkeypatch.setattr(acct.tools, "find_cli", lambda provider: str(cli))
    monkeypatch.setenv("FAKE_URL", URL)
    monkeypatch.setenv("FAKE_CODE", CODE)
    monkeypatch.setenv("FAKE_TOKEN", TOKEN)
    monkeypatch.setenv("DIVAN_MAIL_SIGNIN", "0")
    for name in ("_keychain_delete", "_keychain_read"):
        monkeypatch.setattr(acct, name, lambda *_: None)
    monkeypatch.setattr(acct, "_keychain_exists", lambda *_: False)
    return cli


def host(tmp_path, people=None, accounts=()):
    """A server with only what the account requests touch."""
    s = object.__new__(Server)
    s.cfg = Config(people=people or {})
    s.cfg.save = Mock()
    s.accounts = {a.id: a for a in accounts}
    s.logins = {}
    s.sessions = SimpleNamespace(sessions={})
    s.captchas = None
    s._replace_account_quota = Mock()
    s._refresh_account_chats = AsyncMock()
    s.send_to = AsyncMock()
    return s


def events(s):
    return [c.args[1] for c in s.send_to.call_args_list]


async def wait_for(s, kind, n=1, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        got = [e for e in events(s) if e.get("event") == kind]
        if len(got) >= n:
            return got[n - 1]["data"]
        await asyncio.sleep(0.05)
    raise AssertionError(f"no {kind}: {events(s)}")


@pytest.mark.parametrize("accepted", [True, "at its usage limit", False])
def test_the_token_method_keeps_the_token_for_a_year_and_says_it_nowhere(
        fake_claude, tmp_path, monkeypatch, caplog, accepted):
    # An account at its usage limit is still signed in: the token is kept.
    if accepted == "at its usage limit":
        monkeypatch.setenv("FAKE_LIMIT", "1")
    if not accepted:
        monkeypatch.setenv("FAKE_REJECT", "1")
        monkeypatch.setenv("FAKE_ECHO", "1")
    a = acct.Account("claude-0a1b2c", "claude", "Work", home=str(tmp_path / "work"))
    s = host(tmp_path, accounts=[a])
    dev = SimpleNamespace(id="d1", name="Dummy phone", tunnel=False)
    caplog.set_level(logging.DEBUG)

    async def go():
        started = await s.h_account_login(dev, {"account_id": a.id}, None)
        assert started["needs_code"]
        prompt = await wait_for(s, "account.login.prompt")
        assert prompt["url"] == URL and prompt["needs_code"]
        await s.h_account_login_submit(dev, {"account_id": a.id, "code": CODE})
        return await wait_for(s, "account.login.done")

    made = time.time()
    done = asyncio.run(go())
    kept = s.accounts[a.id]
    if accepted:
        assert done["ok"] and kept.api_key == TOKEN and kept.logged_in
        assert made + acct.TOKEN_LIFE_S - 5 < kept.public()["expires_at"] < time.time() + acct.TOKEN_LIFE_S
        stored = s.cfg.accounts[a.id]
        assert stored["api_key"] == TOKEN and stored["key_expires_at"] == kept.key_expires_at
        assert any("login ok" in r.getMessage() for r in caplog.records)
    else:
        assert not done["ok"] and done["error_code"] == "bad_key" and kept.api_key is None
        # the CLI's own words were written down, the token among them was not
        dump = [r.getMessage() for r in caplog.records if "cli|" in r.getMessage()]
        assert any("valid for 1 year" in line for line in dump), dump
    said = json.dumps(events(s)) + "\n".join(
        r.getMessage() + str(r.args) for r in caplog.records)
    for piece in (TOKEN, TOKEN[24:48], TOKEN[-12:]):
        assert piece not in said


@pytest.mark.parametrize("why", ["a chat is busy on it", "the check could not be made"])
def test_a_token_that_could_not_be_kept_is_tried_again_without_another_browser_sign_in(
        fake_claude, tmp_path, monkeypatch, caplog, why):
    runs = tmp_path / "runs"
    monkeypatch.setenv("FAKE_RUNS", str(runs))
    a = acct.Account("claude-0a1b2c", "claude", "Work", home=str(tmp_path / "work"))
    s = host(tmp_path, accounts=[a])
    s.db = SimpleNamespace(get_chat=lambda cid: None)
    dev = SimpleNamespace(id="d1", name="Dummy phone", tunnel=False)
    busy = SimpleNamespace(chat_id="c1", _provider_owner=f"claude:{a.id}", _provider_quota_owner=None,
                           is_busy=lambda: True, _wake=None, _renaming=None, _recapping=None,
                           _reviewing=None, _noting=None, recheck_pool=lambda: None)
    caplog.set_level(logging.DEBUG)

    async def go():
        if why == "a chat is busy on it":
            # Known before the browser opens: said then, and nothing is run.
            s.sessions.sessions["c1"] = busy
            with pytest.raises(Err) as refused:
                await s.h_account_login(dev, {"account_id": a.id, "method": "token"}, None)
            assert refused.value.code == "busy" and not runs.exists()
            del s.sessions.sessions["c1"]
        await s.h_account_login(dev, {"account_id": a.id, "method": "token"}, None)
        await wait_for(s, "account.login.prompt")
        if why == "a chat is busy on it":
            s.sessions.sessions["c1"] = busy           # a chat started meanwhile
        else:
            monkeypatch.setenv("FAKE_OFFLINE", "1")
        await s.h_account_login_submit(dev, {"account_id": a.id, "code": CODE})
        first = await wait_for(s, "account.login.done")
        staged = Path(a.home) / ".divan-login" / acct.STAGED_TOKEN
        assert staged.stat().st_mode & 0o077 == 0          # kept for this user alone
        first_ends = json.loads(staged.read_text())["expires_at"]
        s.sessions.sessions.pop("c1", None)
        monkeypatch.setenv("FAKE_OFFLINE", "1")
        await s.h_account_login(dev, {"account_id": a.id, "method": "token"}, None)
        second = await wait_for(s, "account.login.done", 2)
        assert not second["ok"] and second["error_code"] == "login_incomplete"
        assert json.loads(staged.read_text())["expires_at"] == first_ends
        monkeypatch.delenv("FAKE_OFFLINE", raising=False)
        await s.h_account_login(dev, {"account_id": a.id, "method": "token"}, None)
        return first, first_ends, await wait_for(s, "account.login.done", 3)

    made = time.time()
    first, first_ends, third = asyncio.run(go())
    assert not first["ok"] and first["retryable"]
    assert first["error_code"] == ("busy" if why == "a chat is busy on it" else "login_incomplete")
    kept = s.accounts[a.id]
    assert third["ok"] and kept.api_key == TOKEN and kept.logged_in
    assert kept.key_expires_at == first_ends
    assert runs.read_text().splitlines() == ["setup-token"]       # the browser was opened once
    assert made + acct.TOKEN_LIFE_S - 5 < kept.key_expires_at < made + acct.TOKEN_LIFE_S + 60
    assert len([e for e in events(s) if e.get("event") == "account.login.prompt"]) == 1
    assert not (Path(a.home) / ".divan-login").exists()
    said = json.dumps(events(s)) + "\n".join(r.getMessage() + str(r.args) for r in caplog.records)
    for piece in (TOKEN, TOKEN[24:48], TOKEN[-12:]):
        assert piece not in said


def share_host(tmp_path, monkeypatch, people=None, refuse=False, stopped=False):
    """A server on the admin's daemon of a shared Mac, with a stand-in
    divan-person that writes each call's arguments and stdin to a file."""
    calls = tmp_path / "calls"
    calls.mkdir()
    tool = tmp_path / "divan-person"
    tool.write_text(f"""#!/bin/sh
printf '%s\\n' "$@" > "{calls}/$$.args"
cat > "{calls}/$$.stdin"
{"exit 1" if refuse else ""}
{'[ "$1" = account ] && { echo "their daemon is stopped" >&2; exit 1; }' if stopped else ""}
[ "$1" = list ] && printf 'ann 8801 running 127.0.0.1:8801\\nbob 8803 stopped\\n'
exit 0
""")
    tool.chmod(0o755)
    monkeypatch.setattr(acct, "PERSON_TOOL", (str(tool),))
    token = acct.Account("claude-aa11bb", "claude", "Team token", home=str(tmp_path / "t"),
                         api_key=TOKEN, logged_in=True)
    browser = acct.Account("claude-cc22dd", "claude", "Browser", home=str(tmp_path / "b"), logged_in=True)
    s = host(tmp_path, people=people, accounts=[token, browser])

    def made():
        out = []
        for f in sorted(calls.glob("*.args")):
            out.append((f.read_text().splitlines(), f.with_suffix(".stdin").read_text()))
            f.unlink()
            f.with_suffix(".stdin").unlink()
        return sorted(out)
    return s, token, browser, made


ADMIN = SimpleNamespace(id="dev-ada", name="Ada's phone", tunnel=False)


def test_a_token_goes_to_everyone_on_stdin_never_in_argv(tmp_path, monkeypatch):
    s, token, _, made = share_host(tmp_path, monkeypatch)
    listed = asyncio.run(s.h_account_list(ADMIN, {}))
    assert listed["sharing"] == {"people": ["ann", "bob"]}
    made()
    got = asyncio.run(s.h_account_share(ADMIN, {"account_id": token.id}))
    calls = made()
    adds = [c for c in calls if c[0][0] == "account"]
    assert [c[0] for c in adds] == [["account", p, "--add", token.id, "Team token"] for p in ("ann", "bob")]
    assert all(stdin == TOKEN + "\n" for _, stdin in adds)
    assert not any(TOKEN in arg for argv, _ in calls for arg in argv)
    assert got["failed"] == {} and got["account"]["shared_with"] == ["ann", "bob"]
    assert s.cfg.accounts[token.id]["shared_with"] == ["ann", "bob"]


def test_unshare_takes_it_back_with_remove(tmp_path, monkeypatch):
    s, token, _, made = share_host(tmp_path, monkeypatch)
    token.shared_with = ["ann", "bob"]
    got = asyncio.run(s.h_account_unshare(ADMIN, {"account_id": token.id, "people": ["bob"]}))
    assert [c[0] for c in made() if c[0][0] == "account"] == [["account", "bob", "--remove", token.id]]
    assert got["account"]["shared_with"] == ["ann"]


def test_a_browser_signin_is_not_shared(tmp_path, monkeypatch):
    s, _, browser, made = share_host(tmp_path, monkeypatch)
    with pytest.raises(Err) as e:
        asyncio.run(s.h_account_share(ADMIN, {"account_id": browser.id}))
    assert e.value.code == "needs_token"
    assert not [c for c in made() if c[0][0] == "account"] and browser.shared_with == []


@pytest.mark.parametrize("who", ["another person's device", "a daemon that may not sudo",
                                 "a person's daemon whose user may sudo"])
def test_only_the_admin_shares(tmp_path, monkeypatch, who):
    people = {"ada": ["dev-ada"], "ben": ["dev-ben"]}
    dev = ADMIN
    if who == "another person's device":
        dev = SimpleNamespace(id="dev-ben", name="Ben's phone", tunnel=False)
    if who == "a person's daemon whose user may sudo":
        monkeypatch.setattr(acct.getpass, "getuser", lambda: "ann")
    s, token, _, made = share_host(tmp_path, monkeypatch, people=people,
                                   refuse=who == "a daemon that may not sudo")
    assert "sharing" not in asyncio.run(s.h_account_list(dev, {}))
    with pytest.raises(Err) as e:
        asyncio.run(s.h_account_share(dev, {"account_id": token.id}))
    assert e.value.code == "not_allowed"
    assert not [c for c in made() if c[0][0] == "account"] and token.shared_with == []


@pytest.mark.parametrize("case", ["reached", "a daemon stopped", "no helper to run"])
def test_a_shared_account_is_taken_back_before_it_is_deleted(tmp_path, monkeypatch, case):
    s, token, _, made = share_host(tmp_path, monkeypatch, stopped=case == "a daemon stopped",
                                   refuse=case == "no helper to run")
    # "carl" has left the Mac: nothing to take back, nothing to wait on.
    token.shared_with = ["ann", "bob", "carl"]
    s._release_chats = AsyncMock()                 # no chats on this stand-in host
    if case == "a daemon stopped":
        with pytest.raises(Err) as e:
            asyncio.run(s.h_account_delete(ADMIN, {"account_id": token.id}))
        assert e.value.code == "still_shared" and "ann (their daemon is stopped)" in str(e.value)
        assert s.accounts[token.id].shared_with == ["ann", "bob"]
    else:
        # Where the helper cannot be run, nothing can be taken back: the
        # delete is not held up forever.
        asyncio.run(s.h_account_delete(ADMIN, {"account_id": token.id}))
        assert token.id not in s.accounts
    removes = [c[0] for c in made() if c[0][0] == "account"]
    assert removes == ([] if case == "no helper to run"
                       else [["account", p, "--remove", token.id] for p in ("ann", "bob")])


def test_a_shared_account_whose_name_is_taken_gets_a_number(tmp_path, monkeypatch):
    s, token, _, _ = share_host(tmp_path, monkeypatch)
    got = asyncio.run(s.h_account_create(ADMIN, {"provider": "claude", "label": "Team token",
                                                 "account_id": "claude-ee33ff"}))
    assert got["id"] == "claude-ee33ff" and got["label"] == "Team token 2"
