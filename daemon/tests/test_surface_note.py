"""The model is told whether the person writes from the phone or the web panel.

    uv run python -m pytest -q tests/test_surface_note.py

The system prompt used to say the person was always on their phone. Guarded:

  * a message from the phone app (the client that registers for pushes) is
    stored with `via: phone`, one from a browser with `via: web`;
  * the first turn opens with a one-line note naming the surface, and the
    note comes again only when the person moves to the other one;
  * notes from other agents and one-off `cli` devices carry no surface.
"""
import asyncio
from types import SimpleNamespace

from divan.session import SURFACES

from test_agent_notes import host, users  # noqa: F401  (fixture)

PHONE = SimpleNamespace(id="phone", name="iPhone", push_token="ExponentPushToken[x]")
WEB = SimpleNamespace(id="web", name="me at panel", push_token=None)
CLI = SimpleNamespace(id="cli", name="cli", push_token=None)


def test_the_note_comes_first_and_again_only_on_a_move(host):
    async def go():
        cid = host.db.create_chat(cwd="/tmp", title="Mine")["id"]
        other = host.db.create_chat(cwd="/tmp", title="Planner")["id"]
        for dev, text, extra in ((PHONE, "one", {}), (PHONE, "two", {}), (WEB, "three", {}),
                                 (None, "note", {"from_chat": other}), (CLI, "script", {}),
                                 (PHONE, "four", {})):
            await host.h_chat_send(dev, {"chat_id": cid, "text": text, **extra})
            await host.sessions.get(cid).running
        assert host.providers[cid].calls == [
            f"[{SURFACES['phone']}]\n\none", "two", f"[{SURFACES['web']}]\n\nthree",
            "note", "script", f"[{SURFACES['phone']}]\n\nfour"]
        assert [m.get("via") for m in reversed(users(host, cid))] == [
            "phone", "phone", "web", None, None, "phone"]
    asyncio.run(go())
