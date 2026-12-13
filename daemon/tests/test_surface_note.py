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
