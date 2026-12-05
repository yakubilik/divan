"""Queue presentation follows durable row identity, including legacy sends."""
import asyncio
from pathlib import Path

from divan.db import DB
from test_delivery_review import Provider, chat, rig, until  # noqa: F401


def users(events):
    return {e['seq']: e['data'] for e in events if e['event'] == 'message.user'}


def test_two_queued_messages_live_reconnect_and_cold_history(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        session = host.sessions.get(cid)
        provider = rig[1].setdefault(cid, Provider())
        gates = [asyncio.Event() for _ in range(3)]
        provider.gates = list(gates)
        await session.send('First dummy', None)
        await until(lambda: len(provider.calls) == 1)
        arrival = next(c.args[0] for c in host.broadcast.call_args_list if c.args[0]['event'] == 'message.user')
        assert not arrival['data'].get('queued')
        await session.send('Second dummy', None)
        await session.send('Third dummy', None)
        rows = users(host.db.events(cid))
        first, second, third = rows
        assert [d['delivery_state'] for d in rows.values()] == ['running', 'pending', 'pending']
        # No client IDs: these are ordinary sends and ticket notices alike.
        assert all('client_id' not in d for d in rows.values())
        cursor = host.db.events(cid)[-1]['seq']
        host.broadcast.reset_mock()
        gates[0].set()
        await until(lambda: len(provider.calls) == 2)
        live = [c.args[0] for c in host.broadcast.call_args_list]
        finish = next(e for e in live if e['event'] == 'turn.done')
        assert finish['data']['deliveries'] == [{'seq': first, 'state': 'done'}]
        dispatch = next(e for e in live if e['event'] == 'message.delivery')
        assert dispatch['data']['deliveries'] == [{'seq': second, 'state': 'running'}]
        assert dispatch in host.db.events(cid, since_seq=cursor)
        assert [d['queued'] for d in users(host.db.events(cid)).values()] == [False, False, True]
        gates[1].set()
        await until(lambda: len(provider.calls) == 3)
        gates[2].set()
        await session.running
        # All public history paths return current state, including a tiny old page.
        for query in ({}, {'since_seq': cursor}, {'before_seq': second + 1, 'limit': 1}):
            snapshot = await host.h_chat_get(None, {'chat_id': cid, **query})
            assert all(not d['queued'] and d['delivery_state'] == 'done'
                       for d in users(snapshot['events']).values())
            assert all(row['state'] == 'done' for e in snapshot['events']
                       for row in e['data'].get('deliveries', []))
        assert [call[0] for call in provider.calls] == ['First dummy', 'Second dummy', 'Third dummy']
    asyncio.run(go())


def test_held_release_failure_and_cancel_are_targeted_and_durable(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        session = host.sessions.get(cid)
        await session.hold('Held dummy', None)
        seq = next(iter(users(host.db.events(cid))))
        assert users(host.db.events(cid))[seq]['delivery_state'] == 'held'
        provider = rig[1].setdefault(cid, Provider())
        gate = asyncio.Event()
        provider.gates = [gate]
        await session.release('Held dummy', None, seq)
        await until(lambda: len(provider.calls) == 1)
        await session.send('Queued dummy', None)
        queued = max(users(host.db.events(cid)))
        await session.interrupt()
        cancelled = host.db.events(cid)[-1]
        assert cancelled['data']['deliveries'] == [
            {'seq': seq, 'state': 'cancelled'}, {'seq': queued, 'state': 'cancelled'}]
        gate.set()
        await session.running
        assert all(not d['queued'] for d in users(host.db.events(cid)).values())
        await session.hold('Rejected dummy', None)
        failed = max(users(host.db.events(cid)))
        async def reject(*args, **kwargs):
            raise RuntimeError('Dummy preparation failure')
        session._prepare = reject
        try:
            await session.release('Rejected dummy', None, failed)
        except Exception:
            pass
        assert users(host.db.events(cid))[failed]['delivery_state'] == 'failed'
        assert any(e['event'] == 'message.delivery' and e['data']['deliveries'] == [
            {'seq': failed, 'state': 'failed'}] for e in host.db.events(cid))
    asyncio.run(go())


def test_legacy_completed_and_unknown_rows_are_never_currently_queued(rig):
    host = rig[0]()
    cid = chat(host)
    host.db.append_event(cid, 'message.user', {'text': 'First dummy'})
    host.db.append_event(cid, 'message.user', {'text': 'Second dummy', 'queued': True})
    host.db.append_event(cid, 'turn.done', {})
    host.db.append_event(cid, 'turn.done', {})
    with host.db._c:
        host.db._c.execute('DELETE FROM deliveries')
        host.db._c.execute("DELETE FROM meta WHERE key='deliveries_migrated'")
    restarted = rig[0](DB(Path(host.db._c.execute('PRAGMA database_list').fetchone()[2])))
    assert all(not d['queued'] and d['delivery_state'] == 'done'
               for d in users(restarted.db.events(cid)).values())
    with restarted.db._c:
        restarted.db._c.execute('DELETE FROM deliveries')
    assert all(not d['queued'] and d['delivery_state'] == 'unknown'
               for d in users(restarted.db.events(cid)).values())
