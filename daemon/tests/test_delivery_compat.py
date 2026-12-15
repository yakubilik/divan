"""Submission acknowledgements and holder ownership, with dummy transports only."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from claude_agent_sdk import ClaudeSDKClient

from divan import held
from divan.providers.base import ProviderConfig, TurnResult
from divan.providers.claude import ClaudeProvider
from divan.providers.codex import CodexProvider
from divan.providers.demo import DemoProvider
from test_delivery_review import chat, nothing, rig  # noqa: F401


@pytest.mark.parametrize('dialect', ['claude', 'codex', 'demo'])
@pytest.mark.parametrize('phase', ['before', 'after', 'complete', 'new-note', 'reply-error'])
def test_skills_acknowledgement_belongs_to_the_send(rig, monkeypatch, dialect, phase):
    async def go():
        host = rig[0]()
        session = host.sessions.get(chat(host))
        cfg = ProviderConfig('dummy', None, 'ask', '/tmp', None)
        factory = {'claude': ClaudeProvider, 'codex': CodexProvider, 'demo': DemoProvider}[dialect]
        provider = factory(cfg, nothing, AsyncMock(return_value='deny'))
        session.provider = provider
        provider.skills_note = 'DUMMY SKILLS NOTE'
        sent = []
        first = True

        async def accepted(prompt):
            sent.append(prompt)
            if first and phase == 'new-note':
                provider.skills_note = 'NEW DUMMY NOTE'
            if first and phase == 'after':
                await session.interrupt()

        async def finish(*args):
            if first and phase == 'reply-error':
                raise RuntimeError('Dummy reply failed after submission')
            return TurnResult(None, None, {}, 1, 1)

        if dialect == 'claude':
            client = ClaudeSDKClient()
            client._query = SimpleNamespace(track_prompt=lambda message: message)
            async def write(line):
                await accepted(json.loads(line)['message']['content'])
            client._transport = SimpleNamespace(write=write)
            client.interrupt = AsyncMock()
            client.disconnect = AsyncMock()
            provider._client = client
            provider._ensure_client = AsyncMock(return_value=client)
            provider._drain = finish
        elif dialect == 'codex':
            provider._ensure = AsyncMock()
            async def write(message):
                await accepted(message['params']['input'][0]['text'])
                await provider._handle({'id': message['id'], 'result': {'turn': {'id': 'dummy'}}})
            provider._send = write
            provider._finish_turn = finish
        else:
            monkeypatch.setattr('divan.providers.demo._TICK_S', 0)
            async def emit(*args):
                if not sent or not first:
                    await accepted('first\n\nDUMMY SKILLS NOTE' if first else 'second')
                if first and phase == 'reply-error':
                    raise RuntimeError('Dummy reply failed after submission')
            provider.emit = emit

        try:
            if phase == 'before':
                session._stopped.set()
            if phase == 'reply-error':
                with pytest.raises(RuntimeError, match='Dummy reply failed'):
                    await session._run_provider('first\n\nDUMMY SKILLS NOTE', None)
            else:
                await session._run_provider('first\n\nDUMMY SKILLS NOTE', None)
            if phase == 'before':
                assert not sent
                assert provider.skills_note == 'DUMMY SKILLS NOTE'
                assert provider.skills_told is None
                assert provider.submitted_delivery_id is None
            else:
                assert provider.skills_told == 'DUMMY SKILLS NOTE'
                assert provider.skills_note == ('NEW DUMMY NOTE' if phase == 'new-note' else None)
                assert provider.submitted_delivery_id == provider.delivery_id
            previous_id = provider.delivery_id
            first = False
            session._stopped.clear()
            # Exercise the actual prompt assembly for the next turn.
            await session._turn('second', None)
            assert provider.delivery_id != previous_id
            if dialect != 'demo':
                expected_note = ('DUMMY SKILLS NOTE' if phase == 'before'
                                 else 'NEW DUMMY NOTE' if phase == 'new-note' else None)
                assert sent[-1] == 'second' + ('\n\n' + expected_note if expected_note else '')
            assert provider.skills_note is None
        finally:
            await session.close()
    asyncio.run(go())


@pytest.mark.parametrize('dialect', ['claude', 'codex'])
@pytest.mark.parametrize('uses_holder', [False, True])
@pytest.mark.parametrize('detach', [False, True])
def test_close_owns_only_the_transport_it_started(tmp_path, monkeypatch, dialect, uses_holder, detach):
    async def go():
        cfg = ProviderConfig('dummy', None, 'ask', '/tmp', None, chat_id='owned-dummy')
        factory = ClaudeProvider if dialect == 'claude' else CodexProvider
        provider = factory(cfg, nothing, nothing)
        stop = AsyncMock(return_value=True)
        monkeypatch.setattr(held, 'stop', stop)
        monkeypatch.setattr(held, 'enabled', lambda: uses_holder)
        monkeypatch.setattr(held, 'held_dir', lambda: tmp_path)
        if detach:
            held.mark_detaching()
        # Config alone is never ownership, including a second close after detach.
        await provider.close()
        stop.assert_not_awaited()
        if dialect == 'claude':
            client = SimpleNamespace(connect=AsyncMock(), disconnect=AsyncMock(side_effect=RuntimeError('Dummy teardown failure')))
            monkeypatch.setattr('divan.providers.claude.ClaudeSDKClient', lambda **kw: client)
            provider._prepare = AsyncMock()
            provider._options = lambda fresh: SimpleNamespace(env={held.ENV_KEY: cfg.chat_id} if uses_holder else {})
            provider._client = await provider._connect()
        else:
            proc = SimpleNamespace(returncode=None, terminate=Mock(), wait=AsyncMock())
            monkeypatch.setenv('DIVAN_CODEX_CLI', '/dummy-cli')
            monkeypatch.setattr(asyncio, 'create_subprocess_exec', AsyncMock(return_value=proc))
            provider.attach_agent = AsyncMock()
            provider._read_loop = AsyncMock()
            provider._read_stderr = AsyncMock()
            provider._send = AsyncMock()
            provider._call = AsyncMock(return_value={'thread': {'id': 'dummy-thread'}})
            await provider._ensure()
        # Mutable settings/capabilities are not evidence about the open transport.
        cfg.chat_id = 'unrelated-dummy'
        monkeypatch.setattr(held, 'enabled', lambda: not uses_holder)
        await provider.close()
        await provider.close()
        if uses_holder and not detach:
            stop.assert_awaited_once_with('owned-dummy')
        else:
            stop.assert_not_awaited()
    asyncio.run(go())


def test_stop_waits_for_holder_cleanup_after_cli_exit(tmp_path, monkeypatch):
    async def go():
        sock = tmp_path / 'dummy.sock'
        sock.touch()
        monkeypatch.setattr(held, 'sock_path', lambda key: sock)
        eof = asyncio.Event()
        async def readline():
            eof.set()
            return b''
        writer = SimpleNamespace(write=Mock(), drain=AsyncMock(), close=Mock(), wait_closed=AsyncMock())
        monkeypatch.setattr(asyncio, 'open_unix_connection', AsyncMock(return_value=(SimpleNamespace(readline=readline), writer)))
        stopping = asyncio.create_task(held.stop('dummy', timeout=1))
        await eof.wait()
        await asyncio.sleep(0)
        assert not stopping.done()
        sock.unlink()
        assert await stopping
        writer.close.assert_called_once()
        writer.wait_closed.assert_awaited_once()
    asyncio.run(go())


@pytest.mark.parametrize('dialect', ['claude', 'codex'])
@pytest.mark.parametrize('phase', ['before', 'after', 'complete'])
def test_skills_delivery_through_dummy_cli_subprocess(rig, tmp_path, monkeypatch, dialect, phase):
    from pathlib import Path
    from divan.providers import claude as claude_mod

    async def go():
        host = rig[0]()
        session = host.sessions.get(chat(host))
        cli = Path(__file__).with_name(f'fake_{dialect}.py')
        log = tmp_path / 'dummy.jsonl'
        monkeypatch.setenv('FAKE_LOG', str(log))
        monkeypatch.setenv('CLAUDE_AGENT_SDK_SKIP_VERSION_CHECK', '1')
        monkeypatch.setenv(f'DIVAN_{dialect.upper()}_CLI', str(cli))
        monkeypatch.setattr(claude_mod.accounts, 'share_memory', lambda *args: None)
        cfg = ProviderConfig('dummy', None, 'bypass', str(tmp_path), None,
                             account_home=str(tmp_path / 'account'))
        factory = ClaudeProvider if dialect == 'claude' else CodexProvider
        provider = factory(cfg, nothing, AsyncMock(return_value='allow'))
        session.provider = provider
        provider.skills_note = 'DUMMY SKILLS NOTE'
        if dialect == 'claude':
            options = provider._options
            def dummy_options(fresh=True):
                opts = options(fresh)
                opts.cli_path = str(cli)
                return opts
            provider._options = dummy_options
            ensure = provider._ensure_client
            async def connect(*args, **kwargs):
                client = await ensure(*args, **kwargs)
                if phase == 'before':
                    session._stopped.set()
                return client
            provider._ensure_client = connect
            query = provider._query_delivery
            async def submit(*args):
                await query(*args)
                if phase == 'after':
                    await session.interrupt()
            provider._query_delivery = submit
        else:
            ensure = provider._ensure
            async def connect():
                await ensure()
                if phase == 'before':
                    session._stopped.set()
            provider._ensure = connect
            send = provider._send
            async def submit(message):
                await send(message)
                if message.get('method') == 'turn/start' and phase == 'after':
                    await session.interrupt()
            provider._send = submit
        try:
            await asyncio.wait_for(session._turn('first', None), 10)
            messages = [json.loads(line)['obj'] for line in log.read_text().splitlines()]
            requests = [m for m in messages if m.get('type') == 'user' or m.get('method') == 'turn/start']
            assert len(requests) == (0 if phase == 'before' else 1)
            if requests:
                request = requests[0]
                assert request.get('uuid', request.get('id')) == provider.delivery_id
                text = (request['message']['content'] if dialect == 'claude'
                        else request['params']['input'][0]['text'])
                assert text == 'first\n\nDUMMY SKILLS NOTE'
                assert provider.skills_note is None
                assert provider.skills_told == 'DUMMY SKILLS NOTE'
            else:
                assert provider.skills_note == 'DUMMY SKILLS NOTE'
                assert provider.skills_told is None
        finally:
            await session.close()
        pids = {json.loads(line)['pid'] for line in log.read_text().splitlines()}
        assert pids and all(not held._alive(pid) for pid in pids)
    asyncio.run(go())


@pytest.mark.parametrize('bind_fails', [False, True])
def test_holder_reaps_its_dummy_child_and_cleans_state(tmp_path, monkeypatch, bind_fails):
    import sys

    async def go():
        monkeypatch.setattr(held, 'held_dir', lambda: tmp_path)
        holder = held.Holder('dummy-child', 'claude', 'dummy',
                             [sys.executable, '-c', 'import sys; sys.stdin.read()'])
        ready = asyncio.Event()
        closed = asyncio.Event()
        class Listener:
            def close(self):
                closed.set()
            async def wait_closed(self):
                await closed.wait()
        async def listen(*args, path, **kwargs):
            if bind_fails:
                raise PermissionError('Dummy bind failure')
            held.sock_path(holder.key).touch()
            ready.set()
            return Listener()
        monkeypatch.setattr(asyncio, 'start_unix_server', listen)
        running = asyncio.create_task(holder.run())
        try:
            if bind_fails:
                with pytest.raises(PermissionError, match='Dummy bind failure'):
                    await running
            else:
                await ready.wait()
                # A connected relay must not keep an explicitly stopped holder alive.
                holder.writer = SimpleNamespace(write=Mock(), drain=AsyncMock(), close=Mock())
                await asyncio.wait_for(holder.stop('dummy test'), 2)
                await asyncio.wait_for(running, 2)
                assert holder.writer is None
                assert not held.sock_path(holder.key).exists()
                assert not held.state_path(holder.key).exists()
        finally:
            if holder.proc and holder.proc.returncode is None:
                holder.proc.kill()
                await holder.proc.wait()
            running.cancel()
            await asyncio.gather(running, return_exceptions=True)
        assert holder.proc.returncode is not None
        assert not held._alive(holder.proc.pid)
    asyncio.run(go())


@pytest.mark.parametrize('dialect', ['claude', 'codex'])
def test_failed_submission_cannot_reuse_an_old_acknowledgement(rig, dialect):
    async def go():
        host = rig[0]()
        session = host.sessions.get(chat(host))
        cfg = ProviderConfig('dummy', None, 'ask', '/tmp', None)
        factory = ClaudeProvider if dialect == 'claude' else CodexProvider
        provider = factory(cfg, nothing, nothing)
        session.provider = provider
        provider.submitted_delivery_id = 'previous-dummy-delivery'
        provider.skills_told = 'PREVIOUS NOTE'
        provider.skills_note = 'NEW NOTE'
        if dialect == 'claude':
            client = SimpleNamespace(query=AsyncMock(side_effect=BrokenPipeError), disconnect=AsyncMock())
            provider._ensure_client = AsyncMock(return_value=client)
        else:
            provider._ensure = AsyncMock()
            provider._send = AsyncMock(side_effect=BrokenPipeError)
        try:
            result = await session._run_provider('first\n\nNEW NOTE', None)
            assert result.is_error
            assert provider.submitted_delivery_id is None
            assert provider.skills_note == 'NEW NOTE'
            assert provider.skills_told == 'PREVIOUS NOTE'
        finally:
            await session.close()
    asyncio.run(go())
