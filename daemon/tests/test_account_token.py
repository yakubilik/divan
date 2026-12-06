"""The token method (docs/PROTOCOL.md, "The token method").

The token method is driven end to end through a real pty against a stand-in
`claude` that prints what `claude setup-token` (2.1.334) prints: an Ink screen
whose words are placed with cursor moves, the link inside an OSC 8 hyperlink
with an `id=` parameter, and at the end the token wrapped over several lines.
Nothing here reaches a real CLI, keychain or the service."""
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
    w("\r\nStore\x1b[7Gthis token securely. You won't be able to see it again.\r\n")
    sys.stdout.flush()
elif args[:1] == ["-p"]:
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


@pytest.mark.parametrize("accepted", [True, False])
def test_the_token_method_keeps_the_token_for_a_year_and_says_it_nowhere(
        fake_claude, tmp_path, monkeypatch, caplog, accepted):
    if not accepted:
        monkeypatch.setenv("FAKE_REJECT", "1")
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

