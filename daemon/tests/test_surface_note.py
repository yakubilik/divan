"""The model is told whether the person writes from the phone or the web panel.

    uv run python -m pytest -q tests/test_surface_note.py

The system prompt used to say the person was always on their phone. Guarded:

  * a message from the phone app (it names itself at `hello`, with or without
    push permission) is stored with `via: phone`, one from a browser with
    `via: web`; notes from other agents and one-off `cli` devices carry none;
  * a turn opens with a one-line note naming its own message's surface when
    the provider has not been told it yet, so a queued message is labelled by
    where it was typed, not by whatever arrived after it;
  * a provider that never received the note, or a new one, is told again.
"""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from divan import preamble
from divan.config import Device
from divan.providers.base import TurnResult
from divan.server import Conn
from divan.session import SURFACES, ChatSession

from test_agent_notes import Provider, host, users  # noqa: F401  (fixture)

APP = SimpleNamespace(id="phone", name="iPhone", app=True, push_token=None)
WEB = SimpleNamespace(id="web", name="me at panel", push_token=None)
CLI = SimpleNamespace(id="cli", name="cli", push_token=None)
PHONE, BROWSER = f"[{SURFACES['phone']}]\n\n", f"[{SURFACES['web']}]\n\n"


class Delivered(Provider):
    """Acknowledges the prompt the way the real providers do."""

    async def run(self, prompt, attachments=None):
        self.submitted_delivery_id = self.delivery_id
        return await super().run(prompt, attachments)


def test_each_turn_names_its_own_surface_once(host, monkeypatch):
    monkeypatch.setattr(ChatSession, "_build_provider",
                        lambda self, chat: host.providers.setdefault(chat["id"], Delivered()))

    async def send(cid, dev, text, **extra):
        return await host.h_chat_send(dev, {"chat_id": cid, "text": text, **extra})

    async def go():
        cid = host.db.create_chat(cwd="/tmp", title="Mine")["id"]
        other = host.db.create_chat(cwd="/tmp", title="Planner")["id"]
        await send(cid, APP, "one")
        await host.sessions.get(cid).running
        # Held open, so the next two queue: the phone message runs first and
        # must not be labelled by the web one typed after it.
        gate = asyncio.Event()
        p = host.providers[cid]
        p.gates.append(gate)
        await send(cid, APP, "two")
        await send(cid, APP, "three")
        await send(cid, WEB, "four")
        await send(cid, None, "note", from_chat=other)
        await send(cid, CLI, "script")
        gate.set()
        await host.sessions.get(cid).running
        assert p.calls == [f"{PHONE}one", "two", "three", f"{BROWSER}four", "note", "script"]
        assert [m.get("via") for m in reversed(users(host, cid))] == [
            "phone", "phone", "phone", "web", None, None]
        # A provider started afresh has not heard it.
        host.providers.clear()
        await host.sessions.get(cid)._swap_provider(host.db.get_chat(cid))
        await send(cid, WEB, "five")
        await host.sessions.get(cid).running
        assert host.providers[cid].calls == [f"{BROWSER}five"]
    asyncio.run(go())


def test_a_note_the_provider_never_took_is_given_again(host):
    async def go():
        cid = host.db.create_chat(cwd="/tmp", title="Mine")["id"]
        # The stand-in provider never acknowledges a submission.
        for text in ("one", "two"):
            await host.h_chat_send(WEB, {"chat_id": cid, "text": text})
            await host.sessions.get(cid).running
        assert host.providers[cid].calls == [f"{BROWSER}one", f"{BROWSER}two"]
    asyncio.run(go())


def test_a_turn_moved_to_another_sign_in_keeps_its_note(host, monkeypatch):
    """1 Jan 2027: a refused sign-in cost the first message its note."""
    monkeypatch.setattr("divan.session.AUTH_RETRY_DELAY_S", 0)

    class Refusing(Delivered):
        async def run(self, prompt, attachments=None):
            done = await super().run(prompt, attachments)
            return done if len(self.calls) > 3 else TurnResult(None, None, None, None, None, True, "no", auth_failed=True)
    monkeypatch.setattr(ChatSession, "_build_provider",
                        lambda self, chat: host.providers.setdefault(chat["id"], Refusing()))

    async def go():
        cid = host.db.create_chat(cwd="/tmp", title="Mine")["id"]
        session = host.sessions.get(cid)
        session.live_account = AsyncMock(return_value="other")
        session._rebind = AsyncMock(side_effect=lambda chat, *_: chat)
        await host.h_chat_send(APP, {"chat_id": cid, "text": "one"})
        await session.running
        assert host.providers[cid].calls == [f"{PHONE}one"] * 4
    asyncio.run(go())


def test_script_hello_does_not_mark_shared_peer_device_as_phone(host, monkeypatch):
    """A helper script sharing a peer gateway credential passes `device_name`
    at `hello`. That must neither poison `dev.app` nor label browsers using the
    same credential as phones, and an already-poisoned device must self-heal
    when a browser greets without `device_name`."""
    monkeypatch.setattr(ChatSession, "_build_provider",
                        lambda self, chat: host.providers.setdefault(chat["id"], Delivered()))
    host.conns = {}
    host.send_to = AsyncMock()
    host.cfg.save = lambda: None
    host.learn_transcription = AsyncMock(return_value=False)
    host.host_info_async = AsyncMock(return_value={})
    host.catalog_async = AsyncMock(return_value={})

    async def rpc(ws, dev, typ, data):
        await host._dispatch(ws, dev, {"id": 1, "type": typ, "data": data})
        reply = host.send_to.await_args.args[1]
        assert reply["type"] == "ok", reply
        return reply["data"]

    async def go():
        cid = host.db.create_chat(cwd="/tmp", title="Mine")["id"]
        peer = Device(id="peer", name="Peer panel", token_hash="h", created_at=0)
        ws_script, ws_web, ws_cli = object(), object(), object()
        for ws in (ws_script, ws_web, ws_cli):
            host.conns[ws] = Conn(None, "127.0.0.1")

        # 1. A peer script greets with a non-iPhone device_name; a browser on
        #    the same peer credential still registers as web.
        await rpc(ws_script, peer, "hello", {"device_name": "Peer helper"})
        assert peer.app is False
        await rpc(ws_web, peer, "hello", {})
        await rpc(ws_web, peer, "chat.send", {"chat_id": cid, "text": "from panel"})
        await host.sessions.get(cid).running

        # 2. A concurrent script greeting as "cli" on the same peer device
        #    neither strips the open browser socket's surface nor labels its
        #    own send as phone or web.
        await rpc(ws_cli, peer, "hello", {"device_name": "cli"})
        await rpc(ws_web, peer, "chat.send", {"chat_id": cid, "text": "still panel"})
        await host.sessions.get(cid).running
        await rpc(ws_cli, peer, "chat.send", {"chat_id": cid, "text": "from script"})
        await host.sessions.get(cid).running

        # 3. A device already poisoned with `app = True` (no push/VoIP token)
        #    self-heals when a browser greets with an empty `hello`.
        poisoned = Device(id="old-peer", name="Peer helper", token_hash="h", created_at=0, app=True)
        ws_healed = object()
        host.conns[ws_healed] = Conn(None, "127.0.0.1")
        await rpc(ws_healed, poisoned, "hello", {})
        assert poisoned.app is False
        await rpc(ws_healed, poisoned, "chat.send", {"chat_id": cid, "text": "after heal"})
        await host.sessions.get(cid).running

        # 4. The phone app without push permission still marks itself as phone.
        iphone = Device(id="iphone", name="iPhone", token_hash="h", created_at=0)
        ws_phone = object()
        host.conns[ws_phone] = Conn(None, "127.0.0.1")
        await rpc(ws_phone, iphone, "hello", {"device_name": "iPhone", "lang": "en"})
        assert iphone.app is True
        await rpc(ws_phone, iphone, "chat.send", {"chat_id": cid, "text": "from iphone"})
        await host.sessions.get(cid).running

        assert host.providers[cid].calls == [
            f"{BROWSER}from panel",
            "still panel",
            "from script",
            "after heal",
            f"{PHONE}from iphone",
        ]
        assert [m.get("via") for m in reversed(users(host, cid))] == [
            "web", "web", None, "web", "phone"]
    asyncio.run(go())


def test_house_style_does_not_assume_the_person_is_always_on_a_phone():
    style = " ".join(preamble.house_style().split())
    assert "The person reads on a phone" not in style
