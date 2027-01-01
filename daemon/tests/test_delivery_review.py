"""Durable chat handoff and cancellation, using only dummy in-memory providers."""
import asyncio
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from divan import held, session as sessionmod
from divan.config import Config
from divan.db import DB
from divan.errors import Err
from divan.providers.base import ProviderConfig, TurnResult
from divan.providers.claude import ClaudeProvider
from divan.providers.codex import CodexProvider
from divan.server import Server
from divan.session import ChatSession, SessionManager


build_recap = ChatSession._build_recap


async def nothing(*args, **kwargs):
    pass


class Provider:
    def __init__(self):
        self.calls = []
        self.gates = []
        self.results = []
        self.steered = []
        self.can_steer = False

    async def run(self, prompt, attachments=None):
        self.calls.append((prompt, attachments))
        if self.gates:
            await self.gates.pop(0).wait()
        return self.results.pop(0) if self.results else TurnResult(None, None, {}, 1, 1)

    async def run_continuation(self):
        return await self.run(None)

    async def steer(self, prompt, attachments=None):
        if self.can_steer:
            self.steered.append(prompt)
        return self.can_steer

    def has_pending(self):
        return False

    interrupt = nothing
    close = nothing
    attach = nothing

    def restore_tasks(self, tasks):
        pass


@pytest.fixture
def rig(tmp_path, monkeypatch):
    monkeypatch.setenv(held.ENV_DIR, str(tmp_path / 'held'))
    monkeypatch.setattr(held, 'enabled', lambda: False)
    monkeypatch.setattr(ChatSession, '_recap_now', Mock())
    monkeypatch.setattr(ChatSession, '_rename_if_due', Mock())
    monkeypatch.setattr(ChatSession, '_review_if_due', Mock())
    monkeypatch.setattr(ChatSession, '_build_recap', lambda *args, **kwargs: None)
    providers = {}
    monkeypatch.setattr(ChatSession, '_build_provider', lambda self, chat: providers.setdefault(chat['id'], Provider()))
    opened = []

    def make(db=None):
        host = object.__new__(Server)
        host.db = db or DB(tmp_path / 'db.sqlite')
        opened.append(host.db)
        host.cfg = Config()
        host.cfg.demo = True
        host.broadcast = AsyncMock()
        host.sessions = SessionManager(host.db, host.cfg, host.broadcast, AsyncMock())
        host._sent = {}
        host._send_dispatches = {}
        host._dispatches = set()
        host._voicing = {}
        host._send_locks = {}
        host._recovery = None
        host.draining = None
        host.attach_held = AsyncMock(return_value=[])
        return host

    yield make, providers
    for db in opened:
        db._c.close()


def chat(host):
    return host.db.create_chat(cwd='/tmp', title='Dummy')['id']


async def send(host, cid, text='Dummy request', mid='dummy-id'):
    return await host.h_chat_send(None, {'chat_id': cid, 'text': text, 'client_id': mid})


async def until(check):
    for _ in range(100):
        if check():
            return
        await asyncio.sleep(0)
    raise AssertionError('Dummy task did not reach its checkpoint')


@pytest.fixture
def recording(tmp_path, monkeypatch):
    root = tmp_path / 'uploads'
    monkeypatch.setattr('divan.server.UPLOAD_DIR', root)
    monkeypatch.setattr('divan.server.peaks', lambda path: [12, 45])

    def note(cid, name='one', caption=''):
        path = root / cid / (name + '.m4a')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'dummy audio')
        return {'chat_id': cid, 'text': caption or 'Voice message', 'client_id': name,
                'attachments': [{'kind': 'audio', 'path': str(path), 'name': path.name,
                                 'transcribing': True, 'use_transcript': not caption}]}
    return note


def test_voice_receipt_precedes_decoding_and_followups_keep_their_order(rig, recording, monkeypatch):
    async def go():
        host = rig[0]()
        cid = chat(host)
        entered, finish = asyncio.Event(), asyncio.Event()
        async def hear(path):
            entered.set()
            await finish.wait()
            return {'text': 'heard ' + path.stem}
        listen = AsyncMock(side_effect=hear)
        monkeypatch.setattr('divan.server.transcribe', listen)
        request = recording(cid)
        answer = await asyncio.wait_for(host.h_chat_send(None, request), 1)
        await asyncio.wait_for(entered.wait(), 1)
        assert answer['accepted'] and cid not in rig[1]
        assert await host.h_chat_send(None, request) == answer
        first = host.db.delivery(cid, 'one')
        assert first['state'] == 'pending' and first['attachments'][0]['transcribing']
        await host.h_chat_send(None, recording(cid, 'two', 'typed caption'))
        await send(host, cid, 'follow up', 'third')
        assert len(host.db.deliveries(cid, ('pending',))) == 3
        finish.set()
        await host._voicing[cid]
        await host.sessions.get(cid).running
        assert listen.await_count == 2
        calls = rig[1][cid].calls
        assert [c[0] for c in calls] == ['heard one', 'typed caption', 'follow up']
        assert calls[1][1][0]['transcript'] == 'heard two'
        ready = host.db.delivery(cid, 'one')
        assert ready['state'] == 'done' and ready['text'] == 'heard one'
        assert ready['attachments'][0]['peaks'] == [12, 45]
        assert 'transcribing' not in ready['attachments'][0]
        patches = [e['data'] for e in host.db.events(cid, first['seq']) if e['event'] == 'message.transcribed']
        assert patches[0]['seq'] == first['seq'] and patches[0]['text'] == 'heard one'
        assert len(host.db.tail_events(cid, ('message.user',))) == 3
    asyncio.run(go())


def test_voice_steers_with_words_and_only_its_own_failure_is_terminal(rig, recording, monkeypatch):
    async def go():
        host = rig[0]()
        cid = chat(host)
        provider = rig[1].setdefault(cid, Provider())
        gate = asyncio.Event()
        provider.gates = [gate]
        provider.can_steer = True
        await send(host, cid, 'original', 'start')
        await until(lambda: len(provider.calls) == 1)
        monkeypatch.setattr('divan.server.transcribe', AsyncMock(return_value={'text': 'spoken addition'}))
        await host.h_chat_send(None, recording(cid))
        await host._voicing[cid]
        assert provider.steered == ['spoken addition']
        assert host.db.delivery(cid, 'one')['turn_id'] == host.db.delivery(cid, 'start')['turn_id']
        # A file that disappears after receipt must not end the active turn.
        bad = recording(cid, 'lost')
        await host.h_chat_send(None, bad)
        Path(bad['attachments'][0]['path']).unlink()
        await host._voicing[cid]
        assert host.db.delivery(cid, 'lost')['state'] == 'failed'
        assert host.db.delivery(cid, 'start')['state'] == host.db.delivery(cid, 'one')['state'] == 'running'
        gate.set()
        await host.sessions.get(cid).running
        assert host.db.delivery(cid, 'one')['state'] == 'done' and len(provider.calls) == 1
    asyncio.run(go())


def test_voice_restarts_from_its_receipt_and_finishes_without_speech(rig, recording, monkeypatch):
    async def go():
        host = rig[0]()
        cid = chat(host)
        request = recording(cid)
        wait = asyncio.Event()
        monkeypatch.setattr('divan.server.transcribe', lambda path: wait.wait())
        answer = await host.h_chat_send(None, request)
        job = host._voicing[cid]
        job.cancel()
        await asyncio.gather(job, return_exceptions=True)
        monkeypatch.setattr('divan.server.transcribe', AsyncMock(return_value=None))
        recovered = rig[0]()
        await recovered.resume_interrupted()
        assert await recovered.h_chat_send(None, request) == answer
        await recovered._voicing[cid]
        await recovered.sessions.get(cid).running
        assert [c[0] for c in rig[1][cid].calls] == ['Voice message']
        assert 'transcribing' not in recovered.db.delivery(cid, 'one')['attachments'][0]
    asyncio.run(go())


def test_held_voice_announces_transcription_when_maintenance_ends(rig, recording, monkeypatch):
    async def go():
        host = rig[0]()
        cid = chat(host)
        host.draining = {'reason': 'dummy'}
        async def hear(path):
            assert host.db.delivery(cid, 'one')['state'] == 'pending'
            return {'text': 'heard after maintenance'}
        monkeypatch.setattr('divan.server.transcribe', hear)
        assert (await host.h_chat_send(None, recording(cid)))['held']
        await send(host, cid, 'after voice', 'later')
        assert cid not in host._voicing
        host.draining = None
        await host.deliver_held()
        await host._voicing[cid]
        await host.sessions.get(cid).running
        assert [c[0] for c in rig[1][cid].calls] == ['heard after maintenance', 'after voice']
    asyncio.run(go())


def test_voice_stop_and_invalid_upload_never_run_a_turn(rig, recording, monkeypatch):
    async def go():
        host = rig[0]()
        cid = chat(host)
        entered, finish = asyncio.Event(), asyncio.Event()
        bad = recording(chat(host))
        bad['chat_id'] = cid
        with pytest.raises(Err, match='recording is unavailable'):
            await host.h_chat_send(None, bad)
        assert not host.db.events(cid)
        async def hear(path):
            entered.set()
            await finish.wait()
            return {'text': 'late'}
        monkeypatch.setattr('divan.server.transcribe', hear)
        await host.h_chat_send(None, recording(cid))
        await asyncio.wait_for(entered.wait(), 1)
        await host.h_chat_interrupt(None, {'chat_id': cid})
        assert host.db.delivery(cid, 'one')['state'] == 'cancelled'
        assert cid not in rig[1]
        await send(host, cid, 'after stop', 'later')
        assert cid not in host._voicing
        await host.sessions.get(cid).running
        assert [c[0] for c in rig[1][cid].calls] == ['after stop']
    asyncio.run(go())


def test_concurrent_first_message_claims_before_routing(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        entered, release = asyncio.Event(), asyncio.Event()
        async def route(*args):
            entered.set()
            await release.wait()
        host._route_first = AsyncMock(side_effect=route)
        first = asyncio.create_task(send(host, cid))
        await entered.wait()
        second = asyncio.create_task(send(host, cid))
        await asyncio.sleep(0)
        release.set()
        a, b = await asyncio.gather(first, second)
        await host.sessions.get(cid).running
        assert a == b
        assert host._route_first.await_count == 1
        assert len(rig[1][cid].calls) == 1
        assert len(host.db.tail_events(cid, ('message.user',))) == 1
    asyncio.run(go())


@pytest.mark.parametrize('restart', [False, True])
def test_unaccepted_phone_retry_keeps_its_identity_and_visible_bubble(rig, restart):
    async def go():
        host = rig[0]()
        cid = chat(host)
        mid = 'm-dummy-phone-manual-retry'
        session = host.sessions.get(cid)
        prepare = session._prepare
        session._prepare = AsyncMock(side_effect=RuntimeError('Dummy preparation failure'))
        with pytest.raises(Err) as failure:
            await send(host, cid, mid=mid)
        assert failure.value.code == 'delivery_failed'
        assert host.db.delivery(cid, mid) is None
        assert host.db.tail_events(cid, ('message.user',)) == []
        assert host.db.get_chat(cid)['status'] == 'idle'
        session._prepare = prepare
        if restart:
            host = rig[0](DB(Path(host.db._c.execute('PRAGMA database_list').fetchone()[2])))
            await host.resume_interrupted()
            assert rig[1] == {}
        await send(host, cid, 'Independent dummy', 'm-independent')
        await host.sessions.get(cid).running
        assert [c[0] for c in rig[1][cid].calls] == ['Independent dummy']
        ack = await send(host, cid, mid=mid)
        await host.sessions.get(cid).running
        assert await send(host, cid, mid=mid) == ack
        assert [c[0] for c in rig[1][cid].calls] == ['Independent dummy', 'Dummy request']
        assert len(host.db.tail_events(cid, ('message.user',))) == 2
    asyncio.run(go())


def test_admission_preserves_identical_history_and_live_provider_context(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        earlier = host.db.append_event(cid, 'message.user', {'text': 'Repeat dummy'})
        host.db.delivery_state(earlier['seq'], 'done')
        session = host.sessions.get(cid)
        session._build_recap = build_recap.__get__(session)
        await send(host, cid, 'Repeat dummy')
        await session.running
        assert rig[1][cid].calls[0][0].count('Repeat dummy') == 2
        assert host.db.get_chat(cid)['provider_session_id'] is None
        await send(host, cid, 'Next dummy', 'next')
        await session.running
        assert rig[1][cid].calls[1][0] == 'Next dummy'
    asyncio.run(go())


def test_failed_publication_rebuilds_recap_without_accepting_the_draft(rig, monkeypatch):
    async def go():
        host = rig[0]()
        cid = chat(host)
        session = host.sessions.get(cid)
        session._build_recap = build_recap.__get__(session)
        append = host.db.append_event
        def fail_publication(cid, kind, *args, **kwargs):
            if kind == 'message.user':
                raise OSError('Dummy message insert failure')
            return append(cid, kind, *args, **kwargs)
        monkeypatch.setattr(host.db, 'append_event', fail_publication)
        with pytest.raises(OSError):
            await send(host, cid, 'Unaccepted draft')
        assert host.db.delivery(cid, 'dummy-id') is None
        assert host.db.get_chat(cid)['status'] == 'idle'
        assert host.db.get_chat(cid)['title'] == 'Dummy'
        assert session._recap is None
        assert not rig[1][cid].calls
        monkeypatch.setattr(host.db, 'append_event', append)
        history = append(cid, 'message.user', {'text': 'New history'})
        host.db.delivery_state(history['seq'], 'done')
        await send(host, cid, 'Fresh intent', 'fresh')
        await session.running
        prompt = rig[1][cid].calls[0][0]
        assert 'New history' in prompt and 'Fresh intent' in prompt
        assert 'Unaccepted draft' not in prompt
        assert len(host.db.tail_events(cid, ('message.user',))) == 2
    asyncio.run(go())


@pytest.mark.parametrize('failure', ['broadcast', 'status', 'title'])
def test_admitted_message_starts_once_despite_optional_metadata_failure(rig, monkeypatch, failure):
    async def go():
        host = rig[0]()
        cid = host.db.create_chat(cwd='/tmp')['id']
        session = host.sessions.get(cid)
        failed = False
        if failure == 'broadcast':
            async def broadcast(event):
                nonlocal failed
                if event['event'] == 'message.user' and not failed:
                    failed = True
                    raise OSError('Dummy broadcast failure')
            session.broadcast = broadcast
        elif failure == 'status':
            status = session._set_status
            async def update_status(*args, **kwargs):
                nonlocal failed
                if not failed:
                    failed = True
                    raise OSError('Dummy status failure')
                return await status(*args, **kwargs)
            session._set_status = update_status
        else:
            update = host.db.update_chat
            def update_title(*args, **kwargs):
                nonlocal failed
                if 'title' in kwargs and not failed:
                    failed = True
                    raise OSError('Dummy title failure')
                return update(*args, **kwargs)
            monkeypatch.setattr(host.db, 'update_chat', update_title)
        ack = await send(host, cid, mid='m-admitted')
        await session.running
        assert failed and ack['accepted']
        assert await send(host, cid, mid='m-admitted') == ack
        restarted = rig[0](DB(Path(host.db._c.execute('PRAGMA database_list').fetchone()[2])))
        assert await send(restarted, cid, mid='m-admitted') == ack
        assert [c[0] for c in rig[1][cid].calls] == ['Dummy request']
        assert len(host.db.tail_events(cid, ('message.user',))) == 1
    asyncio.run(go())


def test_accepted_failed_preparation_requires_a_new_delivery_identity(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        host.db.append_event(cid, 'message.user', {'text': 'Accepted dummy', 'client_id': 'dummy-id'})
        session = host.sessions.get(cid)
        prepare = session._prepare
        session._prepare = AsyncMock(side_effect=RuntimeError('Dummy preparation failure'))
        with pytest.raises(Err) as failure:
            await send(host, cid)
        assert failure.value.code == 'delivery_failed'
        assert host.db.delivery(cid, 'dummy-id')['state'] == 'failed'
        session._prepare = prepare
        with pytest.raises(Err) as failure:
            await send(host, cid)
        assert failure.value.code == 'delivery_failed'
        assert (await send(host, cid, mid='manual-retry'))['accepted']
        await session.running
        assert len(rig[1][cid].calls) == 1
        assert len(host.db.tail_events(cid, ('message.user',))) == 2
    asyncio.run(go())


@pytest.mark.parametrize('mid', ['dummy-id', None])
@pytest.mark.parametrize('concurrent', [False, True])
def test_held_delivery_failure_survives_and_transfers_once(rig, mid, concurrent):
    async def go():
        host = rig[0]()
        cid = chat(host)
        host.draining = {'reason': 'dummy'}
        a = await send(host, cid, mid=mid)
        assert a['held']
        if mid:
            assert await send(host, cid, mid=mid) == a
        await send(host, cid, 'Second dummy', 'second')
        await send(host, cid, 'Third dummy', 'third')
        first_seq = host.db.deliveries(cid)[0]['seq']
        session = host.sessions.get(cid)
        prepare = session._prepare
        async def fail_first(text, attachments):
            if text == 'Dummy request':
                await asyncio.sleep(0)
                raise RuntimeError('Dummy preparation failure')
            return await prepare(text, attachments)
        session._prepare = AsyncMock(side_effect=fail_first)
        host.restart_requested = asyncio.Event()
        host._drain = None
        release = [host.h_daemon_restart_cancel(None, {})]
        if concurrent:
            release.append(host.deliver_held())
        await asyncio.gather(*release)
        assert host.draining is None and not host.restart_requested.is_set()
        assert host.db.deliveries() == []
        await session.running
        assert [m['seq'] for m in host.db.deliveries(cid, ('failed',))] == [first_seq]
        assert session._prepare.await_count == 3
        session._prepare = prepare
        await asyncio.gather(host.deliver_held(), host.deliver_held())
        assert [c[0] for c in rig[1][cid].calls] == ['Second dummy', 'Third dummy']
        if mid:
            with pytest.raises(Err) as failure:
                await send(host, cid, mid=mid)
            assert failure.value.code == 'delivery_failed'
        assert (await send(host, cid, mid='manual-retry'))['accepted']
        await session.running
        assert [c[0] for c in rig[1][cid].calls] == ['Second dummy', 'Third dummy', 'Dummy request']
        assert host.db.deliveries(cid, ('held', 'pending', 'running')) == []
        assert len(host.db.tail_events(cid, ('message.user',))) == 4
    asyncio.run(go())


def test_held_delivery_ambiguous_handoff_blocks_only_its_chat(rig, monkeypatch):
    async def go():
        host = rig[0]()
        cid, other = chat(host), chat(host)
        host.draining = {'reason': 'dummy'}
        await send(host, cid)
        await send(host, cid, 'Second dummy', 'second')
        await send(host, other, 'Independent dummy', 'independent')
        state = host.db.delivery_state
        first_seq = host.db.delivery(cid, 'dummy-id')['seq']
        def fail_claim(seq, status, *args):
            if seq == first_seq and status == 'running':
                raise OSError('Dummy ownership write failure')
            return state(seq, status, *args)
        monkeypatch.setattr(host.db, 'delivery_state', fail_claim)
        host.draining = None
        await asyncio.gather(host.deliver_held(), host.deliver_held())
        await host.sessions.get(other).running
        assert [m['text'] for m in host.db.deliveries(cid)] == ['Dummy request', 'Second dummy']
        assert rig[1][cid].calls == []
        assert [c[0] for c in rig[1][other].calls] == ['Independent dummy']
        monkeypatch.setattr(host.db, 'delivery_state', state)
        await asyncio.gather(host.deliver_held(), host.deliver_held())
        await host.sessions.get(cid).running
        assert [c[0] for c in rig[1][cid].calls] == ['Dummy request', 'Second dummy']
        assert host.db.deliveries(cid, ('held', 'pending', 'running')) == []
    asyncio.run(go())


def test_second_restart_keeps_transferred_queue_and_long_turn(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        host.draining = {'reason': 'dummy'}
        await send(host, cid, 'First dummy', 'first')
        await send(host, cid, 'Second dummy', 'second')
        provider = rig[1].setdefault(cid, Provider())
        provider.gates = [asyncio.Event()]
        host.draining = None
        await host.deliver_held()
        session = host.sessions.get(cid)
        await until(lambda: len(provider.calls) == 1)
        for i in range(450):
            host.db.append_event(cid, 'tool.result', {'id': f'dummy-{i}', 'output': 'ok'})
        await session.detach()
        restarted = rig[0](DB(Path(host.db._c.execute('PRAGMA database_list').fetchone()[2])))
        assert [m[0] for m in restarted.db.to_resume[0]['messages']] == ['First dummy', 'Second dummy']
        await restarted.resume_interrupted()
        await restarted.sessions.get(cid).running
        assert [c[0] for c in provider.calls] == ['First dummy', 'First dummy', 'Second dummy']
        assert len(restarted.db.tail_events(cid, ('message.user',))) == 2
    asyncio.run(go())


def test_completed_turn_does_not_consume_queued_delivery(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        provider = rig[1].setdefault(cid, Provider())
        first, second = asyncio.Event(), asyncio.Event()
        provider.gates = [first, second]
        await send(host, cid, 'First dummy', 'first')
        await until(lambda: len(provider.calls) == 1)
        await send(host, cid, 'Second dummy', 'second')
        first.set()
        await until(lambda: len(provider.calls) == 2)
        assert host.db.delivery(cid, 'first')['state'] == 'done'
        assert host.db.delivery(cid, 'second')['state'] == 'running'
        await host.sessions.get(cid).detach()
        restarted = rig[0](DB(Path(host.db._c.execute('PRAGMA database_list').fetchone()[2])))
        assert [m[0] for m in restarted.db.to_resume[0]['messages']] == ['Second dummy']
        await restarted.resume_interrupted()
        await restarted.sessions.get(cid).running
        assert [c[0] for c in provider.calls] == ['First dummy', 'Second dummy', 'Second dummy']
    asyncio.run(go())


def test_restart_deduplication_has_no_timeline_lookback(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        ack = await send(host, cid)
        await host.sessions.get(cid).running
        for i in range(220):
            event = host.db.append_event(cid, 'message.user', {'text': f'Dummy history {i}'})
            host.db.delivery_state(event['seq'], 'done')
        restarted = rig[0](DB(Path(host.db._c.execute('PRAGMA database_list').fetchone()[2])))
        assert await send(restarted, cid) == ack
        assert len(rig[1][cid].calls) == 1
        # The unique key also protects persistence outside the RPC cache.
        with pytest.raises(sqlite3.IntegrityError):
            restarted.db.append_event(cid, 'message.user', {'text': 'Duplicate', 'client_id': 'dummy-id'})
        assert len([e for e in restarted.db.events(cid) if e['data'].get('client_id') == 'dummy-id']) == 1
    asyncio.run(go())


def test_new_request_waits_for_startup_handoff(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        ev = host.db.append_event(cid, 'message.user', {'text': 'Old dummy', 'attachments': []})
        host.db.to_resume = host.db._plan_resumes([cid])
        entered, ready = asyncio.Event(), asyncio.Event()
        async def attach(*args):
            entered.set()
            await ready.wait()
            return []
        host.attach_held = AsyncMock(side_effect=attach)
        recovery = asyncio.create_task(host.resume_interrupted())
        await entered.wait()
        fresh = asyncio.create_task(send(host, cid, 'New dummy'))
        await asyncio.sleep(0)
        assert cid not in rig[1]
        ready.set()
        await asyncio.gather(recovery, fresh)
        await host.sessions.get(cid).running
        assert [c[0] for c in rig[1][cid].calls] == ['Old dummy', 'New dummy']
        assert host.db.deliveries(cid, ('pending', 'running')) == []
        assert ev['seq'] > 0
    asyncio.run(go())


def test_busy_recovery_reports_adopted_messages(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        provider = rig[1].setdefault(cid, Provider())
        gate = asyncio.Event()
        provider.gates = [gate]
        await send(host, cid)
        session = host.sessions.get(cid)
        ev = host.db.append_event(cid, 'message.user', {'text': 'Recovered dummy'})
        messages = [('Recovered dummy', [], ev['seq'])]
        assert await session.resume(messages) == 1
        assert await session.resume(messages) == 0
        gate.set()
        await session.running
        assert [c[0] for c in provider.calls] == ['Dummy request', 'Recovered dummy']
    asyncio.run(go())


@pytest.mark.parametrize('auth', [False, True])
def test_stop_wakes_retry_and_prevents_another_provider_call(rig, auth):
    async def go():
        host = rig[0]()
        cid = chat(host)
        provider = rig[1].setdefault(cid, Provider())
        provider.results = [TurnResult(None, None, None, None, None, True,
                                      'Dummy authentication failure' if auth else 'usage limit', auth_failed=auth)]
        session = host.sessions.get(cid)
        waiting = asyncio.Event()
        delay = session._retry_delay
        async def observed_delay(seconds):
            waiting.set()
            return await delay(60)
        session._retry_delay = observed_delay
        await send(host, cid)
        await waiting.wait()
        await session.interrupt()
        await asyncio.wait_for(session.running, 1)
        assert len(provider.calls) == 1
        assert host.db.get_chat(cid)['status'] == 'idle'
        assert host.db.delivery(cid, 'dummy-id')['state'] == 'cancelled'
        # Stop is scoped to the old turn; a fresh user request still works.
        await send(host, cid, 'After stop', 'after')
        await session.running
        assert len(provider.calls) == 2
    asyncio.run(go())


def test_steered_message_finishes_with_its_owning_turn(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        provider = rig[1].setdefault(cid, Provider())
        gate = asyncio.Event()
        provider.gates = [gate]
        provider.can_steer = True
        await send(host, cid)
        await until(lambda: len(provider.calls) == 1)
        ack = await send(host, cid, 'A dummy addition', 'addition')
        assert not ack['queued'] and provider.steered == ['A dummy addition']
        assert not host.db.delivery(cid, 'addition').get('queued')
        gate.set()
        await host.sessions.get(cid).running
        assert len(provider.calls) == 1
        assert host.db.delivery(cid, 'addition')['state'] == 'done'
    asyncio.run(go())


def test_multiple_approvals_keep_waiting_until_last_response(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        session = host.sessions.get(cid)
        session.running = asyncio.create_task(asyncio.Event().wait())    # the turn asking
        tasks = [asyncio.create_task(session._approval('Read', {'path': f'dummy-{i}'}, None)) for i in range(2)]
        await until(lambda: len(session.pending) == 2)
        first, second = list(session.pending)
        session.respond(first, 'allow')
        assert await tasks[0] == 'allow'
        assert host.db.get_chat(cid)['status'] == 'awaiting_approval'
        session.respond(second, 'deny')
        assert await tasks[1] == 'deny'
        assert host.db.get_chat(cid)['status'] == 'running'
        assert not session.pending and not session._approval_inputs
        session.running.cancel()
    asyncio.run(go())


@pytest.mark.parametrize('failure', ['notify', 'broadcast', 'cancel'])
def test_approval_setup_and_cancellation_always_clean_up(rig, failure):
    async def go():
        host = rig[0]()
        cid = chat(host)
        session = host.sessions.get(cid)
        if failure == 'notify':
            session.notify = AsyncMock(side_effect=RuntimeError('Dummy notification failure'))
        elif failure == 'broadcast':
            session.broadcast = AsyncMock(side_effect=RuntimeError('Dummy broadcast failure'))
        task = asyncio.create_task(session._approval('Read', {'path': 'dummy'}, None))
        if failure == 'cancel':
            await until(lambda: bool(session.pending))
            task.cancel()
        with pytest.raises(asyncio.CancelledError if failure == 'cancel' else RuntimeError):
            await task
        assert not session.pending and not session._approval_inputs
        assert host.db.get_chat(cid)['status'] != 'awaiting_approval'
    asyncio.run(go())


def test_legacy_migration_retains_only_unfinished_work(rig):
    host = rig[0]()
    cid = chat(host)
    done = host.db.append_event(cid, 'message.user', {'text': 'Completed held dummy', 'held': True, 'queued': True})
    host.db.append_event(cid, 'turn.done', {})
    first = host.db.append_event(cid, 'message.user', {'text': 'Active dummy'})
    second = host.db.append_event(cid, 'message.user', {'text': 'Queued dummy', 'queued': True})
    host.db.append_event(cid, 'turn.done', {})
    held_event = host.db.append_event(cid, 'message.user', {'text': 'Held dummy', 'held': True, 'queued': True})
    host.db.meta_set('held_sends', [{'chat_id': cid, 'text': 'Held dummy', 'attachments': []}])
    host.db.update_chat(cid, status='running')
    with host.db._c:
        host.db._c.execute('DELETE FROM deliveries')
        host.db._c.execute("DELETE FROM meta WHERE key='deliveries_migrated'")
    restarted = rig[0](DB(Path(host.db._c.execute('PRAGMA database_list').fetchone()[2])))
    assert [m[2] for m in restarted.db.to_resume[0]['messages']] == [second['seq']]
    assert [m['seq'] for m in restarted.db.deliveries()] == [held_event['seq']]
    completed = restarted.db.deliveries(cid, ('done',))
    assert [m['seq'] for m in completed] == [done['seq'], first['seq']]
    assert restarted.db.meta_get('held_sends') is None


def test_preparation_failure_does_not_spend_restart_attempts(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        ev = host.db.append_event(cid, 'message.user', {'text': 'Pending dummy'})
        for _ in range(3):
            host = rig[0](DB(Path(host.db._c.execute('PRAGMA database_list').fetchone()[2])))
            session = host.sessions.get(cid)
            session._prepare = AsyncMock(side_effect=RuntimeError('Dummy preparation failure'))
            await host.resume_interrupted()
            assert host.db.deliveries(cid, ('failed',))[0]['seq'] == ev['seq']
            assert host.db.deliveries(cid, ('failed',))[0]['attempts'] == 0
    asyncio.run(go())


def test_repeated_crash_is_capped_without_discarding_unstarted_messages(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        provider = rig[1].setdefault(cid, Provider())
        provider.gates = [asyncio.Event(), asyncio.Event()]
        await send(host, cid)
        await until(lambda: len(provider.calls) == 1)
        await send(host, cid, 'Queued dummy', 'queued')
        await host.sessions.detach_all()
        for count in (2, 3):
            host = rig[0](DB(Path(host.db._c.execute('PRAGMA database_list').fetchone()[2])))
            await host.resume_interrupted()
            await until(lambda: len(provider.calls) == count)
            if count == 2:
                await host.sessions.detach_all()
            else:
                await host.sessions.get(cid).running
        assert [c[0] for c in provider.calls] == ['Dummy request', 'Dummy request', 'Queued dummy']
        assert host.db.delivery(cid, 'dummy-id')['state'] == 'cancelled'
        assert host.db.delivery(cid, 'queued')['state'] == 'done'
    asyncio.run(go())


def test_attached_cli_keeps_its_delivery_and_drains_queued_work(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        provider = rig[1].setdefault(cid, Provider())
        gate = asyncio.Event()
        provider.gates = [gate]
        await send(host, cid)
        await until(lambda: len(provider.calls) == 1)
        await send(host, cid, 'Queued dummy', 'queued')
        await host.sessions.get(cid).detach()
        # A new manager adopts the old turn without sending its prompt again.
        manager = SessionManager(host.db, host.cfg, host.broadcast, AsyncMock())
        session = manager.get(cid)
        assert await session.attach({'in_turn': True, 'turn_id': 'dummy-provider-turn',
                                     'delivery_ids': [host.db.delivery(cid, 'dummy-id')['turn_id']]})
        assert await session.resume([(m['text'], m['attachments'], m['seq'])
                                     for m in host.db.deliveries(cid, ('running', 'pending'))]) == 1
        await session.running
        assert [c[0] for c in provider.calls] == ['Dummy request', None, 'Queued dummy']
        assert host.db.deliveries(cid, ('running', 'pending')) == []
    asyncio.run(go())


def test_stop_cancels_queue_durably_but_accepts_a_later_message(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        provider = rig[1].setdefault(cid, Provider())
        gate = asyncio.Event()
        provider.gates = [gate]
        await send(host, cid)
        await until(lambda: len(provider.calls) == 1)
        await send(host, cid, 'Cancelled dummy', 'cancelled')
        await host.sessions.get(cid).interrupt()
        await send(host, cid, 'New dummy', 'new')
        gate.set()
        await host.sessions.get(cid).running
        assert [c[0] for c in provider.calls] == ['Dummy request', 'New dummy']
        assert host.db.delivery(cid, 'cancelled')['state'] == 'cancelled'
        restarted = rig[0](DB(Path(host.db._c.execute('PRAGMA database_list').fetchone()[2])))
        assert restarted.db.to_resume == []
    asyncio.run(go())


@pytest.mark.parametrize('auth', [False, True])
def test_stop_during_provider_rebuild_prevents_retry(rig, auth):
    async def go():
        host = rig[0]()
        cid = chat(host)
        provider = rig[1].setdefault(cid, Provider())
        provider.results = [TurnResult(None, None, None, None, None, True,
                                      'Dummy authentication failure' if auth else 'usage limit', auth_failed=auth)]
        session = host.sessions.get(cid)
        entered, release = asyncio.Event(), asyncio.Event()
        session._retry_delay = AsyncMock(return_value=True)
        async def swap(*args):
            entered.set()
            await release.wait()
        session._swap_provider = swap
        await send(host, cid)
        await entered.wait()
        await session.interrupt()
        release.set()
        await session.running
        assert len(provider.calls) == 1
    asyncio.run(go())


@pytest.mark.parametrize('dialect', ['claude', 'codex'])
@pytest.mark.parametrize('refusal', ['auth', 'limit', 'initial'])
def test_stop_during_real_provider_connection_prevents_submission(rig, dialect, refusal):
    async def go():
        host = rig[0]()
        cid = chat(host)
        session = host.sessions.get(cid)
        entered, release = asyncio.Event(), asyncio.Event()
        submissions, built = [], []
        session._retry_delay = AsyncMock(return_value=True)

        def build(row):
            attempt = len(built)
            cfg = ProviderConfig('dummy', None, 'ask', '/tmp', None)
            cls = ClaudeProvider if dialect == 'claude' else CodexProvider
            provider = cls(cfg, nothing, nothing)
            built.append(provider)
            result = TurnResult(None, None, {}, 1, 1)
            if attempt == 0 and refusal != 'initial':
                result = TurnResult(None, None, None, None, None, True,
                                    'Dummy authentication failure' if refusal == 'auth' else 'usage limit',
                                    auth_failed=refusal == 'auth')

            async def connect():
                if attempt == (0 if refusal == 'initial' else 1):
                    entered.set()
                    await release.wait()
                if dialect == 'claude':
                    provider._client = client
                    return client
                provider._thread_id = 'dummy-thread'

            if dialect == 'claude':
                async def query(messages):
                    async for message in messages:
                        submissions.append(message['message']['content'])
                client = SimpleNamespace(query=query, disconnect=AsyncMock(), interrupt=AsyncMock())
                provider._ensure_client = connect
                provider._drain = AsyncMock(return_value=result)
            else:
                async def write(message):
                    assert message['method'] == 'turn/start'
                    submissions.append(message['params']['input'][0]['text'])
                    await provider._handle({'id': message['id'], 'result': {'turn': {'id': 'dummy-turn'}}})
                provider._ensure = connect
                provider._send = write
                provider._finish_turn = AsyncMock(return_value=result)
            return provider

        session._build_provider = build
        try:
            await send(host, cid)
            await asyncio.wait_for(entered.wait(), 2)
            expected = [] if refusal == 'initial' else ['Dummy request']
            assert submissions == expected
            await send(host, cid, 'Queued dummy', 'queued')
            assert await host.h_chat_interrupt(None, {'chat_id': cid}) == {}
            assert host.db.delivery(cid, 'dummy-id')['state'] == 'cancelled'
            assert host.db.delivery(cid, 'queued')['state'] == 'cancelled'
            release.set()
            await asyncio.wait_for(session.running, 2)
            assert submissions == expected
            assert host.db.get_chat(cid)['status'] == 'idle'
            done = host.db.tail_events(cid, ('turn.done',))
            assert done[-1]['data']['stop_reason'] == 'interrupted'
            if dialect == 'claude':
                assert not built[-1]._turn_active
            else:
                assert built[-1]._pending == {}

            # Retrying the cancelled identity stays cancelled; fresh work can run.
            await send(host, cid)
            assert submissions == expected
            await send(host, cid, 'Fresh dummy', 'fresh')
            await asyncio.wait_for(session.running, 2)
            assert submissions == [*expected, 'Fresh dummy']
            assert host.db.delivery(cid, 'fresh')['state'] == 'done'
            assert host.db.delivery(cid, 'dummy-id')['state'] == 'cancelled'
            assert host.db.delivery(cid, 'queued')['state'] == 'cancelled'
        finally:
            release.set()
            await session.close()
    asyncio.run(go())


@pytest.mark.parametrize('session_signal', [False, True])
def test_claude_stop_survives_internal_reconnect(session_signal):
    async def go():
        provider = ClaudeProvider(ProviderConfig('dummy', None, 'ask', '/tmp', None), nothing, nothing)
        provider.stop_event = asyncio.Event() if session_signal else None
        entered, release = asyncio.Event(), asyncio.Event()
        first = SimpleNamespace(query=AsyncMock(side_effect=RuntimeError('Dummy disconnected pipe')),
                                disconnect=AsyncMock(), interrupt=AsyncMock())
        second = SimpleNamespace(query=AsyncMock(), disconnect=AsyncMock(), interrupt=AsyncMock())
        connections = 0

        async def connect():
            nonlocal connections
            connections += 1
            if connections == 2:
                entered.set()
                await release.wait()
            provider._client = first if connections == 1 else second
            return provider._client

        provider._ensure_client = connect
        provider._drain = AsyncMock(return_value=TurnResult(None, None, {}, 1, 1))
        task = asyncio.create_task(provider.run('Dummy request'))
        try:
            await asyncio.wait_for(entered.wait(), 2)
            if session_signal:
                provider.stop_event.set()
            else:
                await provider.interrupt()
            release.set()
            result = await asyncio.wait_for(task, 2)
            assert result.stop_reason == 'interrupted' and not result.is_error
            first.query.assert_awaited_once()
            second.query.assert_not_awaited()
            provider._drain.assert_not_awaited()
            assert not provider._turn_active
        finally:
            release.set()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await provider.close()
    asyncio.run(go())


def test_approval_timeout_does_not_clear_another_waiting_request(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        session = host.sessions.get(cid)
        session.cfg.approval_timeout_s = 0.02
        session.running = asyncio.create_task(asyncio.Event().wait())    # the turn asking
        first = asyncio.create_task(session._approval('Read', {'path': 'dummy-first'}, None))
        await until(lambda: len(session.pending) == 1)
        session.cfg.approval_timeout_s = 10
        second = asyncio.create_task(session._approval('Read', {'path': 'dummy-second'}, None))
        await until(lambda: len(session.pending) == 2)
        assert await first == sessionmod.EXPIRED
        assert host.db.get_chat(cid)['status'] == 'awaiting_approval'
        session.respond(next(iter(session.pending)), 'allow')
        assert await second == 'allow'
        assert host.db.get_chat(cid)['status'] == 'running'
        session.running.cancel()
    asyncio.run(go())


def test_failed_running_recovery_is_retained_without_automatic_restart(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        provider = rig[1].setdefault(cid, Provider())
        provider.gates = [asyncio.Event()]
        await send(host, cid)
        await until(lambda: len(provider.calls) == 1)
        await host.sessions.get(cid).detach()
        for attempt in range(2):
            host = rig[0](DB(Path(host.db._c.execute('PRAGMA database_list').fetchone()[2])))
            assert bool(host.db.to_resume) == (attempt == 0)
            host.sessions.get(cid)._prepare = AsyncMock(side_effect=RuntimeError('Dummy preparation failure'))
            await host.resume_interrupted()
            assert host.db.get_chat(cid)['status'] == 'idle'
            assert host.db.delivery(cid, 'dummy-id')['attempts'] == 1
    asyncio.run(go())


def test_lost_holder_and_pending_plan_are_merged_in_message_order(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        a = host.db.append_event(cid, 'message.user', {'text': 'First dummy'})
        b = host.db.append_event(cid, 'message.user', {'text': 'Second dummy', 'queued': True})
        host.db.to_resume = [{'chat_id': cid, 'messages': [('Second dummy', [], b['seq'])]}]
        host.attach_held = AsyncMock(return_value=[{'chat_id': cid, 'messages': [
            ('First dummy', [], a['seq']), ('Second dummy', [], b['seq'])]}])
        await host.resume_interrupted()
        await host.sessions.get(cid).running
        assert [c[0] for c in rig[1][cid].calls] == ['First dummy', 'Second dummy']
    asyncio.run(go())


def test_cancelled_rpc_can_retry_and_does_not_cancel_its_shared_waiter(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        entered, release = asyncio.Event(), asyncio.Event()
        async def route(*args):
            entered.set()
            await release.wait()
        host._route_first = route
        first = asyncio.create_task(send(host, cid))
        await entered.wait()
        waiter = asyncio.create_task(send(host, cid))
        await asyncio.sleep(0)
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        release.set()
        assert (await first)['accepted']
        assert (await send(host, cid))['accepted']
        await host.sessions.get(cid).running
        assert len(rig[1][cid].calls) == 1
    asyncio.run(go())


def test_idle_resource_cleanup_does_not_cancel_pending_delivery(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        host.db.append_event(cid, 'message.user', {'text': 'Accepted dummy', 'client_id': 'dummy-id'})
        session = host.sessions.get(cid)
        session._prepare = AsyncMock(side_effect=RuntimeError('Dummy preparation failure'))
        with pytest.raises(Err) as failure:
            await send(host, cid)
        assert failure.value.code == 'delivery_failed'
        session.last_active -= 100000
        await host.sessions.reap_idle()
        assert host.sessions.peek(cid) is None
        assert host.db.delivery(cid, 'dummy-id')['state'] == 'failed'
        assert (await send(host, cid, mid='manual-retry'))['accepted']
        await host.sessions.get(cid).running
        assert len(rig[1][cid].calls) == 1
    asyncio.run(go())


def test_stop_before_turn_started_broadcast_returns_does_not_call_provider(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        entered, release = asyncio.Event(), asyncio.Event()
        async def broadcast(event):
            if event['event'] == 'turn.started':
                entered.set()
                await release.wait()
        session = host.sessions.get(cid)
        session.broadcast = broadcast
        await send(host, cid)
        await entered.wait()
        await session.interrupt()
        release.set()
        await session.running
        assert rig[1][cid].calls == []
        assert host.db.delivery(cid, 'dummy-id')['state'] == 'cancelled'
    asyncio.run(go())


def test_legacy_idle_chat_does_not_restart_a_previously_cancelled_queue(rig):
    host = rig[0]()
    cid = chat(host)
    host.db.append_event(cid, 'message.user', {'text': 'Old dummy'})
    host.db.append_event(cid, 'message.user', {'text': 'Old queued dummy', 'queued': True})
    host.db.append_event(cid, 'pool.exhausted', {})
    with host.db._c:
        host.db._c.execute('DELETE FROM deliveries')
        host.db._c.execute("DELETE FROM meta WHERE key='deliveries_migrated'")
    restarted = rig[0](DB(Path(host.db._c.execute('PRAGMA database_list').fetchone()[2])))
    assert restarted.db.to_resume == []
    assert len(restarted.db.deliveries(cid, ('done',))) == 2


def test_pool_exhaustion_does_not_consume_restart_held_messages(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        host.db.append_event(cid, 'message.user', {'text': 'Queued dummy', 'queued': True})
        event = host.db.append_event(cid, 'message.user', {'text': 'Held dummy', 'queued': True, 'held': True})
        session = host.sessions.get(cid)
        session._handover = (None, 'limit')
        session.pool_next = None
        assert await session._apply_handover() is None
        assert [m['seq'] for m in host.db.deliveries()] == [event['seq']]
    asyncio.run(go())


def test_a_slow_recovery_does_not_block_an_unrelated_chat(rig):
    async def go():
        host = rig[0]()
        old, fresh = chat(host), chat(host)
        host.db.append_event(old, 'message.user', {'text': 'Old dummy'})
        host.db.to_resume = host.db._plan_resumes([old])
        entered, release = asyncio.Event(), asyncio.Event()
        async def attach(cid):
            assert cid == old
            entered.set()
            await release.wait()
            return []
        host.attach_held = attach
        recovery = asyncio.create_task(host.resume_interrupted())
        await entered.wait()
        assert (await asyncio.wait_for(send(host, fresh), 1))['accepted']
        await host.sessions.get(fresh).running
        release.set()
        await recovery
        await host.sessions.get(old).running
    asyncio.run(go())


@pytest.mark.parametrize('phase', ['before_run', 'provider_setup'])
def test_idle_holder_cannot_complete_an_unclaimed_delivery_across_restarts(rig, monkeypatch, phase):
    async def go():
        host = rig[0]()
        cid = chat(host)
        await send(host, cid, 'Previous dummy', 'previous')
        await host.sessions.get(cid).running
        provider = rig[1][cid]
        run = provider.run
        previous = host.db.delivery(cid, 'previous')['turn_id']
        host.draining = {'reason': 'dummy'}
        ack = await send(host, cid)
        host.draining = None
        state = {'in_turn': False, 'delivery_ids': [], 'completed_delivery_ids': [previous]}
        monkeypatch.setattr(held, 'enabled', lambda: True)
        monkeypatch.setattr(held, 'clear_detaching', lambda: None)
        monkeypatch.setattr(held, 'live_keys', lambda: [cid])
        monkeypatch.setattr(held, 'read_state', lambda key: state)

        async def hold_before_provider(session):
            entered = asyncio.Event()
            if phase == 'provider_setup':
                async def preparing(*args):
                    entered.set()
                    await asyncio.Event().wait()
                provider.run = preparing
                return entered
            async def broadcast(event):
                if event['event'] == 'turn.started':
                    entered.set()
                    await asyncio.Event().wait()
            session.broadcast = broadcast
            return entered

        # Repeatedly stop after the durable handoff but before the provider
        # call. The old CLI is idle, with proof only for the previous message.
        entered = await hold_before_provider(host.sessions.get(cid))
        await host.deliver_held()
        await entered.wait()
        for _ in range(3):
            await host.sessions.get(cid).detach()
            host = rig[0](DB(Path(host.db._c.execute('PRAGMA database_list').fetchone()[2])))
            host.attach_held = Server.attach_held.__get__(host)
            entered = await hold_before_provider(host.sessions.get(cid))
            await host.resume_interrupted()
            await entered.wait()
            assert host.db.delivery(cid, 'dummy-id')['state'] == 'running'
            assert host.db.delivery(cid, 'dummy-id')['attempts'] == 1
            assert await send(host, cid) == ack
            assert [c[0] for c in rig[1][cid].calls] == ['Previous dummy']
        await host.sessions.get(cid).detach()
        provider.run = run
        host = rig[0](DB(Path(host.db._c.execute('PRAGMA database_list').fetchone()[2])))
        host.attach_held = Server.attach_held.__get__(host)
        await host.resume_interrupted()
        await host.sessions.get(cid).running
        assert await send(host, cid) == ack
        assert [c[0] for c in rig[1][cid].calls] == ['Previous dummy', 'Dummy request']
        assert host.db.delivery(cid, 'dummy-id')['state'] == 'done'
        assert len(host.db.tail_events(cid, ('message.user',))) == 2
    asyncio.run(go())


@pytest.mark.parametrize('active', [False, True])
def test_restart_reattaches_a_receipted_delivery_without_resending(rig, monkeypatch, active):
    async def go():
        host = rig[0]()
        cid = chat(host)
        provider = rig[1].setdefault(cid, Provider())
        provider.gates = [asyncio.Event()]
        ack = await send(host, cid)
        await until(lambda: len(provider.calls) == 1)
        turn_id = host.db.delivery(cid, 'dummy-id')['turn_id']
        await host.sessions.get(cid).detach()
        monkeypatch.setattr(held, 'enabled', lambda: True)
        monkeypatch.setattr(held, 'clear_detaching', lambda: None)
        monkeypatch.setattr(held, 'live_keys', lambda: [cid])
        monkeypatch.setattr(held, 'read_state', lambda key: {
            'in_turn': active, 'delivery_ids': [turn_id] if active else [],
            'completed_delivery_ids': [] if active else [turn_id]})
        host = rig[0](DB(Path(host.db._c.execute('PRAGMA database_list').fetchone()[2])))
        host.attach_held = Server.attach_held.__get__(host)
        assert await send(host, cid) == ack
        session = host.sessions.get(cid)
        if session.running:
            await session.running
        assert [c[0] for c in provider.calls] == ['Dummy request'] + ([None] if active else [])
        assert host.db.delivery(cid, 'dummy-id')['state'] == 'done'
    asyncio.run(go())


@pytest.mark.parametrize('active', [False, True])
def test_holder_receipt_owns_only_its_matching_delivery(rig, active):
    async def go():
        host = rig[0]()
        cid = chat(host)
        first = host.db.append_event(cid, 'message.user', {'text': 'Received dummy'}, turn_id='received')
        second = host.db.append_event(cid, 'message.user', {'text': 'Unclaimed dummy'}, turn_id='unclaimed')
        session = host.sessions.get(cid)
        state = {'in_turn': active, 'delivery_ids': ['received'] if active else [],
                 'completed_delivery_ids': [] if active else ['received']}
        assert await session.attach(state) == active
        assert [m['seq'] for m in host.db.deliveries(cid, ('pending',))] == [second['seq']]
        await session.resume([('Received dummy', [], first['seq']), ('Unclaimed dummy', [], second['seq'])])
        await session.running
        assert [c[0] for c in rig[1][cid].calls] == ([None] if active else []) + ['Unclaimed dummy']
        assert len(host.db.deliveries(cid, ('done',))) == 2
    asyncio.run(go())


@pytest.mark.parametrize('missing', [False, True])
def test_idle_holder_loss_or_failed_attach_preserves_unfinished_work(rig, monkeypatch, missing):
    async def go():
        host = rig[0]()
        cid = chat(host)
        ev = host.db.append_event(cid, 'message.user', {'text': 'Unclaimed dummy'}, turn_id='unclaimed')
        host.db.live_at_start = {cid}
        monkeypatch.setattr(held, 'enabled', lambda: True)
        monkeypatch.setattr(held, 'clear_detaching', lambda: None)
        monkeypatch.setattr(held, 'live_keys', lambda: [] if missing else [cid])
        monkeypatch.setattr(held, 'read_state', lambda key: {'in_turn': False})
        monkeypatch.setattr(held, 'stop', AsyncMock())
        host.sessions.get(cid).attach = AsyncMock(side_effect=RuntimeError('Dummy attach failure'))
        plans = await Server.attach_held(host, cid)
        assert plans == [{'chat_id': cid, 'messages': [('Unclaimed dummy', [], ev['seq'])]}]
        await host._resume_plans(plans)
        await host.sessions.get(cid).running
        assert [c[0] for c in rig[1][cid].calls] == ['Unclaimed dummy']
    asyncio.run(go())


def test_old_holder_does_not_claim_a_new_unproven_delivery(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        ev = host.db.append_event(cid, 'message.user', {'text': 'Unclaimed dummy'}, turn_id='unclaimed')
        session = host.sessions.get(cid)
        await session.attach({'in_turn': False})
        assert host.db.deliveries(cid, ('pending',))[0]['seq'] == ev['seq']
        await session.resume([('Unclaimed dummy', [], ev['seq'])])
        await session.running
        assert [c[0] for c in rig[1][cid].calls] == ['Unclaimed dummy']
    asyncio.run(go())


def test_self_started_restart_reaches_provider_without_a_user_delivery(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        host.db.update_chat(cid, provider_session_id='dummy-session', status='running',
                            last_preview='Previous answer')
        host.db.append_event(cid, 'tool.use', {'id': 'background-tool', 'tool': 'Read'})
        host.db.to_resume = host.db._plan_resumes([cid])
        await host.resume_interrupted()
        session = host.sessions.get(cid)
        await session.running
        assert [c[0] for c in rig[1][cid].calls] == [DB.CARRY_ON]
        assert host.db.last_spoken(cid, 10) == []
        assert host.db.get_chat(cid)['title'] == 'Dummy'
        assert DB.CARRY_ON not in host.db.get_chat(cid)['last_preview']
    asyncio.run(go())


def test_failed_startup_recovery_retries_without_duplicating_uncertain_work(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        host.db.append_event(cid, 'message.user', {'text': 'Earlier dummy'})
        host.db.to_resume = host.db._plan_resumes([cid])
        host.attach_held = AsyncMock(side_effect=OSError('Dummy ownership lookup unavailable'))
        with pytest.raises(OSError):
            await send(host, cid, 'Fresh dummy', 'fresh')
        assert rig[1] == {}
        host.attach_held = AsyncMock(return_value=[])
        assert (await send(host, cid, 'Fresh dummy', 'fresh'))['accepted']
        await host.sessions.get(cid).running
        assert [c[0] for c in rig[1][cid].calls] == ['Earlier dummy', 'Fresh dummy']
    asyncio.run(go())


@pytest.mark.parametrize('phase', ['startup', 'pending', 'retry'])
def test_a_failed_message_does_not_block_or_revive_on_an_independent_send(rig, phase):
    async def go():
        host = rig[0]()
        cid = chat(host)
        session = host.sessions.get(cid)
        prepare = session._prepare
        async def fail_old(text, *args, **kwargs):
            if text == 'Broken dummy':
                raise ValueError('Dummy permanent preparation rejection')
            return await prepare(text, *args, **kwargs)
        session._prepare = fail_old
        host.db.append_event(cid, 'message.user', {'text': 'Broken dummy', 'client_id': 'old'})
        if phase == 'startup':
            host.db.to_resume = host.db._plan_resumes([cid])
            await host.resume_interrupted()
        if phase == 'retry':
            host.db.append_event(cid, 'message.user', {'text': 'Fresh dummy', 'client_id': 'fresh'})
        assert (await send(host, cid, 'Fresh dummy', 'fresh'))['accepted']
        await session.running
        assert [c[0] for c in rig[1][cid].calls] == ['Fresh dummy']
        session._prepare = prepare
        assert (await send(host, cid, 'Another dummy', 'another'))['accepted']
        await session.running
        assert [c[0] for c in rig[1][cid].calls] == ['Fresh dummy', 'Another dummy']
        assert host.db.delivery(cid, 'old')['state'] == 'failed'
        with pytest.raises(Err) as failure:
            await send(host, cid, 'Broken dummy', 'old')
        assert failure.value.code == 'delivery_failed'
        assert (await send(host, cid, 'Broken dummy', 'manual-retry'))['accepted']
        await session.running
        assert [c[0] for c in rig[1][cid].calls] == ['Fresh dummy', 'Another dummy', 'Broken dummy']
        assert len(host.db.tail_events(cid, ('message.user',))) == 4
    asyncio.run(go())


def test_queued_preparation_failure_requires_an_explicit_retry_even_with_cached_ack(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        provider = rig[1].setdefault(cid, Provider())
        gate = asyncio.Event()
        provider.gates = [gate]
        await send(host, cid)
        await until(lambda: len(provider.calls) == 1)
        session = host.sessions.get(cid)
        prepare = session._prepare
        async def fail_queued(text, *args, **kwargs):
            if text == 'Queued dummy':
                raise OSError('Dummy temporary preparation failure')
            return await prepare(text, *args, **kwargs)
        session._prepare = fail_queued
        queued_ack = await send(host, cid, 'Queued dummy', 'queued')
        assert queued_ack['queued']
        await send(host, cid, 'Following dummy', 'following')
        gate.set()
        await session.running
        session._prepare = prepare
        await send(host, cid, 'Fresh dummy', 'fresh')
        await session.running
        assert [c[0] for c in provider.calls] == ['Dummy request', 'Following dummy', 'Fresh dummy']
        with pytest.raises(Err) as failure:
            await send(host, cid, 'Queued dummy', 'queued')
        assert failure.value.code == 'delivery_failed'
        assert [c[0] for c in provider.calls] == ['Dummy request', 'Following dummy', 'Fresh dummy']
        assert (await send(host, cid, 'Queued dummy', 'manual-retry'))['accepted']
        await session.running
        assert [c[0] for c in provider.calls] == ['Dummy request', 'Following dummy', 'Fresh dummy', 'Queued dummy']
    asyncio.run(go())



def test_failed_holder_attachment_still_resumes_a_self_started_turn(rig, monkeypatch):
    async def go():
        host = rig[0]()
        cid = chat(host)
        host.db.update_chat(cid, provider_session_id='dummy-session')
        host.db.append_event(cid, 'tool.use', {'id': 'background-tool', 'tool': 'Read'})
        monkeypatch.setattr(held, 'enabled', lambda: True)
        monkeypatch.setattr(held, 'clear_detaching', lambda: None)
        monkeypatch.setattr(held, 'live_keys', lambda: [cid])
        monkeypatch.setattr(held, 'read_state', lambda key: {'in_turn': True})
        monkeypatch.setattr(held, 'stop', AsyncMock())
        host.sessions.get(cid).attach = AsyncMock(side_effect=OSError('Dummy attach failure'))
        plans = await Server.attach_held(host, cid)
        assert plans == [{'chat_id': cid, 'messages': [(DB.CARRY_ON, [], None)]}]
        await host._resume_plans(plans)
        await host.sessions.get(cid).running
        assert [c[0] for c in rig[1][cid].calls] == [DB.CARRY_ON]
    asyncio.run(go())


def test_explicit_failed_retry_during_restart_is_held(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        session = host.sessions.get(cid)
        prepare = session._prepare
        session._prepare = AsyncMock(side_effect=OSError('Dummy temporary failure'))
        with pytest.raises(Err):
            await send(host, cid)
        session._prepare = prepare
        host.draining = {'reason': 'dummy'}
        ack = await send(host, cid)
        assert ack['held'] and ack['queued']
        assert host.db.delivery(cid, 'dummy-id')['state'] == 'held'
        host.draining = None
        await host.deliver_held()
        await session.running
        assert [c[0] for c in rig[1][cid].calls] == ['Dummy request']
    asyncio.run(go())


def test_uncertain_holder_stop_blocks_replay_until_reconciliation_succeeds(rig, monkeypatch):
    async def go():
        host = rig[0]()
        cid = chat(host)
        host.db.append_event(cid, 'message.user', {'text': 'Earlier dummy'}, turn_id='old-turn')
        host.db.live_at_start = {cid}
        host.attach_held = Server.attach_held.__get__(host)
        monkeypatch.setattr(held, 'enabled', lambda: True)
        monkeypatch.setattr(held, 'clear_detaching', lambda: None)
        monkeypatch.setattr(held, 'live_keys', lambda: [cid])
        monkeypatch.setattr(held, 'read_state', lambda key: {'in_turn': True})
        monkeypatch.setattr(held, 'stop', AsyncMock(return_value=False))
        host.sessions.get(cid).attach = AsyncMock(side_effect=OSError('Dummy attach failure'))
        with pytest.raises(RuntimeError, match='previous provider stopped'):
            await send(host, cid, 'Fresh dummy', 'fresh')
        assert rig[1] == {}
        assert len(host.db.deliveries(cid, ('running',))) == 1
        monkeypatch.setattr(held, 'stop', AsyncMock(return_value=True))
        await send(host, cid, 'Fresh dummy', 'fresh')
        await host.sessions.get(cid).running
        assert [c[0] for c in rig[1][cid].calls] == ['Earlier dummy', 'Fresh dummy']
    asyncio.run(go())


def test_pool_exhaustion_cancels_before_an_archived_chat_broadcast_can_wait(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        host.db.append_event(cid, 'message.user', {'text': 'Earlier dummy', 'client_id': 'old'})
        host.db.update_chat(cid, archived=1)
        session = host.sessions.get(cid)
        entered, release = asyncio.Event(), asyncio.Event()
        async def broadcast(event):
            if event['event'] == 'chat.updated':
                entered.set()
                await release.wait()
        session.broadcast = broadcast
        task = asyncio.create_task(session.emit('pool.exhausted', {}, True))
        try:
            await entered.wait()
            assert host.db.delivery(cid, 'old')['state'] == 'cancelled'
            host.db.append_event(cid, 'message.user', {'text': 'Fresh dummy', 'client_id': 'fresh'})
            release.set()
            await task
            assert host.db.delivery(cid, 'fresh')['state'] == 'pending'
        finally:
            release.set()
            await task
    asyncio.run(go())


def test_stop_before_provider_swap_does_not_replace_or_close_it(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        session = host.sessions.get(cid)
        provider = Provider()
        provider.close = AsyncMock()
        session.provider = provider
        session._build_provider = Mock(side_effect=AssertionError('Stopped retry must not rebuild'))
        session._stopped.set()
        await session._swap_provider(host.db.get_chat(cid))
        assert session.provider is provider
        provider.close.assert_not_awaited()
    asyncio.run(go())


def test_stop_before_provider_dispatch_preserves_cancelled_delivery(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        session = host.sessions.get(cid)
        entered, release = asyncio.Event(), asyncio.Event()
        dispatch = session._run_provider

        async def delayed_dispatch(prompt, attachments):
            entered.set()
            await release.wait()
            return await dispatch(prompt, attachments)

        session._run_provider = delayed_dispatch
        await send(host, cid)
        await entered.wait()
        turn_id = session._turn_id
        await session.interrupt()
        release.set()
        await asyncio.wait_for(session.running, 1)
        assert rig[1][cid].calls == []
        assert session._turn_id == turn_id
        assert host.db.delivery(cid, 'dummy-id')['state'] == 'cancelled'
        assert host.db.get_chat(cid)['status'] == 'idle'
    asyncio.run(go())


def test_office_reports_durable_failure_code_and_never_restarts_that_identity(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        host.cfg.office = True
        host._device = Mock(return_value=None)
        host.db.append_event(cid, 'message.user', {'text': 'Accepted dummy', 'client_id': 'office-failed'})
        session = host.sessions.get(cid)
        prepare = session._prepare
        session._prepare = AsyncMock(side_effect=OSError('Dummy preparation failure'))
        request = SimpleNamespace(json=AsyncMock(return_value={
            'chat': cid, 'text': 'Office dummy', 'client_id': 'office-failed'}))
        first = await host.office_send(request)
        assert first.status_code == 409
        assert json.loads(first.body)['code'] == 'delivery_failed'
        session._prepare = prepare
        duplicate = await host.office_send(request)
        assert json.loads(duplicate.body)['code'] == 'delivery_failed'
        assert rig[1] == {}
        request.json.return_value['client_id'] = 'office-manual-retry'
        assert (await host.office_send(request))['accepted']
        await session.running
        assert [c[0] for c in rig[1][cid].calls] == ['Office dummy']
    asyncio.run(go())


@pytest.mark.parametrize('background', [False, True])
@pytest.mark.parametrize('completed', [False, True])
def test_steering_receipts_prevent_replay_after_restart(rig, tmp_path, monkeypatch, background, completed):
    from claude_agent_sdk import ClaudeSDKClient

    async def go():
        host = rig[0]()
        cid = chat(host)
        session = host.sessions.get(cid)
        state_path = tmp_path / 'steering-holder.json'
        monkeypatch.setattr(held, 'state_path', lambda key: state_path)
        holder = held.Holder(cid, 'claude', 'dummy', [])
        pipe = SimpleNamespace(write=Mock(), drain=AsyncMock())
        holder.proc = SimpleNamespace(pid=1, stdin=pipe)
        client = ClaudeSDKClient()
        client._query = SimpleNamespace(track_prompt=lambda message: message)
        client._transport = SimpleNamespace(write=holder._from_client)
        provider = ClaudeProvider(ProviderConfig(model='dummy', effort=None, perm_mode='bypass',
                                                 cwd='/tmp', session_id=None, chat_id=cid),
                                  session.emit, AsyncMock())
        provider._client = client
        provider._ensure_client = AsyncMock(return_value=client)
        provider.close = AsyncMock()
        provider.skills_note = 'Dummy skill note'
        rig[1][cid] = provider
        entered, finish = asyncio.Event(), asyncio.Event()
        drains = 0

        async def drain(*args, **kwargs):
            nonlocal drains
            drains += 1
            if background and drains == 1:
                holder._classify_out(0, {'type': 'result'})
                provider._turn_active = False
                provider._spoken = 1  # A background helper speaks after the first result.
                return TurnResult(None, None, {}, 1, 1)
            provider._spoken = 0
            entered.set()
            await finish.wait()
            return TurnResult(None, None, {}, 1, 1)
        provider._drain = drain
        await send(host, cid, 'First dummy', 'first')
        await entered.wait()
        for mid in ('addition-one', 'addition-two'):
            assert not (await send(host, cid, mid, mid))['queued']
        # Save the real holder state, not the session's idea of a receipt.
        if completed:
            holder._classify_out(1, {'type': 'result'})
        state = json.loads(state_path.read_text())
        await session.detach()
        assert provider.skills_told == 'Dummy skill note'
        resumed = Provider()
        rig[1][cid] = resumed
        restarted = SessionManager(host.db, host.cfg, host.broadcast, AsyncMock()).get(cid)
        await restarted.attach(state)
        await restarted.resume([(m['text'], m['attachments'], m['seq'])
                                for m in host.db.deliveries(cid, ('running', 'pending'))])
        if restarted.running:
            await restarted.running
        assert resumed.calls == ([] if completed else [(None, None)])
        assert host.db.deliveries(cid, ('running', 'pending')) == []
        requests = [json.loads(c.args[0]) for c in pipe.write.call_args_list]
        assert len(requests) == 3
        assert len({m.get('uuid') for m in requests}) == 3
        assert host.db.delivery(cid, 'addition-two')['state'] == 'done'
    asyncio.run(go())


@pytest.mark.parametrize('checkpoint', ['routing', 'preparation', 'steering'])
@pytest.mark.parametrize('shutdown', [False, True])
def test_disconnected_chat_send_stays_owned_but_shutdown_can_cancel(rig, checkpoint, shutdown):
    from starlette.websockets import WebSocketDisconnect

    async def go():
        host = rig[0]()
        cid = chat(host)
        session = host.sessions.get(cid)
        entered, release, first_done = asyncio.Event(), asyncio.Event(), asyncio.Event()
        host._route_first = AsyncMock()
        if checkpoint == 'steering':
            provider = rig[1].setdefault(cid, Provider())
            provider.gates = [first_done]
            await send(host, cid, 'First dummy', 'first')
            await until(lambda: len(provider.calls) == 1)
            async def steer(*args):
                entered.set()
                await release.wait()
                return True
            provider.steer = steer
        else:
            original = host._route_first if checkpoint == 'routing' else session._prepare
            async def paused(*args, **kwargs):
                entered.set()
                await release.wait()
                return await original(*args, **kwargs)
            if checkpoint == 'routing':
                host._route_first = paused
            else:
                session._prepare = paused
        dev = SimpleNamespace(id='dummy-phone', name='Dummy', last_seen=0, push_token=None)
        host.clients, host.conns, host.outbox, host.writers, host._dispatches = {}, {}, {}, {}, set()
        host.cfg.record = Mock()
        host.terms = SimpleNamespace(detach=Mock())
        host._auth = lambda ws: (dev, '')
        host._still_paired, host.host_info = lambda did: True, lambda: {}
        host.host_info_async = AsyncMock(return_value={})
        async def writer(*args):
            await asyncio.Event().wait()
        host._writer = writer

        class Socket:
            headers, query_params = {}, {}
            client = SimpleNamespace(host='127.0.0.1')
            requested = False
            accept = AsyncMock()
            async def receive_text(self):
                if not self.requested:
                    self.requested = True
                    return json.dumps({'id': 'send', 'type': 'chat.send', 'data': {
                        'chat_id': cid, 'client_id': 'disconnected', 'text': 'Dummy after disconnect'}})
                await entered.wait()
                raise WebSocketDisconnect(1000)
        try:
            await asyncio.wait_for(host.ws_endpoint(Socket()), 1)
            assert len(host._dispatches) == 1
            requests = list(host._dispatches)
            if shutdown:
                # Match __main__ shutdown: no shielded, untracked handoff may
                # outlive cancellation and start a provider after detachment.
                for task in requests:
                    task.cancel()
                await asyncio.wait_for(asyncio.gather(*requests, return_exceptions=True), 1)
                assert not host._dispatches
                assert not host._send_dispatches
                release.set()
                await asyncio.sleep(0)
                assert not host._sent.get((cid, 'disconnected'))
                assert len(rig[1].get(cid, Provider()).calls) == (1 if checkpoint == 'steering' else 0)
            else:
                duplicate = asyncio.create_task(send(host, cid, 'Dummy after disconnect', 'disconnected'))
                await asyncio.sleep(0)
                release.set()
                await asyncio.wait_for(asyncio.gather(*requests), 1)
                assert (await duplicate)['accepted']
                first_done.set()
                await session.running
                assert not host._dispatches
                assert not host._send_dispatches
                assert host.db.delivery(cid, 'disconnected')['state'] == 'done'
                assert len(host.db.tail_events(cid, ('message.user',))) == (2 if checkpoint == 'steering' else 1)
                assert len(rig[1][cid].calls) == 1
        finally:
            for task in list(host._dispatches):
                task.cancel()
            await asyncio.gather(*host._dispatches, return_exceptions=True)
            if session.running and not session.running.done():
                await session.detach()
    asyncio.run(go())


def test_reconnecting_send_limit_is_per_device_and_reclaims_finished_requests(rig, monkeypatch):
    from divan import server as servermod
    monkeypatch.setattr(servermod, 'REQUESTS_MAX', 2)

    async def go():
        host = rig[0]()
        cid, other = chat(host), chat(host)
        release = asyncio.Event()
        async def route(chat_id, text):
            if chat_id == cid:
                await release.wait()
        host._route_first = route
        host.clients, host.conns, host.outbox, host.writers, host._dispatches = {}, {}, {}, {}, set()
        host.cfg.record = Mock()
        host.terms = SimpleNamespace(detach=Mock())
        dev = SimpleNamespace(id='first-phone', name='Dummy', last_seen=0, push_token=None)
        host._auth = lambda ws: (dev, '')
        host._still_paired, host.host_info = lambda did: True, lambda: {}
        host.host_info_async = AsyncMock(return_value={})
        replies = []
        host.send_to = AsyncMock(side_effect=lambda ws, payload, **kw: replies.append(payload))
        async def writer(*args):
            await asyncio.Event().wait()
        host._writer = writer
        host.h_ping = AsyncMock(return_value={})

        class Socket:
            headers, query_params = {}, {}
            client = SimpleNamespace(host='127.0.0.1')
            accept = AsyncMock()
            def __init__(self, requests):
                self.requests = iter(requests)
            async def receive_text(self):
                await asyncio.sleep(0)
                try:
                    return json.dumps(next(self.requests))
                except StopIteration:
                    raise servermod.WebSocketDisconnect(1000)

        async def connect(mid, chat_id=cid):
            await asyncio.wait_for(host.ws_endpoint(Socket([{'id': mid, 'type': 'chat.send', 'data': {
                'chat_id': chat_id, 'text': 'Dummy request', 'client_id': mid}}])), 1)

        try:
            await connect('first')
            await connect('second')
            await connect('refused')
            assert len(host._dispatches) == 2
            assert len(host._send_dispatches[dev.id]) == 2
            assert any(r.get('id') == 'refused' and r['data'].get('code') == 'busy' for r in replies)
            # Neither heartbeats nor another paired device share that send cap.
            await host.ws_endpoint(Socket([{'id': 'ping', 'type': 'ping'}]))
            assert any(r.get('id') == 'ping' and r['type'] == 'ok' for r in replies)
            dev = SimpleNamespace(id='other-phone', name='Other', last_seen=0, push_token=None)
            await connect('other', other)
            await until(lambda: host.db.delivery(other, 'other')['state'] == 'done')
            assert 'other-phone' not in host._send_dispatches
            assert len(host._dispatches) == 2
            release.set()
            await asyncio.wait_for(asyncio.gather(*host._dispatches), 1)
            await host.sessions.get(cid).running
            assert not host._send_dispatches
            dev.id = 'first-phone'
            await connect('after')
            if host._dispatches:
                await asyncio.wait_for(asyncio.gather(*host._dispatches), 1)
            await host.sessions.get(cid).running
            assert host.db.delivery(cid, 'after')['state'] == 'done'
            assert not host._send_dispatches
        finally:
            for task in list(host._dispatches):
                task.cancel()
            await asyncio.gather(*host._dispatches, return_exceptions=True)
            await host.sessions.detach_all()
    asyncio.run(go())


def test_missing_or_malformed_request_type_does_not_close_the_socket(rig):
    from divan import server as servermod

    async def go():
        host = rig[0]()
        dev = SimpleNamespace(id='dummy-phone', name='Dummy', last_seen=0)
        host.clients, host.conns, host.outbox, host.writers, host._dispatches = {}, {}, {}, {}, set()
        host.cfg.record = Mock()
        host.terms = SimpleNamespace(detach=Mock())
        host._auth = lambda ws: (dev, '')
        host._still_paired, host.host_info = lambda did: True, lambda: {}
        host.host_info_async = AsyncMock(return_value={})
        replies = []
        host.send_to = AsyncMock(side_effect=lambda ws, payload, **kw: replies.append(payload))
        async def writer(*args):
            await asyncio.Event().wait()
        host._writer = writer
        host.h_ping = AsyncMock(return_value={})
        bad = [{'id': 'missing'}, {'id': 'null', 'type': None}, {'id': 'list', 'type': []}]
        class Socket:
            headers, query_params = {}, {}
            client = SimpleNamespace(host='127.0.0.1')
            accept = AsyncMock()
            requests = iter(bad + [{'id': 'alive', 'type': 'ping'}])
            async def receive_text(self):
                try:
                    return json.dumps(next(self.requests))
                except StopIteration:
                    raise servermod.WebSocketDisconnect(1000)
        await host.ws_endpoint(Socket())
        assert [r['id'] for r in replies if r.get('data', {}).get('code') == 'bad_request'] == [r['id'] for r in bad]
        assert any(r.get('id') == 'alive' and r['type'] == 'ok' for r in replies)
        assert not host._dispatches
    asyncio.run(go())
