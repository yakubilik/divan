"""Native request receipts through real adapters and an in-memory CLI pipe."""
import asyncio
import json
import socket
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from claude_agent_sdk import ClaudeSDKClient

from divan import held
from divan.providers.claude import ClaudeProvider
from divan.providers.codex import CodexProvider
from divan.providers.base import ProviderConfig


@pytest.mark.parametrize('dialect', ['claude', 'codex'])
def test_native_request_receipt_survives_completion_and_next_request(tmp_path, monkeypatch, dialect):
    async def go():
        state_path = tmp_path / 'holder.json'
        monkeypatch.setattr(held, 'state_path', lambda key: state_path)
        holder = held.Holder('dummy', dialect, 'dummy', [])
        pipe = SimpleNamespace(write=Mock(), drain=AsyncMock())
        holder.proc = SimpleNamespace(pid=1, stdin=pipe)

        if dialect == 'claude':
            provider = object.__new__(ClaudeProvider)
            # Use the SDK's actual serializer without connecting a client.
            client = ClaudeSDKClient()
            client._query = SimpleNamespace(track_prompt=lambda message: message)
            client._transport = SimpleNamespace(write=holder._from_client)

            async def submit(identity):
                provider.delivery_id = identity
                await provider._query_delivery(client, 'Dummy request')

            completed = {'type': 'result'}
        else:
            provider = object.__new__(CodexProvider)
            provider._rid, provider._pending = 0, {}

            async def send(message):
                await holder._from_client(json.dumps(message))
                response = {'id': message['id'], 'result': {'turn': {'id': 'native-turn'}}}
                holder._classify_out(0, response)
                started = {'method': 'turn/started', 'params': {'turn': {'id': 'native-turn'}}}
                holder._classify_out(1, started)
                await provider._handle(response)
                await provider._handle(started)
                assert provider._turn_id == 'native-turn'
            provider._send = send

            async def submit(identity):
                provider.delivery_id = identity
                await provider._call('turn/start', {'threadId': 'dummy', 'input': []})

            completed = {'method': 'turn/completed', 'params': {'turn': {'id': 'native-turn'}}}

        first = '00000000-0000-4000-8000-000000000001'
        second = '00000000-0000-4000-8000-000000000002'
        await submit(first)
        state = json.loads(state_path.read_text())
        assert state['in_turn'] and state['delivery_ids'] == [first]
        assert state['completed_delivery_ids'] == []
        if dialect == 'codex':
            assert state['turn_id'] == 'native-turn'
        native = json.loads(pipe.write.call_args.args[0])
        assert native['uuid' if dialect == 'claude' else 'id'] == first
        holder._classify_out(1, completed)
        state = json.loads(state_path.read_text())
        assert not state['in_turn'] and state['delivery_ids'] == []
        assert state['completed_delivery_ids'] == [first]

        await submit(second)
        state = json.loads(state_path.read_text())
        assert state['in_turn'] and state['delivery_ids'] == [second]
        assert state['completed_delivery_ids'] == [first]
        holder._classify_out(2, completed)
        state = json.loads(state_path.read_text())
        assert not state['in_turn'] and state['delivery_ids'] == []
        assert state['completed_delivery_ids'] == [second]
        assert pipe.write.call_count == 2
    asyncio.run(go())


@pytest.mark.parametrize('dialect', ['claude', 'codex'])
def test_failed_pipe_write_never_records_a_receipt(tmp_path, monkeypatch, dialect):
    async def go():
        state_path = tmp_path / 'holder.json'
        monkeypatch.setattr(held, 'state_path', lambda key: state_path)
        holder = held.Holder('dummy', dialect, 'dummy', [])
        holder.proc = SimpleNamespace(pid=1, stdin=SimpleNamespace(
            write=Mock(side_effect=BrokenPipeError), drain=AsyncMock()))
        holder._save()
        message = ({'type': 'user', 'uuid': 'unclaimed', 'message': {'content': 'Dummy'}}
                   if dialect == 'claude' else {'id': 'unclaimed', 'method': 'turn/start'})
        await holder._from_client(json.dumps(message))
        state = json.loads(state_path.read_text())
        assert not state['in_turn']
        assert state['delivery_ids'] == state['completed_delivery_ids'] == []
    asyncio.run(go())


def test_codex_start_rejection_closes_only_its_request(tmp_path, monkeypatch):
    async def go():
        monkeypatch.setattr(held, 'state_path', lambda key: tmp_path / 'holder.json')
        holder = held.Holder('dummy', 'codex', 'dummy', [])
        holder.proc = SimpleNamespace(pid=1, stdin=SimpleNamespace(write=Mock(), drain=AsyncMock()))
        await holder._from_client(json.dumps({'id': 'dummy-request', 'method': 'turn/start'}))
        holder._classify_out(0, {'id': 'other-request', 'error': {'message': 'Dummy error'}})
        assert holder.in_turn
        holder._classify_out(1, {'id': 'dummy-request', 'error': {'message': 'Dummy error'}})
        assert not holder.in_turn
        assert holder.completed_delivery_ids == ['dummy-request']
    asyncio.run(go())


@pytest.mark.skipif(not held.enabled(), reason='held CLIs are unix-only')
@pytest.mark.parametrize('dialect', ['claude', 'codex'])
def test_native_receipts_cross_the_real_relay_with_a_dummy_cli(tmp_path, monkeypatch, dialect):
    async def go():
        # Some managed test environments disallow even local Unix sockets.
        # Detect that before starting any subprocess, without hiding failures
        # in the SDK, provider or holder under a broad integration-test skip.
        probe = held.held_dir() / f'receipt-{dialect}.probe'
        try:
            with socket.socket(socket.AF_UNIX) as sock:
                try:
                    sock.bind(str(probe))
                except PermissionError:
                    pytest.skip('sandbox denies local Unix socket binding')
        finally:
            probe.unlink(missing_ok=True)
        cli = Path(__file__).with_name(f'fake_{dialect}.py')
        monkeypatch.setenv(f'DIVAN_{dialect.upper()}_CLI', str(cli))
        monkeypatch.setenv('CLAUDE_AGENT_SDK_SKIP_VERSION_CHECK', '1')
        log = tmp_path / 'cli.jsonl'
        monkeypatch.setenv('FAKE_LOG', str(log))
        key = f'receipt-{dialect}'
        cfg = ProviderConfig(model='dummy', effort=None, perm_mode='bypass',
                             cwd=str(tmp_path), session_id=None, chat_id=key)
        factory = ClaudeProvider if dialect == 'claude' else CodexProvider
        first = factory(cfg, AsyncMock(), AsyncMock(return_value='allow'))
        second = factory(cfg, AsyncMock(), AsyncMock(return_value='allow'))
        first.delivery_id = '00000000-0000-4000-8000-000000000001'
        second.delivery_id = '00000000-0000-4000-8000-000000000002'
        try:
            result = await asyncio.wait_for(first.run('First dummy'), 20)
            assert not result.is_error, result.error
            state = held.read_state(key)
            assert state['completed_delivery_ids'] == [first.delivery_id]
            assert not state['in_turn']
            held.mark_detaching()
            await first.close()
            held.clear_detaching()
            await asyncio.wait_for(second.attach(False), 20)
            result = await asyncio.wait_for(second.run('Second dummy'), 20)
            assert not result.is_error, result.error
            assert held.read_state(key)['completed_delivery_ids'] == [second.delivery_id]
            messages = [json.loads(line)['obj'] for line in log.read_text().splitlines()]
            requests = [m for m in messages if m.get('type') == 'user' or m.get('method') == 'turn/start']
            assert len(requests) == 2
            assert [m.get('uuid', m.get('id')) for m in requests] == [first.delivery_id, second.delivery_id]
        finally:
            held.clear_detaching()
            await first.close()
            await second.close()
            await held.stop(key)
        assert key not in held.live_keys()
    asyncio.run(go())
