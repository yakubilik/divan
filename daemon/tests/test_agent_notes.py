"""A message one agent sends into another agent's chat is a note, not the person.

    uv run python -m pytest -q tests/test_agent_notes.py

Agents wrote to each other with a plain `chat.send`, so the note was stored as
the person's own message and the turn it started ended with a push. Guarded:

  * `divan chat send --to X --from-chat Y` stores the message with the sender
    mark and starts a turn, and no push is sent at its end, even when the
    device that carried it takes pushes;
  * an unmarked send from the person's phone is still pushed;
  * a phone message answered quickly is not pushed later by a note's turn;
  * a note queued behind the person's turn does not take the person's push.
"""
import asyncio
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from divan import __main__ as cli, held, session as sessionmod
from divan.config import Config
from divan.db import DB
from divan.errors import Err
from divan.providers.base import TurnResult
from divan.server import Server
from divan.session import ChatSession, SessionManager


async def nothing(*args, **kwargs):
    pass


class Provider:
    def __init__(self):
        self.calls = []
        self.gates = []

    async def run(self, prompt, attachments=None):
        self.calls.append(prompt)
        if self.gates:
            await self.gates.pop(0).wait()
        return TurnResult(None, None, {}, 1, 1)

    async def run_continuation(self):
        return await self.run(None)

    async def steer(self, prompt, attachments=None):
        return False

    def has_pending(self):
        return False

    interrupt = nothing
    close = nothing
    attach = nothing


@pytest.fixture
def host(tmp_path, monkeypatch):
    monkeypatch.setenv(held.ENV_DIR, str(tmp_path / "held"))
    monkeypatch.setattr(held, "enabled", lambda: False)
    monkeypatch.setattr(ChatSession, "_recap_now", Mock())
    monkeypatch.setattr(ChatSession, "_rename_if_due", Mock())
    monkeypatch.setattr(ChatSession, "_review_if_due", Mock())
    monkeypatch.setattr(ChatSession, "_build_recap", lambda *args, **kwargs: None)
    providers = {}
    monkeypatch.setattr(ChatSession, "_build_provider",
                        lambda self, chat: providers.setdefault(chat["id"], Provider()))
    # Every finished turn the person is owed is pushed, however quick.
    monkeypatch.setattr(sessionmod, "DONE_PUSH_AFTER_S", 0)
    h = object.__new__(Server)
    h.db = DB(tmp_path / "db.sqlite")
    h.cfg = Config()
    h.cfg.demo = True
    h.broadcast = AsyncMock()
    h.notify = AsyncMock()
    h.sessions = SessionManager(h.db, h.cfg, h.broadcast, h.notify)
    h._sent = {}
    h._send_locks = {}
    h._recovery = None
    h.draining = None
    h.attach_held = AsyncMock(return_value=[])
    h.providers = providers
    yield h
    h.db._c.close()


PHONE = SimpleNamespace(id="phone", push_token="ExponentPushToken[x]")


def pushes(h, cid):
    return [c for c in h.notify.await_args_list if c.args[0] == "done" and c.args[1].get("id") == cid]


def users(h, cid):
    return [e["data"] for e in h.db.tail_events(cid, ("message.user",))]


def test_cli_note_is_marked_starts_a_turn_and_is_not_pushed(host, monkeypatch):
    to = host.db.create_chat(cwd="/tmp", title="Builder")["id"]
    sender = host.db.create_chat(cwd="/tmp", title="Planner")["id"]
    asked = []

    async def protocol(cfg, typ, data):
        asked.append((typ, data))
        # The device that carries it takes pushes; the mark alone keeps it quiet.
        ack = await host.h_chat_send(PHONE, data)
        await host.sessions.get(data["chat_id"]).running
        return ack

    monkeypatch.setattr(cli, "_protocol", protocol)
    monkeypatch.setattr(cli, "setup_logging", lambda *a: None)
    monkeypatch.setattr(cli.Config, "load", classmethod(lambda cls: Config()))
    monkeypatch.delenv("DIVAN_CHAT_ID", raising=False)
    monkeypatch.setattr(sys, "argv", ["divan", "chat", "send", "--to", to, "--from-chat", sender,
                                      "Please", "review", "PR 12"])
    cli.main()
    assert asked == [("chat.send", {"chat_id": to, "text": "Please review PR 12", "from_chat": sender})]
    [msg] = users(host, to)
    assert msg["text"] == "Please review PR 12"
    assert msg["from_chat"] == sender and msg["from_name"] == "Planner"
    assert not msg.get("phone")
    assert host.providers[to].calls == ["Please review PR 12"]
    assert pushes(host, to) == []
    assert host.db.get_chat(to)["status"] == "idle"


def test_cli_reads_the_sender_from_the_chat_it_runs_in(host, monkeypatch):
    seen = []

    async def protocol(cfg, typ, data):
        seen.append(data)
        return {"accepted": True}

    monkeypatch.setattr(cli, "_protocol", protocol)
    monkeypatch.setattr(cli, "setup_logging", lambda *a: None)
    monkeypatch.setattr(cli.Config, "load", classmethod(lambda cls: Config()))
    monkeypatch.setenv("DIVAN_CHAT_ID", "here")
    monkeypatch.setattr(sys, "argv", ["divan", "chat", "send", "--to", "there", "hi"])
    cli.main()
    assert seen == [{"chat_id": "there", "text": "hi", "from_chat": "here"}]


def test_a_notice_the_daemon_writes_is_marked_as_its_own(host):
    """The ticket queue's notices are nobody's words (`agent_memory.collect`)."""
    async def go():
        cid = host.db.create_chat(cwd="/tmp", title="Ticket")["id"]
        for d in ({"text": "ticket #4 is done"}, {"text": "ticket #5 is blocked", "quiet": True}):
            await host.h_chat_send(None, {"chat_id": cid, **d})
            await host.sessions.get(cid).running
        return users(host, cid)
    told, quiet = sorted(asyncio.run(go()), key=lambda m: m["text"])
    assert told["notice"] is True and "quiet" not in told and "from_chat" not in told
    assert quiet["notice"] is True and quiet["quiet"] is True


def test_unmarked_phone_message_is_still_pushed(host):
    async def go():
        cid = host.db.create_chat(cwd="/tmp", title="Mine")["id"]
        await host.h_chat_send(PHONE, {"chat_id": cid, "text": "hello"})
        await host.sessions.get(cid).running
        [msg] = users(host, cid)
        assert msg.get("phone") is True and "from_chat" not in msg
        assert len(pushes(host, cid)) == 1
    asyncio.run(go())


def test_quick_answer_is_not_pushed_later_by_a_note(host, monkeypatch):
    async def go():
        cid = host.db.create_chat(cwd="/tmp", title="Mine")["id"]
        other = host.db.create_chat(cwd="/tmp", title="Planner")["id"]
        # The person's question is answered before a push is due.
        monkeypatch.setattr(sessionmod, "DONE_PUSH_AFTER_S", 3600)
        await host.h_chat_send(PHONE, {"chat_id": cid, "text": "hello"})
        await host.sessions.get(cid).running
        monkeypatch.setattr(sessionmod, "DONE_PUSH_AFTER_S", 0)
        await host.h_chat_send(None, {"chat_id": cid, "text": "note", "from_chat": other})
        await host.sessions.get(cid).running
        assert pushes(host, cid) == []
    asyncio.run(go())


def test_note_queued_behind_the_persons_turn_keeps_the_persons_push(host):
    async def go():
        cid = host.db.create_chat(cwd="/tmp", title="Mine")["id"]
        other = host.db.create_chat(cwd="/tmp", title="Planner")["id"]
        s = host.sessions.get(cid)
        gate = asyncio.Event()
        host.providers.setdefault(cid, Provider()).gates.append(gate)
        await host.h_chat_send(PHONE, {"chat_id": cid, "text": "hello"})
        ack = await host.h_chat_send(None, {"chat_id": cid, "text": "note", "from_chat": other})
        assert ack["queued"] is True
        gate.set()
        for _ in range(200):
            if s.running.done() and not s.queued:
                break
            await asyncio.sleep(0)
        await s.running
        assert len(pushes(host, cid)) == 1
    asyncio.run(go())


def test_unknown_or_own_sender_is_refused(host):
    async def go():
        cid = host.db.create_chat(cwd="/tmp", title="Mine")["id"]
        for bad, code in (("nope", "no_chat"), (cid, "same_chat")):
            with pytest.raises(Err) as e:
                await host.h_chat_send(None, {"chat_id": cid, "text": "x", "from_chat": bad})
            assert e.value.code == code
        assert users(host, cid) == []
    asyncio.run(go())


def test_preamble_says_how_to_message_another_agent():
    from divan import preamble
    from divan.providers.base import ProviderConfig
    pc = ProviderConfig(model="opus", effort=None, perm_mode="ask", cwd="/tmp", session_id=None)
    text = preamble.build(Config(), pc)
    assert "-m divan chat send --to CHAT_ID --from-chat $DIVAN_CHAT_ID" in text


def test_a_chat_a_script_opens_stays_out_of_the_list_until_the_person_writes(host, monkeypatch):
    monkeypatch.setattr(host, "_catalog_knowing", AsyncMock(return_value={
        "models": [{"id": "opus", "efforts": ["high"]}], "perm_modes": ["bypass"]}))
    monkeypatch.setattr(host, "_live_account", AsyncMock(return_value=None))
    monkeypatch.setattr(host, "_account", Mock(return_value=SimpleNamespace(id=None, home=None)))
    monkeypatch.setattr(host, "resume_interrupted", AsyncMock())
    monkeypatch.setattr(host, "_route_first", AsyncMock())
    host.policy = SimpleNamespace(cwd_error=lambda cwd: None, project_for=lambda cwd: None)
    host.cfg.demo = False
    script, panel = object(), object()
    host.conns = {script: SimpleNamespace(surface=""), panel: SimpleNamespace(surface="web")}
    mac = SimpleNamespace(id="mac", name="Other Mac", push_token=None, app=False)

    async def say(cid, ws):
        await host.h_chat_send(mac, {"chat_id": cid, "text": "hi"}, ws)
        await host.sessions.get(cid).running
        return host.db.get_chat(cid)["archived"]

    async def run():
        mine = await host.h_chat_create(mac, {"cwd": "/tmp"}, panel)
        assert await say(mine["id"], panel) == 0
        assert await say(mine["id"], script) == 0
        theirs = await host.h_chat_create(mac, {"cwd": "/tmp"}, script)
        assert theirs["archived"] and theirs["background"]
        assert await say(theirs["id"], script) == 1
        assert await say(theirs["id"], panel) == 0

    asyncio.run(run())
