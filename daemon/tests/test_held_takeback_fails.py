"""A held CLI that cannot be taken back is stopped and its turn picked up again.

7 Nov 2026: a take-back timed out and the daemon simply logged it. The SDK's
reader and the relay stayed attached to the CLI, the chat stayed "running", and
every tool call the CLI made waited sixteen minutes on a hook nobody answered.
Now a failed connect leaves nothing attached, and the turn starts again from the
transcript on a fresh CLI.
"""
from __future__ import annotations

import asyncio
import json
import shutil
import time

import pytest

from divan import held
from divan.db import DB
from divan.providers import claude as claude_mod
from divan.providers.base import ProviderConfig
from divan.providers.claude import ClaudeProvider
from divan.server import DB_PATH, Server

from test_held import FAKE, fake  # noqa: F401  (a fixture)
from test_restart_holds_sends import server


class FailingClient:
    made: list = []

    def __init__(self, options=None):
        self.disconnected = False
        FailingClient.made.append(self)

    async def connect(self, prompt=None):
        raise Exception("Control request timeout: initialize")

    async def disconnect(self):
        self.disconnected = True


@pytest.fixture()
def failing(monkeypatch):
    FailingClient.made = []
    stopped: list = []

    async def stop(key, timeout=15):
        stopped.append(key)
        return True
    monkeypatch.setattr(claude_mod, "ClaudeSDKClient", FailingClient)
    monkeypatch.setattr(held, "enabled", lambda: True)
    monkeypatch.setattr(held, "stop", stop)
    monkeypatch.setattr(held, "relay_script", lambda: "/bin/false")
    return stopped


def provider() -> ClaudeProvider:
    async def emit(t, payload, persist):
        pass

    async def approval(tool, inp, reason):
        return "allow"
    pc = ProviderConfig(model="opus", effort=None, perm_mode="bypass", cwd="/tmp", session_id=None,
                        chat_id="takeback-1")
    return ClaudeProvider(pc, emit, approval)


def test_a_failed_take_back_disconnects_and_stops_the_held_cli(failing):
    async def go():
        p = provider()
        with pytest.raises(Exception):
            await p.attach(True)
        assert len(FailingClient.made) == 1                # no second try mid-turn
        assert FailingClient.made[0].disconnected          # the relay and reader are gone
        assert failing == ["takeback-1"]                   # and the CLI with them
        assert p._client is None and not p._turn_active
    asyncio.run(go())


def test_a_new_message_on_a_dead_held_cli_gets_a_fresh_one(failing):
    async def go():
        p = provider()
        with pytest.raises(Exception):
            await p._ensure_client()
        assert len(FailingClient.made) == 2                # stopped, then started again
        assert all(c.disconnected for c in FailingClient.made)
    asyncio.run(go())


@pytest.fixture()
def config_kept():
    """`server()` writes a demo config into the shared test home; put it back."""
    from divan.config import CONFIG_PATH
    before = CONFIG_PATH.read_text() if CONFIG_PATH.exists() else None
    yield
    if before is None:
        CONFIG_PATH.unlink(missing_ok=True)
    else:
        CONFIG_PATH.write_text(before)


def test_the_server_resumes_a_turn_it_could_not_take_back(monkeypatch, config_kept):
    async def go():
        srv, cwd = server()
        chat = await srv.h_chat_create(None, {"cwd": cwd, "title": "takeback"})
        cid = chat["id"]
        srv.db.append_event(cid, "message.user", {"text": "apply the plan", "attachments": []})
        stopped: list = []

        async def stop(key, timeout=15):
            stopped.append(key)
            return True

        async def attach(state):
            raise Exception("Control request timeout: initialize")
        monkeypatch.setattr(held, "enabled", lambda: True)
        monkeypatch.setattr(held, "live_keys", lambda: [cid])
        monkeypatch.setattr(held, "read_state", lambda k: {"in_turn": True})
        monkeypatch.setattr(held, "stop", stop)
        monkeypatch.setattr(srv.sessions.get(cid), "attach", attach)
        plans = await srv.attach_held()
        assert stopped == [cid]
        assert plans == [{"chat_id": cid, "messages": [("apply the plan", [], srv.db.deliveries(cid, ("pending",))[0]["seq"])]}]
    asyncio.run(go())


def test_a_turn_whose_holder_went_during_the_restart_is_resumed(monkeypatch, config_kept):
    """1 Dec 2026: a chat's CLI died while the daemon restarted. Its holder was
    still there when the database was opened, so the turn was not planned for a
    resume; it was gone by the take-back, so nothing took it back either. The
    turn was dropped and the chat showed its last tool running for hours."""
    async def go():
        srv, cwd = server()
        chat = await srv.h_chat_create(None, {"cwd": cwd, "title": "vanished"})
        cid = chat["id"]
        srv.db.append_event(cid, "message.user", {"text": "ship it", "attachments": []})
        srv.db.held_at_start = [cid]
        monkeypatch.setattr(held, "enabled", lambda: True)
        monkeypatch.setattr(held, "live_keys", lambda: [])
        plans = await srv.attach_held()
        assert plans == [{"chat_id": cid, "messages": [("ship it", [], srv.db.deliveries(cid, ("pending",))[0]["seq"])]}]
    asyncio.run(go())


@pytest.mark.parametrize("was", ["idle", "in turn", "finished"])
def test_a_cli_replaced_at_the_take_back_is_not_taken_for_the_old_one(monkeypatch, config_kept, fake, was):
    """21 Dec 2026: an update moved the CLI's path, and the relay put a new CLI in
    the place of the held one. It has neither the turn nor the background work."""
    async def go():
        srv, cwd = server()
        srv.cfg.demo = False
        cid = (await srv.h_chat_create(None, {"cwd": cwd, "title": "replaced"}))["id"]
        srv.db.mark_chat(cid, bg=json.dumps([{"id": "t1", "since": time.time()}]))
        srv.db.live_at_start = {cid}

        def make(path):
            monkeypatch.setenv("DIVAN_CLAUDE_CLI", str(path))

            async def nothing(*a):
                return None
            pc = ProviderConfig(model="opus", effort=None, perm_mode="bypass", cwd=cwd, session_id=None, chat_id=cid)
            return ClaudeProvider(pc, nothing, nothing)
        p1 = make(FAKE)
        await p1._ensure_client()
        if was != "idle":
            seq = srv.db.append_event(cid, "message.user", {"text": "go on", "attachments": []})["seq"]
            srv.db._c.execute("UPDATE deliveries SET state='running', turn_id='t-1' WHERE seq=?", (seq,))
        held.mark_detaching()
        await p1.close()
        held.clear_detaching()
        state = {**held.read_state(cid), "in_turn": was == "in turn", "delivery_ids": ["t-1"] * (was == "in turn"),
                 "completed_delivery_ids": ["t-1"] * (was == "finished")}
        real = held.read_state
        reads = iter([state])
        monkeypatch.setattr(held, "read_state", lambda k: next(reads, None) or real(k))
        monkeypatch.setattr(held, "live_keys", lambda: [cid] if real(cid) else [])
        s = srv.sessions.get(cid)
        moved = fake.with_name("fake_claude_moved.py")
        shutil.copy2(FAKE, moved)
        s.provider = make(moved)
        s.provider.on_tasks = s._on_tasks
        plans = await srv.attach_held()
        assert [p["chat_id"] for p in plans] == [cid] * (was == "in turn")
        assert srv.db.get_chat(cid)["bg"] == [] and not s.has_background() and s.provider is None
        assert real(cid) is None, "neither CLI is left behind"
    asyncio.run(go())


def test_a_chat_taken_back_keeps_its_background_work(monkeypatch, config_kept):
    """22 Dec 2026: a render's wait was forgotten at each daemon update, and the
    chat was closed as idle on top of it half an hour later."""
    async def go():
        srv, cwd = server()
        ids = [(await srv.h_chat_create(None, {"cwd": cwd, "title": t}))["id"] for t in ("kept", "gone")]
        task = {"id": "t1", "kind": "local_bash", "label": "wait", "since": time.time()}
        for cid in ids:
            srv.db.mark_chat(cid, bg=json.dumps([task]))
        monkeypatch.setattr(held, "enabled", lambda: True)
        monkeypatch.setattr(held, "live_keys", lambda: ids[:1])
        monkeypatch.setattr(held, "read_state", lambda k: {"in_turn": False})
        db = DB(DB_PATH)                             # as the restarted daemon opens it
        assert [db.get_chat(c)["bg"] for c in ids] == [[task], []]
        s = srv.sessions.get(ids[0])
        told: list = []

        class Provider:
            def restore_tasks(self, tasks):
                told.append(tasks)

            async def attach(self, in_turn, turn_id=None):
                if len(told) > 1:
                    raise RuntimeError("no answer")
        s.provider = Provider()
        await s.attach({"in_turn": False})
        assert told == [[task]] and s.has_background()
        with pytest.raises(RuntimeError):
            await s.attach({"in_turn": False})
        assert not s.has_background() and srv.db.get_chat(ids[0])["bg"] == []
    asyncio.run(go())
