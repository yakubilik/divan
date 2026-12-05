"""Ticket notifications obey the same recovery boundary as phone messages."""
import asyncio
from unittest.mock import AsyncMock

from divan import server
from test_delivery_review import Provider, chat, rig


def test_origin_notification_waits_for_recovery_and_deduplicates(rig, monkeypatch):
    async def run():
        host = rig[0]()
        cid = chat(host)
        host.db.append_event(cid, "message.user", {
            "text": "Earlier dummy", "client_id": "earlier", "queued": True, "held": True})
        provider = rig[1][cid] = Provider()
        entered, release = asyncio.Event(), asyncio.Event()
        async def attach(chat_id):
            assert chat_id == cid
            entered.set()
            await release.wait()
            return []
        host.attach_held = AsyncMock(side_effect=attach)
        notice = {"id": 17, "chat": cid, "ticket": 3, "kind": "done"}
        monkeypatch.setattr(server.ustabasimod, "followed", lambda _: ([notice], 17))
        monkeypatch.setattr(server.ustabasimod, "follow_message", lambda _: "Ticket dummy")
        task = asyncio.create_task(host._follow_pass(0))
        try:
            await asyncio.wait_for(entered.wait(), .3)
            assert not provider.calls and not task.done()
        finally:
            release.set()
            await task
            if host.sessions.get(cid).running:
                await host.sessions.get(cid).running
        assert [call[0] for call in provider.calls] == ["Earlier dummy", "Ticket dummy"]
        await host._follow_pass(0)
        assert [call[0] for call in provider.calls] == ["Earlier dummy", "Ticket dummy"]
    asyncio.run(run())
