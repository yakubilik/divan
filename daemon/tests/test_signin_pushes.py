"""The phones hear before a sign-in ends, and when no Claude account is left.

25 Dec 2026: the last working Claude sign-in ran out at 11:16 and nothing ran on
Claude for ten hours; its end date was known, and nobody was told.
"""
from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

import divan.server as server
from divan import accounts as acct
from divan import pool
from divan.config import Device
from divan.db import DB
from divan.server import Server

DAY = 86400.0


def make_host(path, accounts):
    s = object.__new__(Server)
    s.db = DB(path)
    s.cfg = SimpleNamespace(demo=False, host_name="mac", devices={
        "p": Device(id="p", name="phone", token_hash="0" * 64, created_at=0, push_token="tok-p")})
    s.accounts = {a.id: a for a in accounts}
    s.limits, s._usage_asked, s._live_checked, s._alerts = {}, {}, {}, set()
    s.pool = pool.Pool(pool.Settings(enabled=False), lambda: s.accounts, s._limit_rows)
    return s


@pytest.fixture
def sent(monkeypatch):
    got: list[dict] = []

    async def push(tokens, title, body, data=None):
        got.append({"tokens": tokens, "title": title, "body": body, "data": data})
    monkeypatch.setattr(server, "send_push", push)
    return got


def run(s, coro):
    async def go():
        out = await coro
        await asyncio.gather(*list(s._alerts))
        return out
    return asyncio.run(go())


def account(aid="a", label="Work Max", left=None, logged_in=True):
    return acct.Account(aid, "claude", label, home=f"/nowhere/{aid}", logged_in=logged_in,
                        detail="someone@example.com",
                        expires_at=None if left is None else time.time() + left)


def test_a_sign_in_ending_in_two_and_a_half_days_is_told_once_then_again_on_its_last_day(
        tmp_path, sent, monkeypatch):
    now = [time.time()]
    monkeypatch.setattr(server.time, "time", lambda: now[0])
    a = account(left=2.5 * DAY)
    s = make_host(tmp_path / "db.sqlite", [a])
    run(s, s.signin_countdown())
    assert len(sent) == 1 and "Work Max" in sent[0]["body"] and "3 days" in sent[0]["body"]
    assert sent[0]["data"]["kind"] == "signin_days" and sent[0]["tokens"] == ["tok-p"]
    now[0] += 3600
    run(s, s.signin_countdown())
    run(s, s.signin_countdown())
    assert len(sent) == 1
    s.db._c.close()
    # A restart: the same database, a new daemon.
    s = make_host(tmp_path / "db.sqlite", [a])
    run(s, s.signin_countdown())
    assert len(sent) == 1
    # Under a day left of the same sign-in.
    now[0] += 1.6 * DAY
    run(s, s.signin_countdown())
    assert len(sent) == 2 and "within a day" in sent[1]["body"] and "Work Max" in sent[1]["body"]
    assert sent[1]["data"]["kind"] == "signin_day"
    run(s, s.signin_countdown())
    assert len(sent) == 2
    s.db._c.close()


def test_the_last_day_alone_is_one_push_and_not_two(tmp_path, sent):
    s = make_host(tmp_path / "db.sqlite", [account(left=0.5 * DAY)])
    run(s, s.signin_countdown())
    run(s, s.signin_countdown())
    assert [m["data"]["kind"] for m in sent] == ["signin_day"]
    s.db._c.close()


def test_a_new_sign_in_waits_for_its_own_last_three_days(tmp_path, sent):
    a = account(left=0.5 * DAY)
    s = make_host(tmp_path / "db.sqlite", [a])
    run(s, s.signin_countdown())
    assert len(sent) == 1
    # Signed in again: a new end, 30 days out.
    a.expires_at = time.time() + 30 * DAY
    run(s, s.signin_countdown())
    assert len(sent) == 1
    a.expires_at = time.time() + 2.9 * DAY
    run(s, s.signin_countdown())
    assert len(sent) == 2 and sent[1]["data"]["kind"] == "signin_days"
    s.db._c.close()


def test_no_known_end_or_signed_out_is_no_countdown(tmp_path, sent):
    s = make_host(tmp_path / "db.sqlite", [
        account("a", left=None), account("b", left=0.5 * DAY, logged_in=False),
        account("c", left=-DAY)])
    run(s, s.signin_countdown())
    assert sent == []
    s.db._c.close()


def test_no_claude_account_is_told_once_per_outage(tmp_path, sent):
    a = account(label="Built-in", logged_in=False)
    s = make_host(tmp_path / "db.sqlite", [a])
    s._signed_in = AsyncMock(side_effect=lambda acc, fresh=False: acc.logged_in)
    s._pool_on = Mock(return_value=False)
    chat = {"id": None, "provider": "claude", "account_id": "a"}
    assert run(s, s._live_account(chat)) is None
    assert len(sent) == 1 and sent[0]["data"]["kind"] == "signin_none"
    assert "No Claude account is signed in" in sent[0]["body"] and "Built-in" in sent[0]["body"]
    for _ in range(3):
        run(s, s._live_account(chat))
    assert len(sent) == 1
    # A restart in the same outage says nothing new either.
    s.db._c.close()
    s = make_host(tmp_path / "db.sqlite", [a])
    s._signed_in = AsyncMock(side_effect=lambda acc, fresh=False: acc.logged_in)
    s._pool_on = Mock(return_value=False)
    run(s, s._live_account(chat))
    assert len(sent) == 1
    # Signed in again, a turn runs; then it goes once more.
    a.logged_in = True
    assert run(s, s._live_account(chat)) is None
    assert len(sent) == 1
    a.logged_in = False
    run(s, s._live_account(chat))
    run(s, s._live_account(chat))
    assert len(sent) == 2 and sent[1]["data"]["kind"] == "signin_none"
    s.db._c.close()


def test_another_tool_out_of_accounts_is_not_a_claude_outage(tmp_path, sent):
    s = make_host(tmp_path / "db.sqlite", [acct.Account("x", "codex", "Codex", home="/nowhere/x")])
    s._signed_in = AsyncMock(return_value=False)
    s._pool_on = Mock(return_value=False)
    run(s, s._live_account({"id": None, "provider": "codex", "account_id": "x"}))
    assert sent == []
    s.db._c.close()


def test_the_push_names_the_label_and_never_a_token_key_or_mail(tmp_path, sent):
    a = account(label="me@example.com Team", left=2 * DAY)
    # Built here so that the scan does not read a token into the file.
    a.api_key = "-".join(["sk", "ant", "oat01", "placeholder"])
    a.key_expires_at = a.expires_at
    s = make_host(tmp_path / "db.sqlite", [a])
    run(s, s.signin_countdown())

    async def out():
        s._claude_out(True, a)
    run(s, out())
    assert len(sent) == 2
    for m in sent:
        text = m["title"] + " " + m["body"] + " " + repr(m["data"])
        assert "Team" in m["body"]
        assert "@" not in text and "sk-ant" not in text and "placeholder" not in text
    assert server._push_label(acct.Account("z", "claude", "x@y.org")) == "Claude"
    s.db._c.close()
