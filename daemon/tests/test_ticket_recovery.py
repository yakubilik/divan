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


def test_failed_recovery_retries_in_chat_order_without_blocking_other_chats(rig, monkeypatch):
    from pathlib import Path
    from divan.db import DB

    async def run():
        host = rig[0]()
        first, other = chat(host), chat(host)
        host.db.append_event(first, "message.user", {
            "text": "Earlier dummy", "client_id": "earlier", "queued": True, "held": True})
        providers = {cid: rig[1].setdefault(cid, Provider()) for cid in (first, other)}
        async def fail_recovery(cid):
            raise RuntimeError("Dummy holder is not confirmed stopped")
        host.attach_held = AsyncMock(side_effect=fail_recovery)
        notices = [{"id": nid, "chat": cid, "ticket": nid, "kind": "done"}
                   for nid, cid in [(17, first), (18, first), (19, other)]]
        monkeypatch.setattr(server.ustabasimod, "followed", lambda after: (
            [notice for notice in notices if notice["id"] > after], 20))
        monkeypatch.setattr(server.ustabasimod, "follow_message", lambda notice: f"Notice {notice['id']}")
        cursor = await host._follow_pass(0)
        await host.sessions.get(other).running
        assert cursor == 16
        assert providers[first].calls == []
        assert [call[0] for call in providers[other].calls] == ["Notice 19"]
        assert host.attach_held.await_count == 1
        assert await host._follow_pass(cursor) == cursor
        assert [call[0] for call in providers[other].calls] == ["Notice 19"]
        # Recovery succeeds after a process restart. The later delivered
        # notice is deduplicated by its durable message identity.
        database = Path(host.db._c.execute("PRAGMA database_list").fetchone()[2])
        restarted = rig[0](DB(database))
        assert await restarted._follow_pass(cursor) == 20
        await restarted.sessions.get(first).running
        assert [call[0] for call in providers[first].calls] == ["Earlier dummy", "Notice 17", "Notice 18"]
        assert [call[0] for call in providers[other].calls] == ["Notice 19"]
    asyncio.run(run())


def test_originless_receipt_failure_retries_without_duplicate_delivery(rig, tmp_path, monkeypatch):
    async def run():
        host = rig[0]()
        first, other = chat(host), chat(host)
        providers = {cid: rig[1].setdefault(cid, Provider()) for cid in (first, other)}
        host._notice_state = {"sent": {}, "chats": {}}
        host.NOTICE_STATE = tmp_path / "notices.json"
        host._queue_chat = AsyncMock(side_effect=lambda ticket, *_: other if ticket == 19 else first)
        notices = [{"id": nid, "chat": None, "ticket": nid, "kind": "done", "title": "Dummy", "repo": ""}
                   for nid in (17, 18, 19)]
        monkeypatch.setattr(server.ustabasimod, "followed", lambda after: (
            [notice for notice in notices if notice["id"] > after], 19))
        monkeypatch.setattr(server.ustabasimod, "notice_message", lambda notice, _: f"Notice {notice['id']}")
        monkeypatch.setattr(server.ustabasimod, "owner_language", lambda: "en")
        save = host._notice_sent
        failed = False
        def fail_receipt(nid, cid):
            nonlocal failed
            if not failed:
                failed = True
                raise OSError("Dummy receipt write failed after admission")
            save(nid, cid)
        host._notice_sent = fail_receipt
        cursor = await host._follow_pass(0)
        await asyncio.gather(*(host.sessions.get(cid).running for cid in (first, other)))
        assert cursor == 16
        assert [call[0] for call in providers[first].calls] == ["Notice 17"]
        assert [call[0] for call in providers[other].calls] == ["Notice 19"]
        assert await host._follow_pass(cursor) == 19
        await host.sessions.get(first).running
        assert [call[0] for call in providers[first].calls] == ["Notice 17", "Notice 18"]
        assert [call[0] for call in providers[other].calls] == ["Notice 19"]
        assert set(host._notices()["sent"]) == {"17", "18", "19"}
    asyncio.run(run())


def test_follow_cursor_never_skips_a_notice_created_after_read(monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    class Queue:
        def execute(self, query, *args):
            if query.startswith("PRAGMA"):
                return [(0, "ask")]
            if "MAX(id)" in query:
                # A writer creates the next notice after the rows were read.
                return SimpleNamespace(fetchone=lambda: (11,))
            return SimpleNamespace(fetchall=lambda: [{
                "id": 10, "ticket_id": 1, "kind": "done", "text": "Dummy",
                "title": "Dummy", "card": "{}", "repo": "", "ask": ""}])
    monkeypatch.setattr(server.ustabasimod, "available", lambda: True)
    monkeypatch.setattr(server.ustabasimod, "_connect", lambda: nullcontext(Queue()))
    notices, cursor = server.ustabasimod.followed(9)
    assert [notice["id"] for notice in notices] == [10]
    assert cursor == 10
