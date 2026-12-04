"""Stop remains authoritative while a queued turn waits for admission."""
import asyncio

import pytest

from test_delivery_review import Provider, chat, rig, send


def test_stop_during_queue_transition(rig):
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
            go_next.set()
            while not s.lock._waiters:
                await asyncio.sleep(.001)
            stop=asyncio.create_task(s.interrupt())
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
