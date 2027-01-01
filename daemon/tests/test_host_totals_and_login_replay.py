"""Database chat totals in host.info and login prompt/result delivery across socket reconnects."""
from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from divan import accounts as acct
from divan.db import DB
from divan.server import Server


def test_chat_totals_include_all_archived_chats(tmp_path):
    db = DB(tmp_path / "divan.db")
    for i in range(65):
        chat = db.create_chat(
            title=f"Archived {i}",
            provider="claude",
            model="opus",
            cwd=str(tmp_path),
        )
        db.update_chat(chat["id"], archived=1, total_cost_usd=0.5, updated_at=1000.0 + i)
    for i in range(3):
        chat = db.create_chat(
            title=f"Active {i}",
            provider="claude",
            model="opus",
            cwd=str(tmp_path),
        )
        db.update_chat(chat["id"], total_cost_usd=1.25)

    listed = db.list_chats(include_archived=True, archived_limit=50)
    assert len(listed) == 53
    total_chats, total_cost = db.chat_totals()
    assert total_chats == 68
    assert total_cost == pytest.approx(65 * 0.5 + 3 * 1.25)

    srv = object.__new__(Server)
    srv.cfg = SimpleNamespace(
        host_name="studio",
        demo=True,
        remote_control=False,
        terminal=True,
        auto_archive_h=0,
        owner_name="",
        board_home="",
        default_lang=None,
        allowed_roots=[str(tmp_path)],
        default_cwd="",
        talk=False,
        talk_engine="local",
        refresh_tunnel=lambda: None,
    )
    srv._versions = {"claude": None, "codex": None, "gemini": None}
    srv.started = time.time() - 10
    srv.restarts = 0
    srv.draining = False
    srv.updater = SimpleNamespace(state={})
    srv.sessions = SimpleNamespace(active_count=lambda: 0)
    srv.clients = {}
    srv.lan_addrs = []
    srv.db = db
    srv.new_chat_cwd = lambda: str(tmp_path)

    info = srv.host_info()
    assert info["total_chats"] == 68
    assert info["total_cost_usd"] == pytest.approx(65 * 0.5 + 3 * 1.25)


def test_account_login_replays_prompt_and_routes_done_to_reconnected_socket(monkeypatch, tmp_path):
    class FakeLoginSession:
        def __init__(self, account, emit, **kwargs):
            self.account = account
            self.emit = emit
            self.needs_code = True
            self.done = False

        async def start(self):
            pass

        async def submit_code(self, code):
            self.done = True
            await self.emit("account.login.done", {
                "account_id": self.account.id,
                "ok": code == "valid-auth-code",
                "detail": "user@example.com",
                "error": None,
                "retryable": False,
            })

        async def cancel(self):
            self.done = True

    monkeypatch.setattr(acct, "LoginSession", FakeLoginSession)
    monkeypatch.setattr(acct, "invalidate_transfers", lambda *_: None)

    srv = object.__new__(Server)
    srv.accounts = {
        "c1": acct.Account("c1", "claude", "Primary", home=str(tmp_path / "c1"), logged_in=False),
    }
    srv.logins = {}
    srv.captchas = None
    srv.conns = {}
    srv.cfg = SimpleNamespace(save=Mock())
    srv.learn_transcription = AsyncMock(return_value=False)
    srv.host_info_async = AsyncMock(return_value={"name": "studio"})
    srv.catalog_async = AsyncMock(return_value={})
    srv._quota_identity = lambda *_: None
    sent: list[tuple[object, dict]] = []

    async def fake_send_to(ws, payload, *args, **kwargs):
        sent.append((ws, payload))

    srv.send_to = fake_send_to

    async def run():
        dev = SimpleNamespace(
            id="dev-1", name="", app=False, web=True, lang="en",
            push_approval=True, push_done=True, push_token=None, voip_token=None,
        )
        other_dev = SimpleNamespace(
            id="dev-2", name="", app=False, web=True, lang="en",
            push_approval=True, push_done=True, push_token=None, voip_token=None,
        )
        ws1, ws2, ws_other = object(), object(), object()

        res = await srv.h_account_login(dev, {"account_id": "c1", "method": "token"}, ws1)
        assert res["started"] is True and res["needs_code"] is True

        session = srv.logins["c1"]
        await session.emit("account.login.prompt", {
            "account_id": "c1",
            "provider": "claude",
            "url": "https://claude.ai/oauth/authorize",
            "needs_code": True,
        })
        assert [p["event"] for w, p in sent if w is ws1] == ["account.login.prompt"]

        # Another device greeting does not receive dev-1's prompt.
        await srv.h_hello(other_dev, {}, ws_other)
        assert [p for w, p in sent if w is ws_other] == []

        # When dev-1 reconnects on ws2, hello replays the latest prompt to ws2.
        await srv.h_hello(dev, {}, ws2)
        assert [p["event"] for w, p in sent if w is ws2] == ["account.login.prompt"]

        # Submitting the code on a third socket ws3 delivers account.login.done to ws3.
        ws3 = object()
        await srv.h_account_login_submit(dev, {"account_id": "c1", "code": "valid-auth-code"}, ws3)
        done_events = [p for w, p in sent if w is ws3 and p["event"] == "account.login.done"]
        assert len(done_events) == 1
        assert done_events[0]["data"]["ok"] is True

        # Direct handler calls with ws=None still emit through send_to(None, ...).
        await srv.h_account_login(dev, {"account_id": "c1", "method": "token"}, None)
        await srv.logins["c1"].emit("account.login.prompt", {
            "account_id": "c1", "provider": "claude", "url": "https://claude.ai/oauth/authorize", "needs_code": True,
        })
        await srv.h_account_login_submit(dev, {"account_id": "c1", "code": "valid-auth-code"})
        assert [p["event"] for w, p in sent if w is None] == ["account.login.prompt", "account.login.done"]

        # A lightweight Server fixture without a logins map still handles hello cleanly.
        bare = object.__new__(Server)
        bare.cfg = SimpleNamespace(save=Mock())
        bare.learn_transcription = AsyncMock(return_value=False)
        bare.host_info_async = AsyncMock(return_value={"name": "studio"})
        bare.catalog_async = AsyncMock(return_value={})
        hello = await bare.h_hello(dev, {}, object())
        assert hello["host"] == {"name": "studio"}

    asyncio.run(run())
