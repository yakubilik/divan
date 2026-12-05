"""Stop remains authoritative while a queued turn waits for admission."""
import asyncio

import pytest

from test_delivery_review import Provider, chat, rig, send


@pytest.mark.parametrize("stop_first", [False, True])
def test_stop_during_queue_transition(rig, stop_first):
    async def exercise():
        host = rig[0]()
        cid = chat(host)
        s = host.sessions.get(cid)
        provider = rig[1][cid] = Provider()
        gate = asyncio.Event()
        provider.gates.append(gate)
        turn=s._turn
        at_end, go_next = asyncio.Event(), asyncio.Event()
        async def boundary(text, attachments, continuation):
            await turn(text,attachments,continuation)
            if text=='First dummy':
                at_end.set()
                await go_next.wait()
        s._turn=boundary
        await send(host, cid, 'First dummy', 'one')
        while not provider.calls:
            await asyncio.sleep(.001)
        await send(host,cid,'Second dummy','two')
        original = s._prepare
        preparing, finish_prepare = asyncio.Event(), asyncio.Event()
        async def pause_prepare(text, attachments):
            if text == 'Second dummy':
                preparing.set()
                await finish_prepare.wait()
            return await original(text, attachments)
        s._prepare=pause_prepare
        gate.set()
        await at_end.wait()
        async with s.lock:
            if stop_first:
                stop = asyncio.create_task(s.interrupt())
                while not s._stopped.is_set():
                    await asyncio.sleep(.001)
            go_next.set()
            while len(s.lock._waiters or ()) < (2 if stop_first else 1):
                await asyncio.sleep(.001)
            if not stop_first:
                stop = asyncio.create_task(s.interrupt())
                while not s._stopped.is_set():
                    await asyncio.sleep(.001)
        await stop
        stopped_state=host.db.delivery(cid, 'two')['state']
        finish_prepare.set()
        await s.running
        final=host.db.delivery(cid, 'two')['state']
        calls=[c[0] for c in provider.calls]
        print("Stop during queued turn:",stopped_state,"->",final, "provider:",calls)
        assert stopped_state == final == 'cancelled'
        assert calls == ['First dummy']
        assert host.db.get_chat(cid)['status'] == 'idle'
    asyncio.run(asyncio.wait_for(exercise(),4))


@pytest.mark.parametrize("state", ["pending", "running", "held", "failed", "done"])
def test_cancelled_delivery_cannot_be_reopened(rig, state):
    host = rig[0]()
    cid = chat(host)
    event = host.db.append_event(cid, "message.user", {"text": "Dummy", "client_id": "one", "queued": True})
    host.db.cancel_deliveries(cid)
    assert host.db.delivery_state(event["seq"], state, "dummy-turn") is None
    row = host.db.delivery(cid, "one")
    assert row["state"] == "cancelled" and row["attempts"] == 0


def test_stop_before_quota_wait_does_not_create_a_new_wake(rig):
    import time

    async def run():
        host = rig[0]()
        cid = chat(host)
        session = host.sessions.get(cid)
        await session.interrupt()
        assert await asyncio.wait_for(session._wait_for_reset(time.time() + 3600, False), .1) is False
        assert session._wake is None
        assert not host.db.tail_events(cid, ("pool.waiting",))
    asyncio.run(run())


def test_stop_during_last_quota_recheck_does_not_rebind(rig, monkeypatch):
    from unittest.mock import AsyncMock
    from divan import session as sessions
    from divan.pool import Wait

    async def run():
        host = rig[0]()
        cid = chat(host)
        session = host.sessions.get(cid)
        before = host.db.get_chat(cid)
        monkeypatch.setattr(sessions, "MAX_WAITS", 1)
        session._wait_for_reset = AsyncMock(return_value=True)
        async def choose(_):
            await session.interrupt()
            return "different-dummy-account"
        session.pool_pick = choose
        result = await session._settle(before, Wait(0, False), "limit")
        assert result is None
        assert host.db.get_chat(cid)["account_id"] == before["account_id"]
        assert not host.db.tail_events(cid, ("account.switched",))
    asyncio.run(run())


def test_stop_wins_an_early_quota_recheck_before_it_can_choose(rig):
    import time
    from unittest.mock import AsyncMock
    from divan.pool import Wait

    async def run():
        host = rig[0]()
        cid = chat(host)
        session = host.sessions.get(cid)
        await session.interrupt()
        # The account-refresh branch may skip _wait_for_reset for an early
        # recheck. Stop must win before that path asks the pool again, too.
        session._pool_recheck = True
        session.pool_pick = AsyncMock(return_value="different-dummy-account")
        assert await session._settle(host.db.get_chat(cid), Wait(time.time() + 3600, False), "limit") is None
        session.pool_pick.assert_not_awaited()
    asyncio.run(run())


def test_stop_during_rebind_broadcast_cannot_return_a_runnable_chat(rig):
    async def run():
        host = rig[0]()
        cid = chat(host)
        session = host.sessions.get(cid)
        async def broadcast(event):
            if event["event"] == "account.switched":
                await session.interrupt()
        session.broadcast = broadcast
        assert await session._settle(host.db.get_chat(cid), "different-dummy-account", "limit") is None
    asyncio.run(run())
