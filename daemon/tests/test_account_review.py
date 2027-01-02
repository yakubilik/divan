"""Account selection regressions with dummy credentials and in-memory providers."""
import asyncio
import json
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from divan import accounts as acct, pool, session as sessions
from divan.config import Config
from divan.db import DB
from divan.providers.base import QUOTA_HOLD_S, ProviderConfig, TurnResult
from divan.providers.codex import CodexError, CodexProvider
from divan.server import Server
from divan.session import ChatSession

REFRESH_ACCOUNT = acct.refresh
KEYCHAIN_DELETE = acct._keychain_delete
KEYCHAIN_EXISTS = acct._keychain_exists


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setattr(acct.subprocess, 'run', Mock(side_effect=AssertionError('No real CLI')))
    monkeypatch.setattr(acct, '_keychain_read', Mock(return_value=None))
    monkeypatch.setattr(acct, '_keychain_delete', Mock())
    monkeypatch.setattr(acct, '_keychain_exists', Mock(return_value=False))
    monkeypatch.setattr(acct, 'check_api_key', Mock(return_value=(False, 'Dummy rejection')))
    monkeypatch.setattr(acct, 'verify_signed_in', Mock(return_value=(False, 'Dummy rejection')))
    monkeypatch.setattr(acct, 'refresh', lambda a: a)
    monkeypatch.setattr(sessions.preamble, 'build', lambda *args, **kwargs: '')
    monkeypatch.setattr(Path, 'home', lambda: tmp_path)


@pytest.fixture
def host(tmp_path):
    s = object.__new__(Server)
    s.db = DB(tmp_path / 'db.sqlite')
    s.cfg = SimpleNamespace(demo=False, save=Mock(), devices={}, host_name='mac')
    s._alerts = set()
    s.accounts = {a.id: a for a in [
        acct.Account('default-claude', 'claude', 'Built-in', logged_in=True),
        acct.Account('a', 'claude', 'First', home=str(tmp_path / 'a'), logged_in=True),
        acct.Account('b', 'claude', 'Second', home=str(tmp_path / 'b'), logged_in=True),
    ]}
    s.limits = {}
    s._usage_asked = {}
    s._live_checked = {}
    s.sessions = SimpleNamespace(sessions={}, peek=lambda cid: s.sessions.sessions.get(cid))
    s.pool = pool.Pool(pool.Settings(enabled=True, use_overage='never'), lambda: s.accounts, s._limit_rows)
    s.broadcast = AsyncMock()
    s._save_accounts = Mock()
    s.send_to = AsyncMock()
    s.logins = {}
    yield s
    s.db._c.close()


def chat_session(host, tmp_path, account='a'):
    chat = host.db.create_chat(provider='claude', model='dummy', cwd=str(tmp_path),
                               account_id=account, provider_session_id='dummy-resume', title='Dummy')
    s = ChatSession(chat, host.db, Config(), host.broadcast, AsyncMock())
    s._recap_now = Mock()
    s._rename_if_due = Mock()
    s._review_if_due = Mock()
    host.sessions.sessions[chat['id']] = s
    return chat, s


def codex(tmp_path):
    return CodexProvider(ProviderConfig(model='dummy', effort=None, perm_mode='suggest',
                         cwd=str(tmp_path), session_id=None), AsyncMock(), AsyncMock())


def block(host, aid='a', reset=None):
    host.limits[aid] = {'five_hour': {'window': 'five_hour', 'utilization': 1.0,
                                     'status': 'rejected', 'resets_at': reset}}


def test_resolved_codex_home_reaches_spawn(monkeypatch, tmp_path):
    async def go():
        moved = tmp_path / 'moved'
        monkeypatch.setenv('CODEX_HOME', str(tmp_path / 'inherited'))
        monkeypatch.setenv('DIVAN_CODEX_HOME', str(moved))
        p = codex(tmp_path)
        p.cfg.account_env = acct.default_accounts()[1].env()
        p.attach_agent = AsyncMock()
        p._read_loop = AsyncMock()
        p._read_stderr = AsyncMock()
        p._call = AsyncMock(side_effect=[{}, {'thread': {'id': 'dummy-thread'}}])
        p._send = AsyncMock()
        spawn = AsyncMock(return_value=SimpleNamespace())
        monkeypatch.setattr('divan.providers.codex.asyncio.create_subprocess_exec', spawn)
        monkeypatch.setattr('divan.providers.codex.tools.find_cli', lambda _: '/dummy/codex')
        await p._ensure()
        await asyncio.gather(p._reader, p._stderr_reader)
        assert spawn.call_args.kwargs['env']['CODEX_HOME'] == str(moved)
        p.cfg.account_home = str(tmp_path / 'explicit')
        assert p._env()['CODEX_HOME'] == p.cfg.account_home
        monkeypatch.delenv('DIVAN_CODEX_HOME')
        p.cfg.account_home = None
        p.cfg.account_env = acct.default_accounts()[1].env()
        assert 'CODEX_HOME' not in p._env()
    asyncio.run(go())


def test_block_without_reset_never_runs_provider(host, tmp_path):
    async def go():
        chat, s = chat_session(host, tmp_path)
        host.accounts = {'a': host.accounts['a']}
        block(host)
        s.pool_pick = host._pool_pick
        p = SimpleNamespace(run=AsyncMock(), close=AsyncMock())
        s._make_provider = Mock(return_value=p)
        assert isinstance(await host._pool_pick(chat), pool.Stop)
        await s.send('Dummy message', None)
        await s.running
        p.run.assert_not_awaited()
        assert host.db.get_chat(chat['id'])['status'] == 'idle'
        assert any(e['event'] == 'pool.exhausted' for e in host.db.events(chat['id']))
    asyncio.run(go())


def test_wait_limit_and_picker_failure_cannot_bypass_block(host, tmp_path):
    async def go():
        chat, s = chat_session(host, tmp_path)
        plan = pool.Wait(123, True)
        s._wait_for_reset = AsyncMock(return_value=True)
        s.pool_pick = AsyncMock(return_value=plan)
        s.queued.append(('Queued dummy', []))
        assert await s._settle(chat, plan, 'limit') is None
        assert s._wait_for_reset.await_count == sessions.MAX_WAITS
        assert not s.queued
        s.pool_pick = AsyncMock(side_effect=RuntimeError('Dummy failure'))
        await s._pool_before_turn(chat)
        assert isinstance(s._pending_wait, pool.Stop)
        assert await s._settle(chat, plan, 'limit') is None
        s.pool_pick = AsyncMock(return_value=None)
        assert await s._settle(chat, plan, 'limit') == chat
        s.pool_pick = AsyncMock(return_value='b')
        assert (await s._settle(chat, plan, 'limit'))['account_id'] == 'b'
    asyncio.run(go())


@pytest.mark.parametrize('outcome', ['stop', 'wait_exhausted', 'wait_reset', 'wait_switch'])
def test_queued_send_settles_pool_before_running(host, tmp_path, outcome):
    async def go():
        chat, s = chat_session(host, tmp_path)
        started, finish_first = asyncio.Event(), asyncio.Event()
        waiting, reset = asyncio.Event(), asyncio.Event()
        calls = []

        async def run(account, prompt, attachments):
            calls.append((account, prompt))
            if len(calls) == 1:
                started.set()
                await finish_first.wait()
            return TurnResult('dummy-resume', None, None, 1, 1)

        def provider(current):
            return SimpleNamespace(
                run=lambda prompt, attachments: run(current['account_id'], prompt, attachments),
                steer=AsyncMock(return_value=False), has_pending=lambda: False, close=AsyncMock())

        async def wait(until, stay):
            waiting.set()
            await reset.wait()
            if outcome == 'wait_reset':
                s.pool_pick.return_value = None
            elif outcome == 'wait_switch':
                s.pool_pick.return_value = 'b'
            return True

        s._make_provider = provider
        s.pool_pick = AsyncMock(return_value=None)
        s._wait_for_reset = AsyncMock(side_effect=wait)
        try:
            assert not await s.send('First dummy message', None)
            await asyncio.wait_for(started.wait(), 1)
            assert await s.send('Second dummy message', None)
            s.pool_pick.return_value = pool.Stop() if outcome == 'stop' else pool.Wait(123, True)
            finish_first.set()
            if outcome != 'stop':
                await asyncio.wait_for(waiting.wait(), 1)
                assert calls == [('a', 'First dummy message')]
                assert s.is_busy()
                reset.set()
            await asyncio.wait_for(s.running, 1)
            events = host.db.events(chat['id'])
            if outcome in {'stop', 'wait_exhausted'}:
                assert calls == [('a', 'First dummy message')]
                assert any(e['event'] == 'pool.exhausted' for e in events)
                assert not s.queued
                if outcome == 'wait_exhausted':
                    assert s._wait_for_reset.await_count == sessions.MAX_WAITS
            else:
                assert len(calls) == 2
                assert calls[1][0] == ('b' if outcome == 'wait_switch' else 'a')
                assert calls[1][1].endswith('Second dummy message')
                assert not any(e['event'] == 'pool.exhausted' for e in events)
            started_events = [c.args[0] for c in host.broadcast.await_args_list
                              if c.args[0]['event'] == 'turn.started']
            assert len(started_events) == len(calls)
            assert len([e for e in events if e['event'] == 'message.user']) == 2
            assert s._pending_wait is None
            assert host.db.get_chat(chat['id'])['status'] == 'idle'
        finally:
            if s.running and not s.running.done():
                s.running.cancel()
                await asyncio.gather(s.running, return_exceptions=True)
            if s.provider:
                await s.provider.close()
    asyncio.run(go())


def test_quota_follows_provider_after_chat_account_change(host, tmp_path):
    async def go():
        chat, s = chat_session(host, tmp_path)
        # No CLI starts: only construct the provider and deliver its dummy report.
        p = s._build_provider(chat)
        s.provider = p
        s.is_busy = lambda: True
        host.db.update_chat(chat['id'], account_id='b', provider='codex')
        await p.emit('limits', {'window': 'five_hour', 'status': 'rejected', 'utilization': 1.0}, False)
        event = host.broadcast.call_args.args[0]
        assert event['data']['account_id'] == 'a'
        assert event['data']['provider'] == 'claude'
        assert host._remember_limits(event) == 'a'
        assert 'a' in host.db.load_limits() and 'b' not in host.db.load_limits()
        assert host._sessions_on('a') == [s]
        assert host._sessions_on('b') == []
        s.handover = AsyncMock()
        await host._pool_sweep('a')
        s.handover.assert_awaited_once_with(None, 'limit')
    asyncio.run(go())


def test_credential_refresh_keeps_running_turn_under_quota_control(host, tmp_path):
    async def go():
        chat, s = chat_session(host, tmp_path)
        provider = s._build_provider(chat)
        provider.interrupt = AsyncMock()
        provider.close = AsyncMock()
        s.provider = provider
        s.is_busy = lambda: True
        assert host._sessions_on('a') == [s]

        await host._refresh_account_chats('a')
        provider.interrupt.assert_not_awaited()
        provider.close.assert_not_awaited()
        s._remember_session('claude:a', 'dummy-late-resume')
        assert host.db.get_chat(chat['id'])['provider_session_id'] is None
        assert 'claude:a' not in json.loads(host.db.get_chat(chat['id'])['session_ids'])

        await provider.emit('limits', {'window': 'five_hour', 'status': 'rejected',
                                       'utilization': 1.0}, False)
        event = host.broadcast.call_args.args[0]
        assert host._remember_limits(event) == 'a'
        assert host.pool.state('a', 'claude').blocked
        await host._pool_sweep('a')
        provider.interrupt.assert_awaited_once()
        assert s._handover == (None, 'limit')
        assert host._sessions_on('a') == [s]
        assert host._sessions_on('b') == []
        await s.close()
        assert host._sessions_on('a') == []
    asyncio.run(go())


@pytest.mark.parametrize('flow', ['key', 'import'])
def test_rejected_credentials_leave_chats_and_account_untouched(host, tmp_path, monkeypatch, flow):
    async def go():
        chat, s = chat_session(host, tmp_path)
        before = host.db.get_chat(chat['id'])
        a = host.accounts['a']
        path = acct._cred_path(a)
        path.parent.mkdir()
        path.write_text(json.dumps({'claudeAiOauth': {'accessToken': 'dummy-old'}}))
        original = path.read_bytes()
        s.reconfigure = AsyncMock()
        host._release_chats = AsyncMock(side_effect=AssertionError('Must retain bindings'))
        if flow == 'key':
            await host.h_account_login(None, {'account_id': 'a', 'method': 'api_key', 'api_key': 'dummy-invalid'}, None)
            assert host.send_to.call_args.args[1]['data']['ok'] is False
        else:
            result = await host.h_account_import(SimpleNamespace(tunnel=False, name='Dummy'),
                        {'account_id': 'a', 'credentials': {'claudeAiOauth': {'accessToken': 'dummy-invalid'}}})
            assert result['verified'] is False
        assert host.accounts['a'] is a
        assert path.read_bytes() == original
        assert host.db.get_chat(chat['id']) == before
        s.reconfigure.assert_not_awaited()
        assert host.db.quota_generation('a') == 0
        host._save_accounts.assert_not_called()
    asyncio.run(go())


@pytest.mark.parametrize('flow', ['key', 'import'])
def test_validated_credentials_refresh_without_unbinding(host, tmp_path, monkeypatch, flow):
    async def go():
        chat, s = chat_session(host, tmp_path)
        before = host.db.get_chat(chat['id'])
        s.reconfigure = AsyncMock()
        monkeypatch.setattr(acct, 'check_api_key', Mock(return_value=(True, '')))
        staged = []
        def verify(candidate):
            assert candidate.home != host.accounts['a'].home
            staged.append(Path(candidate.home))
            acct._write_credentials(candidate, {'claudeAiOauth': {'accessToken': 'dummy-renewed'}})
            return True, ''
        monkeypatch.setattr(acct, 'verify_signed_in', verify)
        if flow == 'key':
            await host.h_account_login(None, {'account_id': 'a', 'method': 'api_key', 'api_key': 'dummy-valid'}, None)
            assert host.accounts['a'].api_key == 'dummy-valid'
        else:
            result = await host.h_account_import(SimpleNamespace(tunnel=False, name='Dummy'),
                        {'account_id': 'a', 'credentials': {'claudeAiOauth': {'accessToken': 'dummy-new'}}})
            assert result['verified'] is True
            assert acct.export_credentials(host.accounts['a'])['claudeAiOauth']['accessToken'] == 'dummy-renewed'
            assert not staged[0].exists()
        after = host.db.get_chat(chat['id'])
        assert after['account_id'] == before['account_id']
        assert host.db.quota_generation('a') == 1
        assert after['provider_session_id'] is None
        assert host.accounts['a'].home == str(tmp_path / 'a')
        s.reconfigure.assert_awaited_once_with(invalidated_owner='claude:a')
    asyncio.run(go())


@pytest.mark.parametrize('accepted', [False, True])
def test_browser_login_resets_sessions_before_announcing_success(host, tmp_path, monkeypatch, accepted):
    async def go():
        chat, s = chat_session(host, tmp_path)
        host.captchas = None
        login = SimpleNamespace(start=AsyncMock(), needs_code=False)
        factory = Mock(return_value=login)
        monkeypatch.setattr(acct, 'LoginSession', factory)
        await host.h_account_login(None, {'account_id': 'a', 'method': 'oauth'}, None)

        async def announced(ws, event):
            saved = host.db.get_chat(chat['id'])
            assert saved['provider_session_id'] == (None if accepted else 'dummy-resume')
            assert saved['account_id'] == 'a'

        host.send_to = announced
        if accepted:
            await factory.call_args.kwargs['install'](replace(host.accounts['a']),
                {'claudeAiOauth': {'accessToken': 'dummy-new'}})
        await factory.call_args.args[1]('account.login.done', {'ok': accepted})
        assert host.db.quota_generation('a') == int(accepted)
    asyncio.run(go())


def test_failed_oauth_validation_does_not_mutate_account(monkeypatch, tmp_path):
    a = acct.Account('a', 'claude', 'Dummy', home=str(tmp_path / 'active'), api_key='dummy-old', logged_in=True)
    seen = []
    def reject(candidate):
        seen.append(candidate)
        assert candidate is not a and candidate.home != a.home
        assert a.api_key == 'dummy-old'
        return False, 'Dummy rejection'
    monkeypatch.setattr(acct, 'verify_signed_in', reject)
    returned, ok, _ = acct.login_with_key(a, 'sk-ant-oat-x')
    assert not ok and returned is a and a.api_key == 'dummy-old' and a.logged_in
    assert not Path(seen[0].home).exists()


@pytest.mark.parametrize('outcome', ['success', 'rejected', 'error', 'cancelled'])
def test_candidate_keychain_is_cleaned_or_retained_for_recovery(monkeypatch, tmp_path, outcome):
    a = acct.Account('a', 'claude', 'Dummy', home=str(tmp_path / 'active'), api_key='dummy-old')
    kept = {acct.keychain_service(a): 'dummy-active', acct.KEYCHAIN_SERVICE: 'dummy-default',
            acct.keychain_service(replace(a, home=str(tmp_path / 'other'))): 'dummy-other'}
    keychain = dict(kept)
    staged = []
    renewed = {'claudeAiOauth': {'accessToken': 'dummy-renewed', 'expiresAt': 99}}

    def verify(candidate):
        staged.append(Path(candidate.home))
        keychain[acct.keychain_service(candidate)] = json.dumps(renewed)
        if outcome == 'error':
            raise RuntimeError('Dummy validation failure')
        if outcome == 'cancelled':
            raise asyncio.CancelledError()
        return outcome == 'success', 'Dummy rejection'

    def security(argv, **kwargs):
        service = argv[3]
        if argv[1] == 'find-generic-password':
            return SimpleNamespace(returncode=0 if service in keychain else 44)
        assert argv[:3] == ['security', 'delete-generic-password', '-s']
        assert service not in kept or (outcome == 'success' and service == acct.keychain_service(a))
        return SimpleNamespace(returncode=0 if keychain.pop(service, None) else 44)

    monkeypatch.setattr(acct.sys, 'platform', 'darwin')
    monkeypatch.setattr(acct, '_keychain_read', keychain.get)
    monkeypatch.setattr(acct, '_keychain_delete', KEYCHAIN_DELETE)
    monkeypatch.setattr(acct, '_keychain_exists', KEYCHAIN_EXISTS)
    monkeypatch.setattr(acct.subprocess, 'run', security)
    monkeypatch.setattr(acct, 'verify_signed_in', verify)
    if outcome in ('error', 'cancelled'):
        with pytest.raises(RuntimeError if outcome == 'error' else asyncio.CancelledError):
            acct.verified_import(a, renewed)
    else:
        result, ok, _ = acct.verified_import(a, renewed)
        assert ok is (outcome == 'success')
        assert result.home == a.home
        if ok:
            assert json.loads(acct._cred_path(a).read_text()) == renewed
    if outcome == 'success':
        kept.pop(acct.keychain_service(a))
    if outcome in ('error', 'cancelled'):
        assert staged[0].exists()
        candidate = replace(a, home=str(staged[0]))
        assert acct.export_credentials(candidate) == renewed
        assert keychain.pop(acct.keychain_service(candidate)) == json.dumps(renewed)
    else:
        assert not staged[0].exists()
    assert keychain == kept


def test_candidate_cleanup_failure_prevents_install(monkeypatch, tmp_path):
    a = acct.Account('a', 'claude', 'Dummy', home=str(tmp_path / 'active'))
    original = {'claudeAiOauth': {'accessToken': 'dummy-old'}}
    acct._write_credentials(a, original)
    present = set()
    def verify(candidate):
        present.add(acct.keychain_service(candidate))
        return True, ''
    monkeypatch.setattr(acct, 'verify_signed_in', verify)
    monkeypatch.setattr(acct, '_keychain_exists', lambda service: service in present)
    monkeypatch.setattr(acct, '_keychain_delete', KEYCHAIN_DELETE)
    monkeypatch.setattr(acct.sys, 'platform', 'darwin')
    monkeypatch.setattr(acct.subprocess, 'run', Mock(return_value=SimpleNamespace(returncode=1)))
    with pytest.raises(acct.Err, match='stored sign-in could not be removed'):
        acct.verified_import(a, {'claudeAiOauth': {'accessToken': 'dummy-new'}})
    assert acct.export_credentials(a) == original


def test_codex_structured_auth_failures_and_usage_reset(tmp_path):
    async def go():
        p = codex(tmp_path)
        p._ensure = AsyncMock()
        p.close = AsyncMock()
        usage = {'last': {'inputTokens': 7, 'outputTokens': 3, 'totalTokens': 10}}
        async def turn(method, params):
            assert method == 'turn/start'
            await p._notification('thread/tokenUsage/updated', {'tokenUsage': usage})
            await p._notification('turn/completed', {'turn': {'status': 'completed'}})
            return {'turn': {'id': 'dummy'}}
        p._call = turn
        assert (await p.run('First')).usage['total_tokens'] == 10
        async def no_usage(method, params):
            await p._notification('turn/completed', {'turn': {'status': 'completed'}})
            return {'turn': {'id': 'dummy'}}
        p._call = no_usage
        assert (await p.run('Second')).usage is None
        for info, auth in [('unauthorized', True), ('usageLimitExceeded', False),
                           ('activeTurnNotSteerable', False),
                           ({'httpConnectionFailed': {'httpStatusCode': 401}}, True),
                           ({'httpConnectionFailed': {'httpStatusCode': 402}}, False),
                           ({'httpConnectionFailed': {'httpStatusCode': 429}}, False),
                           ({'httpConnectionFailed': {'httpStatusCode': 503}}, False)]:
            err = {'message': 'Dummy error', 'codexErrorInfo': info}
            p._ensure = AsyncMock(side_effect=CodexError(err))
            assert (await p.run('Startup')).auth_failed is auth
            p._ensure = AsyncMock()
            p._call = AsyncMock(side_effect=CodexError(err))
            assert (await p.run('Request')).auth_failed is auth
            async def failed(method, params):
                await p._notification('error', {'error': err, 'willRetry': False})
                await p._notification('turn/completed', {'turn': {'status': 'failed', 'error': err}})
                return {}
            p._call = failed
            assert (await p.run('Turn')).auth_failed is auth
        p._call = no_usage
        assert not (await p.run('Recovered')).auth_failed
    asyncio.run(go())


@pytest.mark.parametrize('refused', ['in the turn', 'at the request'])
def test_a_spent_codex_sign_in_is_recorded_and_skipped_until_it_resets(host, tmp_path, refused):
    async def go():
        host.accounts['cx'] = acct.Account('cx', 'codex', 'Codex', home=str(tmp_path / 'cx'),
                                           logged_in=True, created_at=1)
        host.accounts['cy'] = acct.Account('cy', 'codex', 'Other', home=str(tmp_path / 'cy'),
                                           logged_in=True, created_at=2)
        p = codex(tmp_path)

        async def emit(kind, data, persist):
            if kind == 'limits':     # what the session does with a provider's report
                host._remember_limits({'event': 'limits', 'data': {**data, 'account_id': 'cx'}})
        p.emit = emit
        p._ensure = AsyncMock()
        p.close = AsyncMock()
        now = time.time()
        week = now + 3 * 86400
        err = {'message': "You've hit your usage limit. Try again later.", 'codexErrorInfo': 'usageLimitExceeded'}

        async def in_the_turn(method, params):
            await p._notification('account/rateLimits/updated', {'rateLimits': {
                'limitId': 'codex',
                'primary': {'usedPercent': 40, 'windowDurationMins': 300, 'resetsAt': int(now) + 3600},
                'secondary': {'usedPercent': 100, 'windowDurationMins': 10080, 'resetsAt': int(week)}}})
            await p._notification('error', {'error': err, 'willRetry': False})
            await p._notification('turn/completed', {'turn': {'status': 'failed', 'error': err}})
            return {'turn': {'id': 'dummy'}}
        p._call = in_the_turn if refused == 'in the turn' else AsyncMock(side_effect=CodexError(err))
        result = await p.run('Dummy')
        assert result.is_error and sessions.LIMIT_BLIP_RE.search(result.error)
        # Its own reset where Codex said when; an hour where it did not.
        back = int(week) if refused == 'in the turn' else now + QUOTA_HOLD_S
        st = host.pool.state('cx', 'codex')
        assert st.blocked and abs(st.until - back) < 5, st
        assert host.pool.candidates('codex') == ['cy']
        assert host.db.load_limits()['cx']           # written down, not only in memory
        assert not host.pool.state('cx', 'codex', back + 60).blocked
    asyncio.run(go())


def test_rpc_preserves_structured_auth_failure(tmp_path):
    async def go():
        p = codex(tmp_path)
        future = asyncio.get_running_loop().create_future()
        p._pending[1] = future
        await p._handle({'id': 1, 'error': {'message': 'Dummy refusal', 'data': {'codexErrorInfo': 'unauthorized'}}})
        with pytest.raises(CodexError) as caught:
            await future
        assert caught.value.auth_failed
    asyncio.run(go())


def test_codex_auth_failure_reaches_session_recovery(host, tmp_path, monkeypatch):
    async def go():
        chat, s = chat_session(host, tmp_path)
        host.db.update_chat(chat['id'], provider='codex')
        chat = host.db.get_chat(chat['id'])
        monkeypatch.setattr(sessions, 'AUTH_RETRY_DELAY_S', 0)
        p = codex(tmp_path)
        p._ensure = AsyncMock(side_effect=CodexError({'codexErrorInfo': 'unauthorized'}))
        s.provider = p
        failed = await p.run('Dummy')
        s.live_account = AsyncMock(return_value='b')
        async def swap(current):
            s._provider_owner = s._session_owner(current)
            s.provider = SimpleNamespace(run=AsyncMock(return_value=(
                TurnResult('dummy', None, None, 1, 1) if current['account_id'] == 'b' else failed)))
        s._swap_provider = swap
        result, owner = await s._past_auth_failure(failed, 'codex:a', 'Dummy', 'Dummy', None)
        assert not result.is_error and owner == 'codex:b'
        assert host.db.get_chat(chat['id'])['account_id'] == 'b'
    asyncio.run(go())


def test_api_keys_are_never_an_automatic_fallback(host):
    async def go():
        a = host.accounts['a']
        host.accounts = {'a': a, 'b': replace(a, id='b', api_key='dummy-metered', plan='api')}
        block(host)
        host._signed_in = AsyncMock(return_value=True)
        assert host.pool.candidates('claude', {'a'}) == []
        assert isinstance(await host._pool_plan('claude', 'a'), pool.Stop)
        assert await host._first_signed_in('claude', {'a'}) is None
        # Selecting a metered account explicitly is not an automatic fallback.
        assert await host._pool_pick({'provider': 'claude', 'account_id': 'b'}) is None
        assert host._account('b', 'claude') is host.accounts['b']
        # There is no switch that turns automatic API use on.
        await host.h_pool_set(None, {'allow_api_fallback': True})
        assert 'allow_api_fallback' not in host.cfg.pool
        assert isinstance(await host._pool_plan('claude', 'a'), pool.Stop)
        host.accounts['b'] = replace(a, id='b', api_key='sk-ant-oat-x', plan='subscription')
        assert host.pool.candidates('claude', {'a'}) == ['b']
        block(host, 'b')
        assert await host._first_signed_in('claude', {'a'}) is None
    asyncio.run(go())


@pytest.mark.parametrize('success', [False, True])
def test_codex_key_login_stages_before_replacing_credentials(monkeypatch, tmp_path, success):
    a = acct.Account('c', 'codex', 'Dummy', home=str(tmp_path / 'active'), logged_in=True)
    acct._write_credentials(a, {'OPENAI_API_KEY': 'dummy-old'})
    monkeypatch.setattr(acct, 'check_api_key', Mock(return_value=(True, '')))
    monkeypatch.setattr(acct.tools, 'find_cli', lambda _: '/dummy/codex')
    staged = []
    def run(argv, **kwargs):
        home = Path(kwargs['env']['CODEX_HOME'])
        staged.append(home)
        assert home != Path(a.home)
        assert acct.export_credentials(a) == {'OPENAI_API_KEY': 'dummy-old'}
        (home / 'auth.json').write_text(json.dumps({'OPENAI_API_KEY': 'dummy-new'}))
        return SimpleNamespace(returncode=0 if success else 1, stderr='', stdout='Dummy failure')
    monkeypatch.setattr(acct.subprocess, 'run', run)
    result, ok, _ = acct.login_with_key(a, 'dummy-new')
    assert ok is success
    assert acct.export_credentials(a)['OPENAI_API_KEY'] == ('dummy-new' if success else 'dummy-old')
    assert not staged[0].exists()
    if success:
        assert result.id == a.id and result.home == a.home and result.plan == 'api'
    else:
        assert result is a


def test_codex_login_status_identifies_metered_accounts(monkeypatch, tmp_path):
    a = acct.Account('c', 'codex', 'Dummy', home=str(tmp_path))
    monkeypatch.setattr(acct.tools, 'find_cli', lambda _: '/dummy/codex')
    monkeypatch.setattr(acct.subprocess, 'run', Mock(return_value=SimpleNamespace(
        stdout='', stderr='Logged in using an API key', returncode=0)))
    REFRESH_ACCOUNT(a)
    assert a.logged_in and a.plan == 'api'
    candidates = pool.Pool(pool.Settings(), lambda: {'c': a}, lambda _: [])
    assert candidates.candidates('codex') == []
    assert pool.Pool(pool.Settings(use_overage='account'), lambda: {'c': a},
                     lambda _: []).candidates('codex') == []


def test_successful_credential_refresh_leaves_running_turn_intact(host, tmp_path):
    async def go():
        chat, s = chat_session(host, tmp_path)
        provider = SimpleNamespace(close=AsyncMock(), interrupt=AsyncMock())
        s.provider = provider
        s._provider_owner = s._session_owner(chat)
        s.is_busy = lambda: True
        await host._refresh_account_chats('a')
        assert s.dirty and s.provider is provider
        provider.close.assert_not_awaited()
        provider.interrupt.assert_not_awaited()
        assert host.db.get_chat(chat['id'])['provider_session_id'] is None
        s._remember_session('claude:a', 'dummy-late-resume')
        assert host.db.get_chat(chat['id'])['provider_session_id'] is None
        assert 'claude:a' not in json.loads(host.db.get_chat(chat['id'])['session_ids'])
        s.is_busy = lambda: False
        await host._refresh_account_chats('a')
        provider.close.assert_awaited_once()
        assert s.provider is None
    asyncio.run(go())


def test_credential_replacement_forgets_cached_sessions_in_inactive_chats(host, tmp_path):
    async def go():
        active, s = chat_session(host, tmp_path)
        inactive, other = chat_session(host, tmp_path, account='b')
        other.reconfigure = AsyncMock()
        for chat in (active, inactive):
            host.db.update_chat(chat['id'], archived=1, session_ids=json.dumps({
                'claude:a': 'dummy-stale', 'claude:b': 'dummy-other', 'codex:c': 'dummy-codex'}))
        await host._refresh_account_chats('a')
        for chat in (active, inactive):
            saved = host.db.get_chat(chat['id'])
            assert json.loads(saved['session_ids']) == {'claude:b': 'dummy-other', 'codex:c': 'dummy-codex'}
            assert saved['archived'] == 1 and saved['account_id'] == chat['account_id']
        assert host.db.get_chat(active['id'])['provider_session_id'] is None
        assert host.db.get_chat(inactive['id'])['provider_session_id'] == 'dummy-resume'
        other.reconfigure.assert_not_awaited()
    asyncio.run(go())


def test_signin_clears_sessions_without_reordering_or_announcing_archived(host, tmp_path):
    async def go():
        listed, s = chat_session(host, tmp_path)
        archived, _ = chat_session(host, tmp_path)
        s.reconfigure = AsyncMock()
        stale = json.dumps({'claude:a': 'dummy-stale', 'claude:b': 'dummy-other'})
        host.db.update_chat(listed['id'], session_ids=stale)
        host.db.update_chat(archived['id'], archived=1, session_ids=stale)
        before = {c: host.db.get_chat(c)['updated_at'] for c in (listed['id'], archived['id'])}
        await host._refresh_account_chats('a')
        for cid, at in before.items():
            saved = host.db.get_chat(cid)
            assert json.loads(saved['session_ids']) == {'claude:b': 'dummy-other'}
            assert not saved['provider_session_id']
            assert saved['updated_at'] == at
        announced = [c.args[0]['chat_id'] for c in host.broadcast.await_args_list
                     if c.args[0]['event'] == 'chat.updated']
        assert announced == [listed['id']]
        s.reconfigure.assert_awaited_once_with(invalidated_owner='claude:a')
    asyncio.run(go())


def test_replacement_during_turn_replays_chat_history_to_new_identity(host, tmp_path):
    async def go():
        chat, s = chat_session(host, tmp_path)
        started, finish = asyncio.Event(), asyncio.Event()
        calls = []

        async def run_first(text, attachments):
            started.set()
            await finish.wait()
            await s.emit('message.assistant', {'text': 'The previous result is ready.'}, True)
            return TurnResult('dummy-old-resume', None, None, None, None, False)

        async def run_next(text, attachments):
            calls.append(text)
            return TurnResult('dummy-new-resume', None, None, None, None, False)

        old = SimpleNamespace(run=run_first, steer=AsyncMock(return_value=False), close=AsyncMock(),
                              has_pending=lambda: False, interrupt=AsyncMock())
        new = SimpleNamespace(run=run_next, close=AsyncMock(), has_pending=lambda: False,
                              interrupt=AsyncMock())
        snapshots = []

        def build(current):
            snapshots.append(current)
            return old if len(snapshots) == 1 else new

        s._make_provider = build
        await s.send('Do the first step.', None)
        await started.wait()
        await host._refresh_account_chats('a')
        assert await s.send('Continue with the next step.', None)
        old.close.assert_not_awaited()
        finish.set()
        await s.running
        assert len(snapshots) == 2 and snapshots[1]['provider_session_id'] is None
        assert 'Do the first step.' in calls[0]
        assert 'The previous result is ready.' in calls[0]
        assert calls[0].endswith('Continue with the next step.')
        saved = host.db.get_chat(chat['id'])
        assert saved['provider_session_id'] == 'dummy-new-resume'
        assert json.loads(saved['session_ids'])['claude:a'] == 'dummy-new-resume'
        await s.close()
    asyncio.run(go())


@pytest.mark.parametrize('auth', [False, True])
def test_credential_replacement_during_retry_uses_fresh_context(host, tmp_path, monkeypatch, auth):
    async def go():
        chat, s = chat_session(host, tmp_path)
        host.db.append_event(chat['id'], 'message.assistant', {'text': 'Earlier result.'})
        s._provider_owner = 'claude:a'
        s.is_busy = lambda: True

        async def delay(seconds):
            await host._refresh_account_chats('a')
            return True

        monkeypatch.setattr(sessions.asyncio, 'sleep', delay)
        s._retry_delay = delay
        s._swap_provider = AsyncMock()
        s.provider = SimpleNamespace(run=AsyncMock(return_value=TurnResult('dummy-new', None, None, None, None, False)))
        refused = TurnResult(None, None, None, None, None, True, 'Usage limit', auth_failed=auth)
        if auth:
            await s._past_auth_failure(refused, 'claude:a', 'Continue.', 'Continue.', None)
        else:
            await s._past_limit_blip(refused, 'claude:a', 'Continue.', None)
        assert s._swap_provider.call_args.args[0]['provider_session_id'] is None
        assert 'Earlier result.' in s.provider.run.call_args.args[0]
    asyncio.run(go())


@pytest.mark.parametrize('auth', [False, True])
def test_retries_obey_pool_blocks_before_reopening_provider(host, tmp_path, monkeypatch, auth):
    async def go():
        chat, s = chat_session(host, tmp_path)
        host.accounts = {'a': host.accounts['a']}
        host.limits['a'] = {'five_hour': {'window': 'five_hour', 'status': 'allowed', 'utilization': 0.9}}
        assert host.pool.state('a', 'claude').blocked
        s.pool_pick = host._pool_pick
        s._swap_provider = AsyncMock()
        monkeypatch.setattr(sessions, 'LIMIT_BLIP_DELAY_S', 0)
        monkeypatch.setattr(sessions, 'AUTH_RETRY_DELAY_S', 0)
        result = TurnResult(None, None, None, None, None, True, 'Usage limit', auth_failed=auth)
        if auth:
            await s._past_auth_failure(result, 'claude:a', 'Dummy', 'Dummy', None)
        else:
            await s._past_limit_blip(result, 'claude:a', 'Dummy', None)
        s._swap_provider.assert_not_awaited()
        assert s._handover == (None, 'limit')
    asyncio.run(go())


@pytest.mark.parametrize('refresh', [False, True])
@pytest.mark.parametrize('progress', ['none', 'partial', 'continuation'])
@pytest.mark.parametrize('resumable', [False, True])
def test_killed_turn_recovery_keeps_identity_and_progress(host, tmp_path, monkeypatch,
                                                        refresh, progress, resumable):
    async def go():
        chat, s = chat_session(host, tmp_path)
        host.accounts['a'].provider = 'codex'
        s.resolve_account = lambda current: (host.accounts[current['account_id']].home, {})
        host.db.update_chat(chat['id'], provider='codex',
                            provider_session_id='dummy-resume' if resumable else None)
        host.db.append_event(chat['id'], 'message.assistant', {'text': 'Earlier result.'})
        other = host.db.create_chat(provider='codex', model='dummy', cwd=str(tmp_path))
        host.db.append_event(other['id'], 'message.assistant', {'text': 'Unrelated secret context.'})
        files = [{'path': str(tmp_path / 'input.png'), 'type': 'image'}]
        calls, builds = [], []

        async def run(text, attachments):
            calls.append((len(builds), text, attachments))
            if len(calls) == 1:
                if progress == 'partial':
                    await s.provider.emit('message.assistant', {'text': 'First action completed.'}, True)
                if refresh:
                    host.accounts['a'].home = str(tmp_path / 'replacement')
                    await host._refresh_account_chats('a')
                return TurnResult('old-session' if resumable else None,
                                  None, None, None, None, True, killed=True)
            if refresh:
                saved = host.db.get_chat(chat['id'])
                assert saved['provider_session_id'] is None
                assert 'old-session' not in saved['session_ids']
            return TurnResult('new-session', None, None, None, None)

        def build(config, emit, approval):
            builds.append(config)
            return SimpleNamespace(run=run, run_continuation=lambda: run(None, None),
                                   emit=emit, close=AsyncMock(), interrupt=AsyncMock(), has_pending=lambda: False)

        monkeypatch.setitem(sessions.PROVIDERS, 'codex', build)
        s._run_provider = AsyncMock(wraps=s._run_provider)
        if progress == 'continuation':
            s.provider = s._build_provider(host.db.get_chat(chat['id']))
            await s._on_idle_output()
        else:
            await s.send('Complete the requested action.', files)
        await s.running
        assert len(calls) == 2
        assert s._run_provider.await_count == (1 if progress == 'continuation' else 2)
        assert len(builds) == (2 if refresh else 1)
        _, prompt, attachments = calls[1]
        if refresh:
            assert builds[1].session_id is None
            assert builds[1].account_home == str(tmp_path / 'replacement')
        if refresh or not resumable:
            assert 'Earlier result.' in prompt
            assert 'Unrelated secret context.' not in prompt
            if progress == 'none':
                assert prompt.endswith('Complete the requested action.')
                assert prompt.count('Complete the requested action.') == 1
                assert attachments == files
            else:
                assert prompt.endswith(sessions.REVIVE_PROMPT)
                assert attachments is None
                if progress == 'partial':
                    assert 'First action completed.' in prompt
                    assert 'Complete the requested action.' in prompt
        else:
            assert prompt == sessions.REVIVE_PROMPT
            assert attachments is None
        saved = host.db.get_chat(chat['id'])
        assert saved['provider_session_id'] == 'new-session'
        assert json.loads(saved['session_ids']) == {'codex:a': 'new-session'}
        await s.close()
    asyncio.run(go())


@pytest.mark.parametrize('sent', [True, False])
def test_turn_that_lost_the_network_waits_for_it_and_carries_on(host, tmp_path, monkeypatch, sent):
    async def go():
        chat, s = chat_session(host, tmp_path)
        host.db.update_chat(chat['id'], provider='codex')
        files = [{'path': str(tmp_path / 'input.png'), 'type': 'image'}]
        calls, probes = [], iter([False, False, True])

        def build(config, emit, approval):
            p = SimpleNamespace(emit=emit, close=AsyncMock(), interrupt=AsyncMock(), has_pending=lambda: False)

            async def run(text, attachments):
                calls.append((text, attachments))
                if len(calls) == 1:
                    if sent:
                        p.submitted_delivery_id = p.delivery_id
                    return TurnResult('old-session', None, None, None, None, True,
                                      "API Error: Can't reach the API server (ENOTFOUND)")
                return TurnResult('old-session', None, None, None, None)
            p.run = run
            return p

        monkeypatch.setitem(sessions.PROVIDERS, 'codex', build)
        monkeypatch.setattr(sessions, '_online', AsyncMock(side_effect=lambda: next(probes)))
        monkeypatch.setattr(sessions, 'NET_POLL_S', 0)
        await s.send('Complete the requested action.', files)
        await s.running
        assert len(calls) == 2
        # a message the tool never took is sent again; one it took is in the session
        assert calls[1] == ((sessions.NET_PROMPT, None) if sent else calls[0])
        types = [e['event'] for e in host.db.events(chat['id'])]
        assert 'turn.done' in types and 'turn.error' not in types
        await s.close()
    asyncio.run(go())


@pytest.mark.parametrize('policy', ['blocked', 'pinned', 'move'])
@pytest.mark.parametrize('progress', [False, True])
def test_killed_turn_recovery_obeys_pool(host, tmp_path, monkeypatch, policy, progress):
    async def go():
        chat, s = chat_session(host, tmp_path)
        host.accounts = {k: replace(v, provider='codex') for k, v in host.accounts.items()
                         if k == 'a' or (policy == 'move' and k == 'b')}
        host.db.update_chat(chat['id'], provider='codex', pool_pinned=int(policy == 'pinned'))
        host._fresh_usage = AsyncMock()
        s.pool_pick, s.pool_next = host._pool_pick, host._pool_next
        files = [{'path': str(tmp_path / 'input.png'), 'type': 'image'}]
        calls = []

        async def run(text, attachments):
            calls.append((s._provider_owner, text, attachments))
            if len(calls) == 1:
                if progress:
                    await s.provider.emit('message.assistant', {'text': 'First action completed.'}, True)
                block(host)
                return TurnResult('old-session', None, None, None, None, True, killed=True)
            return TurnResult('new-session', None, None, None, None)

        monkeypatch.setitem(sessions.PROVIDERS, 'codex', lambda config, emit, approval: SimpleNamespace(
            run=run, emit=emit, close=AsyncMock(), interrupt=AsyncMock(), has_pending=lambda: False))
        await s.send('Complete the requested action.', files)
        await s.running
        assert len(calls) == (1 if policy == 'blocked' else 2)
        if policy == 'move':
            assert calls[1][0] == 'codex:b'
            if progress:
                assert calls[1][1].endswith(sessions.HANDOVER_NOTE)
                assert 'First action completed.' in calls[1][1]
                assert calls[1][2] is None
            else:
                assert calls[1][1].endswith('Complete the requested action.')
                assert calls[1][2] == files
        elif policy == 'pinned':
            assert calls[1] == ('codex:a', sessions.REVIVE_PROMPT, None)
        else:
            assert any(e['event'] == 'pool.exhausted' for e in host.db.events(chat['id']))
        await s.close()
    asyncio.run(go())


@pytest.mark.parametrize('flow', ['direct', 'verified'])
@pytest.mark.parametrize('failure', [None, 'file', 'keychain'])
@pytest.mark.parametrize('old_file', [False, True])
def test_import_replaces_cli_preferred_identity_safely(monkeypatch, tmp_path, flow, failure, old_file):
    a = acct.Account('a', 'claude', 'Dummy', home=str(tmp_path / 'active'))
    old = {'claudeAiOauth': {'accessToken': 'dummy-old', 'expiresAt': 999}}
    new = {'claudeAiOauth': {'accessToken': 'dummy-new', 'expiresAt': 1}}
    if old_file:
        acct._write_credentials(a, old)
    target = acct.keychain_service(a)
    keychain = {target: json.dumps(old), acct.KEYCHAIN_SERVICE: 'dummy-unrelated'}

    def security(argv, **kwargs):
        assert argv[0] == 'security' and '-w' not in argv
        assert not any('dummy-' in arg for arg in argv)
        service = argv[3]
        if argv[1] == 'find-generic-password':
            return SimpleNamespace(returncode=0 if service in keychain else 44)
        assert argv[1] == 'delete-generic-password'
        if service == target and failure == 'keychain':
            return SimpleNamespace(returncode=1)
        return SimpleNamespace(returncode=0 if keychain.pop(service, None) else 44)

    monkeypatch.setattr(acct.sys, 'platform', 'darwin')
    monkeypatch.setattr(acct, '_keychain_delete', KEYCHAIN_DELETE)
    monkeypatch.setattr(acct, '_keychain_read', keychain.get)
    monkeypatch.setattr(acct, '_keychain_exists', KEYCHAIN_EXISTS)
    monkeypatch.setattr(acct.subprocess, 'run', security)
    monkeypatch.setattr(acct, 'verify_signed_in', Mock(return_value=(True, '')))
    real_replace = acct.os.replace

    def install(src, dst):
        if failure == 'file' and Path(dst) == acct._cred_path(a):
            raise PermissionError('Dummy file lock')
        return real_replace(src, dst)

    monkeypatch.setattr(acct.os, 'replace', install)
    operation = acct.import_credentials if flow == 'direct' else acct.verified_import
    if failure:
        with pytest.raises(acct.Err):
            operation(a, new)
        assert json.loads(keychain[target]) == old
        assert acct._cred_path(a).exists() is old_file
        if old_file:
            assert json.loads(acct._cred_path(a).read_text()) == old
        failure = None
        operation(a, new)  # A retry after unlocking succeeds.
    else:
        operation(a, new)
    effective = keychain.get(target) or acct._cred_path(a).read_text()
    assert json.loads(effective) == new
    assert keychain == {acct.KEYCHAIN_SERVICE: 'dummy-unrelated'}
    assert list(Path(a.home).iterdir()) == [acct._cred_path(a)]


@pytest.mark.parametrize('store', ['file', 'keychain'])
@pytest.mark.parametrize('flow', ['sign-in', 'import'])
def test_signing_in_again_keeps_the_accounts_mcp_sign_ins(monkeypatch, tmp_path, store, flow):
    a = acct.Account('a', 'claude', 'Dummy', home=str(tmp_path / 'active'))
    servers = {'dummy-server|0a1b': {'serverName': 'dummy-server', 'accessToken': 'dummy-mcp'}}
    old = {'claudeAiOauth': {'accessToken': 'dummy-old', 'expiresAt': 1}, 'mcpOAuth': servers}
    new = {'claudeAiOauth': {'accessToken': 'dummy-new', 'expiresAt': 2}}
    keychain = {}
    if store == 'file':
        acct._write_credentials(a, old)
    else:
        keychain[acct.keychain_service(a)] = json.dumps(old)
    monkeypatch.setattr(acct, '_keychain_read', keychain.get)
    monkeypatch.setattr(acct, '_keychain_exists', lambda service: service in keychain)
    monkeypatch.setattr(acct, '_keychain_delete', lambda service: keychain.pop(service, None))
    monkeypatch.setattr(acct, 'verify_signed_in', Mock(return_value=(True, '')))
    if flow == 'sign-in':
        acct._install_credentials(a, new)      # what a finished browser sign-in installs
    else:
        acct.verified_import(a, new)
    stored = json.loads(acct._cred_path(a).read_text())
    assert stored['claudeAiOauth'] == new['claudeAiOauth'] and stored['mcpOAuth'] == servers
    assert not keychain and acct.export_credentials(a) == new


@pytest.mark.parametrize('key', ['sk-ant-oat-dummy', 'dummy-api-key'])
@pytest.mark.parametrize('outcome', ['success', 'rejected', 'error', 'cancelled'])
def test_environment_key_validation_does_not_access_keychain(monkeypatch, tmp_path, key, outcome):
    a = acct.Account('a', 'claude', 'Dummy', home=str(tmp_path / 'active'))
    staged = []

    def validate(candidate):
        if isinstance(candidate, acct.Account):
            staged.append(Path(candidate.home))
        if outcome == 'error':
            raise RuntimeError('Dummy failure')
        if outcome == 'cancelled':
            raise asyncio.CancelledError()
        return outcome == 'success', 'Dummy rejection'

    monkeypatch.setattr(acct.sys, 'platform', 'darwin')
    monkeypatch.setattr(acct, '_keychain_delete', KEYCHAIN_DELETE)
    # The real lookup too: on a locked Keychain it raises, so a guarded
    # cleanup on this path would still turn an accepted key into a failure.
    monkeypatch.setattr(acct, '_keychain_exists', KEYCHAIN_EXISTS)
    security = Mock(return_value=SimpleNamespace(returncode=1))  # Locked Keychain.
    monkeypatch.setattr(acct.subprocess, 'run', security)
    monkeypatch.setattr(acct, 'verify_signed_in', validate)
    monkeypatch.setattr(acct, 'check_api_key', lambda value, provider: validate(value))
    if outcome in ('error', 'cancelled'):
        with pytest.raises(RuntimeError if outcome == 'error' else asyncio.CancelledError):
            acct.login_with_key(a, key)
    else:
        result, ok, _ = acct.login_with_key(a, key)
        assert ok is (outcome == 'success')
        assert result.api_key == (key if ok else None)
    security.assert_not_called()
    assert all(not home.exists() for home in staged)


@pytest.mark.parametrize('refusal', ['auth', 'unconfirmed_limit', 'confirmed_limit'])
@pytest.mark.parametrize('switch', [False, True])
@pytest.mark.parametrize('silent', [False, True])
def test_rejected_retry_delivers_original_message_and_attachments(host, tmp_path, monkeypatch, refusal, switch, silent):
    async def go():
        chat, s = chat_session(host, tmp_path)
        host.db.append_event(chat['id'], 'message.assistant', {'text': 'Earlier context.'})
        plan = 'b' if switch else pool.Wait(123, True)
        s.pool_pick = AsyncMock(side_effect=[None, None] if refusal == 'confirmed_limit' else [None, plan, None])
        if refusal == 'confirmed_limit':
            s._windows_allow = lambda _account: False
        s.pool_next = AsyncMock(return_value=plan)
        s._wait_for_reset = AsyncMock(return_value=True)
        monkeypatch.setattr(sessions, 'LIMIT_BLIP_DELAY_S', 0)
        monkeypatch.setattr(sessions, 'AUTH_RETRY_DELAY_S', 0)
        failed = TurnResult(None, None, None, None, None, True, 'Usage limit', auth_failed=refusal == 'auth')
        provider = SimpleNamespace(run=AsyncMock(side_effect=[failed,
            TurnResult('dummy-new', None, None, None, None, False)]),
            close=AsyncMock(), has_pending=lambda: False, interrupt=AsyncMock())
        s._make_provider = Mock(return_value=provider)
        attachments = [{'path': '/dummy/image.png', 'kind': 'image'}]
        await s.send('Inspect this exact image.', attachments, silent=silent)
        await s.running
        assert provider.run.await_count == 2
        prompt, sent = provider.run.call_args.args
        assert prompt.endswith('Inspect this exact image.')
        assert sent == attachments
        assert (sessions.RESUME_NOTE not in prompt and sessions.HANDOVER_NOTE not in prompt)
        if switch:
            assert 'Earlier context.' in prompt
        assert host.db.get_chat(chat['id'])['account_id'] == ('b' if switch else 'a')
        await s.close()
    asyncio.run(go())


@pytest.mark.parametrize('confirmed', [False, True])
@pytest.mark.parametrize('switch', [False, True])
@pytest.mark.parametrize('output', ['text.delta', 'message.assistant', 'tool.use', 'continuation', 'interrupt'])
def test_limit_after_work_resumes_without_replaying_request(host, tmp_path, monkeypatch, confirmed, switch, output):
    async def go():
        chat, s = chat_session(host, tmp_path)
        plan = 'b' if switch else pool.Wait(123, True)
        s.pool_pick = AsyncMock(return_value=None)
        s.pool_next = AsyncMock(return_value=plan)
        s._wait_for_reset = AsyncMock(return_value=True)
        s._windows_allow = lambda _account: not confirmed
        monkeypatch.setattr(sessions, 'LIMIT_BLIP_DELAY_S', 0)
        failed = TurnResult('dummy-resume', None, None, None, None, True, 'Usage limit')
        ok = TurnResult('dummy-new', None, None, None, None, False)

        async def run(prompt, attachments):
            if provider.run.await_count > 1:
                return ok
            if output == 'continuation':
                return ok
            if output == 'interrupt':
                await s.handover()
            else:
                await provider.emit(output, {'text': 'First step completed.', 'id': 'dummy-tool',
                                             'tool': 'Bash', 'input': {'command': 'dummy-action'}}, True)
            return failed

        provider = SimpleNamespace(run=AsyncMock(side_effect=run),
            run_continuation=AsyncMock(return_value=failed), close=AsyncMock(),
            has_pending=lambda: output == 'continuation' and not provider.run_continuation.await_count,
            interrupt=AsyncMock())

        def make_provider(config, emit, approval):
            provider.emit = emit
            return provider

        monkeypatch.setitem(sessions.PROVIDERS, 'claude', make_provider)
        await s.send('Perform the action once.', [{'path': '/dummy/image.png', 'kind': 'image'}])
        await s.running
        assert provider.run.await_count == 2
        prompt, sent = provider.run.call_args.args
        blip = output == 'continuation' and not confirmed
        expected = sessions.REVIVE_PROMPT if blip else sessions.HANDOVER_NOTE if switch else sessions.RESUME_NOTE
        assert prompt.endswith(expected)
        assert sent is None
        assert s.pool_next.await_count == (0 if blip else 1)
        if output == 'continuation':
            provider.run_continuation.assert_awaited_once()
        await s.close()
    asyncio.run(go())


@pytest.mark.parametrize('failure', ['locked', 'timeout'])
def test_import_does_not_mutate_stores_when_keychain_metadata_is_unavailable(monkeypatch, tmp_path, failure):
    a = acct.Account('a', 'claude', 'Dummy', home=str(tmp_path / 'active'))
    old = {'claudeAiOauth': {'accessToken': 'dummy-old'}}
    acct._write_credentials(a, old)
    monkeypatch.setattr(acct.sys, 'platform', 'darwin')
    monkeypatch.setattr(acct, '_keychain_exists', KEYCHAIN_EXISTS)
    security = Mock(return_value=SimpleNamespace(returncode=1))
    if failure == 'timeout':
        security.side_effect = acct.subprocess.TimeoutExpired('security', 15)
    monkeypatch.setattr(acct.subprocess, 'run', security)
    with pytest.raises(acct.Err, match='could not be checked'):
        acct.import_credentials(a, {'claudeAiOauth': {'accessToken': 'dummy-new'}})
    assert json.loads(acct._cred_path(a).read_text()) == old
    acct._keychain_delete.assert_not_called()
    assert security.call_args.args[0][:2] == ['security', 'find-generic-password']


def test_absent_native_candidate_does_not_need_keychain_deletion(monkeypatch, tmp_path):
    a = acct.Account('a', 'claude', 'Dummy', home=str(tmp_path / 'active'))
    monkeypatch.setattr(acct.sys, 'platform', 'darwin')
    monkeypatch.setattr(acct, '_keychain_exists', KEYCHAIN_EXISTS)
    security = Mock(return_value=SimpleNamespace(returncode=44))
    monkeypatch.setattr(acct.subprocess, 'run', security)
    with acct._signin_home(a) as home:
        assert Path(home).is_dir()
    assert not Path(home).exists()
    acct._keychain_delete.assert_not_called()


def test_imported_identity_releases_quota_wait_and_durable_limits(host, tmp_path, monkeypatch):
    import time

    async def go():
        chat, s = chat_session(host, tmp_path)
        host.accounts = {'a': host.accounts['a']}
        host.accounts['a'].detail = 'old@example.invalid'
        monkeypatch.setattr(acct, 'refresh', lambda a: setattr(a, 'detail', 'new@example.invalid') or a)
        monkeypatch.setattr(acct, 'verify_signed_in', lambda a: (True, ''))
        now = time.time()
        host._remember_limits({'data': {'account_id': 'a', 'window': 'five_hour',
            'status': 'rejected', 'utilization': 1.0, 'resets_at': now + 3600}})
        host._usage_asked['a'] = now
        s.pool_pick = host._pool_pick
        s.is_busy = lambda: True
        wait = asyncio.create_task(s._settle(chat, await host._pool_pick(chat), 'limit'))
        try:
            while s._wake is None:
                await asyncio.sleep(0)
            result = await host.h_account_import(SimpleNamespace(tunnel=False, name='Dummy'),
                {'account_id': 'a', 'credentials': {'claudeAiOauth': {'accessToken': 'dummy-new'}}})
            assert result['verified']
            assert not host.pool.state('a', 'claude').blocked
            assert 'a' not in host._usage_asked
            resumed = await asyncio.wait_for(wait, 1)
            assert resumed['account_id'] == 'a'
            restarted = DB(tmp_path / 'db.sqlite')
            try:
                assert 'a' not in restarted.load_limits()
                host.limits = restarted.load_limits()
                assert await host._pool_pick(resumed) is None
            finally:
                restarted._c.close()
        finally:
            wait.cancel()
            await asyncio.gather(wait, return_exceptions=True)
    asyncio.run(go())


@pytest.mark.parametrize('same_identity', [False, True])
def test_imported_identity_discards_inflight_usage_poll(host, tmp_path, monkeypatch, same_identity):
    import threading
    from divan import usage

    async def go():
        host.accounts['a'].detail = 'old@example.invalid'
        monkeypatch.setattr(acct, 'refresh', lambda a: setattr(a, 'detail',
            'old@example.invalid' if same_identity else 'new@example.invalid') or a)
        monkeypatch.setattr(acct, 'verify_signed_in', lambda a: (True, ''))
        host._sweep_later = Mock()
        started, release = threading.Event(), threading.Event()
        def read(a):
            started.set()
            assert release.wait(5)
            return [{'window': 'five_hour', 'utilization': 1.0, 'resets_at': 9e9}]
        monkeypatch.setattr(usage, 'read', read)
        poll = asyncio.create_task(host._fresh_usage('a'))
        try:
            assert await asyncio.to_thread(started.wait, 1)
            await host.h_account_import(SimpleNamespace(tunnel=False, name='Dummy'),
                {'account_id': 'a', 'credentials': {'claudeAiOauth': {'accessToken': 'dummy-new'}}})
            host._remember_limits({'data': {'account_id': 'a', 'window': 'five_hour',
                                            'status': 'allowed', 'utilization': 0.1}})
        finally:
            release.set()
            await poll
        assert host.limits['a']['five_hour']['utilization'] == 0.1
        assert host.db.load_limits()['a']['five_hour']['utilization'] == 0.1
    asyncio.run(go())


@pytest.mark.parametrize('same_identity', [False, True])
@pytest.mark.parametrize('pinned', [False, True])
def test_replacement_routes_overlapping_provider_limits(host, tmp_path, monkeypatch, same_identity, pinned):
    async def go():
        host.cfg.office = False
        host.outbox = {}
        host.talk = SimpleNamespace(observe=Mock())
        host._presence = None
        host._sweeps = set()
        chat, old = chat_session(host, tmp_path)
        old.provider = old._build_provider(chat)
        old.provider.interrupt = AsyncMock()
        old.is_busy = lambda: True
        host.db.update_chat(chat['id'], pool_pinned=pinned)
        host.accounts['a'].detail = 'old@example.invalid'
        monkeypatch.setattr(acct, 'refresh', lambda a: setattr(a, 'detail',
            'old@example.invalid' if same_identity else 'new@example.invalid') or a)
        monkeypatch.setattr(acct, 'verify_signed_in', lambda a: (True, ''))
        host._remember_limits({'data': {'account_id': 'a', 'window': 'five_hour',
                                        'status': 'allowed', 'utilization': 0.2}})
        previous = host._quota_identity(host.accounts['a'])
        host.accounts['a'] = acct.refresh(replace(host.accounts['a']))
        host._replace_account_quota('a', previous)
        await host._refresh_account_chats('a')
        newer_chat, newer = chat_session(host, tmp_path)
        newer.provider = newer._build_provider(newer_chat)
        newer.provider.interrupt = AsyncMock()
        newer.is_busy = lambda: True
        async def report(session, utilization):
            await session.provider.emit('limits', {'window': 'five_hour',
                'status': 'rejected' if utilization == 1 else 'allowed',
                'utilization': utilization}, False)
            event = host.broadcast.call_args.args[0]
            host.talk.observe.reset_mock()
            await Server.broadcast(host, event)
            await asyncio.gather(*host._sweeps)
            assert host.talk.observe.call_count == (0 if session is old else 1)
        await report(newer, 0.1)
        await report(old, 1.0)
        assert not host.pool.state('a', 'claude').blocked
        assert host.db.load_limits()['a']['five_hour']['utilization'] == 0.1
        assert old.provider.interrupt.await_count == (0 if pinned else 1)
        assert newer.provider.interrupt.await_count == 0
        if not same_identity and not pinned:
            assert await host._pool_next_for(chat) == 'a'
        old._handover = newer._handover = None
        old.provider.interrupt.reset_mock()
        newer.provider.interrupt.reset_mock()
        await report(newer, 1.0)
        assert newer.provider.interrupt.await_count == 1
        assert old.provider.interrupt.await_count == (1 if same_identity and not pinned else 0)
        await report(old, 0.2)
        assert host.pool.state('a', 'claude').blocked
        assert host.db.load_limits()['a']['five_hour']['utilization'] == 1.0
    asyncio.run(go())


def test_same_identity_relogin_keeps_quota_and_fresh_reads_control_old_turn(host, tmp_path, monkeypatch):
    import time
    from divan import usage

    async def go():
        chat, s = chat_session(host, tmp_path)
        s.provider = s._build_provider(chat)
        s.provider.interrupt = AsyncMock()
        s.is_busy = lambda: True
        host.accounts['a'].detail = 'same@example.invalid'
        monkeypatch.setattr(acct, 'verify_signed_in', lambda a: (True, ''))
        host._remember_limits({'data': {'account_id': 'a', 'window': 'five_hour',
                                        'status': 'rejected', 'utilization': 1.0}})
        host._usage_asked['a'] = time.time()
        await host.h_account_list(None, {})
        assert host.db.quota_generation('a') == 0
        assert host.pool.state('a', 'claude').blocked
        assert 'a' in host._usage_asked
        host._replace_account_quota('a', host._quota_identity(host.accounts['a']))
        await host._refresh_account_chats('a')
        assert host.db.quota_generation('a') == 1
        assert host.pool.state('a', 'claude').blocked
        assert host.db.load_limits()['a']['five_hour']['status'] == 'rejected'
        assert 'a' not in host._usage_asked
        host._sweeps = set()
        monkeypatch.setattr(usage, 'read', lambda a: [
            {'window': 'five_hour', 'utilization': 0.1, 'resets_at': 9e9}])
        await host._fresh_usage('a')
        await asyncio.gather(*host._sweeps)
        assert not host.pool.state('a', 'claude').blocked
        s.provider.interrupt.assert_not_awaited()
        host._usage_asked.clear()
        monkeypatch.setattr(usage, 'read', lambda a: [
            {'window': 'five_hour', 'utilization': 1.0, 'resets_at': 9e9}])
        await host._fresh_usage('a')
        await asyncio.gather(*host._sweeps)
        s.provider.interrupt.assert_awaited_once()
    asyncio.run(go())


def test_identity_replacement_replans_fallback_wait_and_preserves_user_stop(host, tmp_path, monkeypatch):
    import time

    async def go():
        host.accounts = {k: a for k, a in host.accounts.items() if k in ('a', 'b')}
        host.accounts['a'].detail = 'old@example.invalid'
        monkeypatch.setattr(acct, 'refresh', lambda a: setattr(a, 'detail', 'new@example.invalid') or a)
        monkeypatch.setattr(acct, 'verify_signed_in', lambda a: (True, ''))
        chat, s = chat_session(host, tmp_path, account='b')
        stopped_chat, stopped = chat_session(host, tmp_path, account='b')
        s.pool_pick = stopped.pool_pick = host._pool_pick
        s.is_busy = stopped.is_busy = lambda: True
        for key in host.accounts:
            block(host, key, time.time() + 3600)
        plan = await host._pool_pick(chat)
        waiting = asyncio.create_task(s._settle(chat, plan, 'limit'))
        stopping = asyncio.create_task(stopped._settle(stopped_chat, plan, 'limit'))
        try:
            while s._wake is None or stopped._wake is None:
                await asyncio.sleep(0)
            await stopped.interrupt()
            stopped.recheck_pool()
            assert await asyncio.wait_for(stopping, 1) is None
            await host.h_account_import(SimpleNamespace(tunnel=False, name='Dummy'),
                {'account_id': 'a', 'credentials': {'claudeAiOauth': {'accessToken': 'dummy-new'}}})
            assert (await asyncio.wait_for(waiting, 1))['account_id'] == 'a'
        finally:
            waiting.cancel()
            stopping.cancel()
            await asyncio.gather(waiting, stopping, return_exceptions=True)
    asyncio.run(go())


def test_replaced_token_does_not_inherit_usage_service_backoff(monkeypatch, tmp_path):
    import importlib.util
    import urllib.error
    from divan import usage

    spec = importlib.util.spec_from_file_location('divan._usage_replacement_test', usage.__file__)
    real_usage = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(real_usage)
    token = ['dummy-old']
    monkeypatch.setattr(real_usage, '_token', lambda a, now: token[0])
    request = Mock(side_effect=urllib.error.HTTPError(real_usage.URL, 429, 'Dummy', {}, None))
    monkeypatch.setattr(real_usage.urllib.request, 'urlopen', request)
    a = acct.Account('a', 'claude', 'Dummy', home=str(tmp_path))
    assert real_usage.read(a) == []
    assert real_usage.read(a) == []
    assert request.call_count == 1
    token[0] = 'dummy-new'
    assert real_usage.read(a) == []
    assert request.call_count == 2


def test_early_pool_rechecks_keep_waiting_messages(host, tmp_path):
    import time

    async def go():
        chat, s = chat_session(host, tmp_path)
        plan = pool.Wait(time.time() + 3600, True)
        s.pool_pick = AsyncMock(return_value=plan)
        s.queued.append(('Keep this message', []))
        waiting = asyncio.create_task(s._settle(chat, plan, 'limit'))
        try:
            for i in range(sessions.MAX_WAITS * 2):
                while s._wake is None:
                    await asyncio.sleep(0)
                prior = s._wake
                s.recheck_pool()
                while not waiting.done() and s._wake is prior:
                    await asyncio.sleep(0)
                assert not waiting.done()
                assert s.pool_pick.await_count == i + 1
                assert s.queued == [('Keep this message', [])]
            assert not any(e['event'] == 'pool.exhausted' for e in host.db.events(chat['id']))
            s.pool_pick.return_value = None
            s.recheck_pool()
            assert (await asyncio.wait_for(waiting, 1))['id'] == chat['id']
            assert s.queued == [('Keep this message', [])]
        finally:
            waiting.cancel()
            await asyncio.gather(waiting, return_exceptions=True)
    asyncio.run(go())


def test_rotated_import_survives_locked_destination_and_retries_latest_token(monkeypatch, tmp_path):
    a = acct.Account('a', 'claude', 'Dummy', home=str(tmp_path / 'active'), logged_in=True)
    original = {'claudeAiOauth': {'accessToken': 'dummy-source'}}
    previous = {'claudeAiOauth': {'accessToken': 'dummy-previous'}}
    renewed = {'claudeAiOauth': {'accessToken': 'dummy-renewed'}}
    acct._write_credentials(a, previous)
    seen = []

    def verify(candidate):
        seen.append(acct.export_credentials(candidate))
        acct._write_credentials(candidate, renewed)
        return True, ''

    real_replace = acct.os.replace
    locked = True

    def replace_file(source, destination):
        if locked and Path(destination) == acct._cred_path(a):
            raise PermissionError('Dummy Windows file lock')
        return real_replace(source, destination)

    monkeypatch.setattr(acct, 'verify_signed_in', verify)
    monkeypatch.setattr(acct.os, 'replace', replace_file)
    with pytest.raises(acct.Err) as caught:
        acct.verified_import(a, original)
    assert caught.value.code == 'credentials_locked'
    recovery = replace(a, home=str(Path(a.home) / '.divan-import'))
    assert acct.export_credentials(a) == previous
    assert acct.export_credentials(recovery) == renewed
    assert acct._cred_path(recovery).stat().st_mode & 0o777 == 0o600
    locked = False
    installed, ok, _ = acct.verified_import(a, original)
    assert ok and acct.export_credentials(installed) == renewed
    assert seen == [original, renewed]
    assert not Path(recovery.home).exists()


@pytest.mark.parametrize('flow', ['import', 'key'])
def test_active_credential_owner_blocks_replacement_before_validation(host, tmp_path, monkeypatch, flow):
    async def go():
        chat, s = chat_session(host, tmp_path)
        s.provider = SimpleNamespace(close=AsyncMock(), interrupt=AsyncMock())
        s._provider_owner = s._provider_quota_owner = 'claude:a'
        # A settings edit has already moved the row. The process still owns a.
        host.db.update_chat(chat['id'], account_id='b')
        s.running = asyncio.create_task(asyncio.Event().wait())
        verify = Mock(side_effect=AssertionError('Must not spend a refresh token'))
        monkeypatch.setattr(acct, 'verified_import', verify)
        monkeypatch.setattr(acct, 'login_with_key', verify)
        try:
            with pytest.raises(acct.Err) as caught:
                if flow == 'import':
                    await host.h_account_import(SimpleNamespace(tunnel=False, name='Dummy'),
                        {'account_id': 'a', 'credentials': {'claudeAiOauth': {'accessToken': 'dummy'}}})
                else:
                    await host.h_account_login(None,
                        {'account_id': 'a', 'method': 'api_key', 'api_key': 'dummy'}, None)
            assert caught.value.code == 'busy'
            verify.assert_not_called()
            s.provider.close.assert_not_awaited()
            assert not host._credential_writes
        finally:
            s.running.cancel()
            await asyncio.gather(s.running, return_exceptions=True)
    asyncio.run(go())


def test_idle_provider_closes_before_install_and_new_sends_are_fenced(host, tmp_path, monkeypatch):
    async def go():
        chat, s = chat_session(host, tmp_path)
        a = host.accounts['a']
        entered, release = asyncio.Event(), asyncio.Event()
        original = {'claudeAiOauth': {'accessToken': 'dummy-old'}}
        latest = {'claudeAiOauth': {'accessToken': 'dummy-new'}}
        acct._write_credentials(a, original)
        s.resolve_account = host._resolve_account_home
        s._provider_owner = s._provider_quota_owner = 'claude:a'

        async def close():
            entered.set()
            await release.wait()
            # The retiring process can make its final credential write here.
            acct._write_credentials(a, original)

        s.provider = SimpleNamespace(close=close)
        monkeypatch.setattr(acct, 'verify_signed_in', lambda candidate: (True, ''))
        importing = asyncio.create_task(host.h_account_import(SimpleNamespace(tunnel=False, name='Dummy'),
            {'account_id': 'a', 'credentials': latest}))
        try:
            await entered.wait()
            with pytest.raises(acct.Err) as caught:
                host._resolve_account_home(chat)
            assert caught.value.code == 'busy'
            assert isinstance(await host._pool_pick(chat), pool.Wait)
            release.set()
            assert (await importing)['verified']
            assert acct.export_credentials(a) == latest
            assert host.db.get_chat(chat['id'])['account_id'] == 'a'
            assert s.provider is None
        finally:
            release.set()
            await asyncio.gather(importing, return_exceptions=True)
    asyncio.run(go())


@pytest.mark.parametrize('accepted', [False, True])
def test_browser_signin_uses_isolated_home_and_preserves_previous_identity(monkeypatch, tmp_path, accepted):
    async def go():
        a = acct.Account('a', 'claude', 'Dummy', home=str(tmp_path / 'active'),
                         logged_in=True, detail='previous@example.invalid')
        previous = {'claudeAiOauth': {'accessToken': 'dummy-previous'}}
        candidate_blob = {'claudeAiOauth': {'accessToken': 'dummy-new'}}
        acct._write_credentials(a, previous)
        homes = []

        def spawn(command, env):
            home = env['CLAUDE_CONFIG_DIR']
            homes.append(home)
            assert home != a.home
            acct._write_credentials(replace(a, home=home), candidate_blob)
            return SimpleNamespace(read=lambda: b'', alive=lambda: False, close=Mock(), kill=Mock())

        def refresh(candidate):
            candidate.logged_in = True
            candidate.detail = 'wanted@example.invalid' if accepted else 'other@example.invalid'
            return candidate

        monkeypatch.setattr(acct, '_spawn_pty', spawn)
        monkeypatch.setattr(acct.tools, 'find_cli', lambda provider: '/dummy/cli')
        monkeypatch.setattr(acct, 'refresh', refresh)
        emit = AsyncMock()
        login = acct.LoginSession(a, emit, email='wanted@example.invalid')
        await login.start()
        await login._task
        assert login.ok is accepted
        assert acct.export_credentials(a) == (candidate_blob if accepted else previous)
        assert a.detail == ('wanted@example.invalid' if accepted else 'previous@example.invalid')
        assert a.logged_in
        assert not Path(homes[0]).exists()
        if not accepted:
            assert emit.call_args.args[1]['error_code'] == 'wrong_account'
    asyncio.run(go())


def test_imported_logout_removes_file_and_its_keychain_only(monkeypatch, tmp_path):
    a = acct.Account('a', 'claude', 'Dummy', home=str(tmp_path / 'active'), imported=True, logged_in=True)
    acct._write_credentials(a, {'claudeAiOauth': {'accessToken': 'dummy'}})
    deleted = Mock()
    monkeypatch.setattr(acct, '_keychain_delete', deleted)
    acct.logout(a)
    assert not acct._cred_path(a).exists() and not a.logged_in
    deleted.assert_called_once_with(acct.keychain_service(a))


def test_verified_browser_install_retries_from_recovery_without_another_login(monkeypatch, tmp_path):
    async def go():
        a = acct.Account('a', 'claude', 'Dummy', home=str(tmp_path / 'active'),
                         logged_in=True, detail='previous@example.invalid')
        previous = {'claudeAiOauth': {'accessToken': 'dummy-previous'}}
        renewed = {'claudeAiOauth': {'accessToken': 'dummy-new'}}
        acct._write_credentials(a, previous)
        candidate = replace(a, home=str(Path(a.home) / '.divan-login'))
        acct._write_credentials(candidate, renewed)
        monkeypatch.setattr(acct, 'refresh', lambda c: setattr(c, 'detail', 'wanted@example.invalid') or c)
        monkeypatch.setattr(acct.tools, 'find_cli', lambda _: '/dummy/cli')
        monkeypatch.setattr(acct, '_spawn_pty', Mock(side_effect=AssertionError('Must reuse the verified login')))
        login = acct.LoginSession(a, AsyncMock(), email='wanted@example.invalid',
                                  install=AsyncMock(side_effect=acct.Err('busy', 'Dummy active chat')))
        login._candidate = candidate
        await login._finish()
        assert not login.ok and Path(candidate.home).exists()
        assert acct.export_credentials(a) == previous
        await login.cancel()
        assert Path(candidate.home).exists()
        retried = acct.LoginSession(a, AsyncMock(), email='wanted@example.invalid')
        await retried.start()
        assert retried.ok and acct.export_credentials(a) == renewed
        assert not Path(candidate.home).exists()
    asyncio.run(go())


@pytest.mark.parametrize('marker', [None, {'provider': 'claude', 'method': 'subscription',
                                         'email': 'different@example.invalid'}])
def test_incomplete_or_different_browser_attempt_starts_a_new_login(monkeypatch, tmp_path, marker):
    async def go():
        a = acct.Account('a', 'claude', 'Dummy', home=str(tmp_path / 'active'), logged_in=True)
        candidate = replace(a, home=str(Path(a.home) / '.divan-login'))
        acct._write_credentials(candidate, {'claudeAiOauth': {'accessToken': 'dummy-unverified'}})
        if marker:
            (Path(candidate.home) / 'verified-request.json').write_text(json.dumps(marker))
        spawned = []

        def spawn(command, env):
            spawned.append(env['CLAUDE_CONFIG_DIR'])
            assert not acct._cred_path(candidate).exists()
            acct._write_credentials(candidate, {'claudeAiOauth': {'accessToken': 'dummy-new'}})
            return SimpleNamespace(read=lambda: b'', alive=lambda: False, close=Mock(), kill=Mock())

        monkeypatch.setattr(acct, '_spawn_pty', spawn)
        monkeypatch.setattr(acct.tools, 'find_cli', lambda _: '/dummy/cli')
        monkeypatch.setattr(acct, 'refresh', lambda c: setattr(c, 'detail', 'wanted@example.invalid') or c)
        login = acct.LoginSession(a, AsyncMock(), email='wanted@example.invalid')
        await login.start()
        await login._task
        assert login.ok and len(spawned) == 1
        assert acct.export_credentials(a)['claudeAiOauth']['accessToken'] == 'dummy-new'
    asyncio.run(go())


def test_auxiliary_calls_respect_the_credential_write_fence(host, tmp_path, monkeypatch):
    from divan import recap, hermes

    async def go():
        chat, s = chat_session(host, tmp_path)
        s.naming_env = host._naming_env
        host.db.append_event(chat['id'], 'message.user', {'text': 'A dummy task'})
        ask, review = AsyncMock(), AsyncMock()
        monkeypatch.setattr(recap, 'ask', ask)
        monkeypatch.setattr(hermes, 'review', review)
        provider = SimpleNamespace(name='claude', cfg=SimpleNamespace(account_id='a'))
        async with host._credential_write(host.accounts['a']):
            assert host._naming_env(chat) is None
            await s._sum_up()
            await s._review(provider, SimpleNamespace(), {'dummy'})
        ask.assert_not_awaited()
        review.assert_not_awaited()
    asyncio.run(go())


def test_successful_key_replacement_discards_both_staged_signins(host, tmp_path, monkeypatch):
    async def go():
        a = host.accounts['a']
        stages = [replace(a, home=str(Path(a.home) / name))
                  for name in ('.divan-login', '.divan-import')]
        for candidate in stages:
            acct._write_credentials(candidate, {'claudeAiOauth': {'accessToken': 'dummy-staged'}})
        monkeypatch.setattr(acct, 'check_api_key', lambda *_: (True, ''))
        deleted = Mock()
        monkeypatch.setattr(acct, '_keychain_delete', deleted)
        await host.h_account_login(None, {'account_id': 'a', 'method': 'api_key',
                                         'api_key': 'dummy-new-key'}, None)
        assert host.accounts['a'].api_key == 'dummy-new-key'
        assert all(not Path(candidate.home).exists() for candidate in stages)
        assert {call.args[0] for call in deleted.call_args_list} == {
            acct.keychain_service(candidate) for candidate in stages}
    asyncio.run(go())


@pytest.mark.parametrize('operation', [acct.logout, acct.forget_credentials])
def test_local_signout_discards_staged_files_and_keychain(monkeypatch, tmp_path, operation):
    a = acct.Account('a', 'claude', 'Dummy', home=str(tmp_path / 'active'), imported=True)
    candidates = [a, *(replace(a, home=str(Path(a.home) / name))
                       for name in ('.divan-login', '.divan-import'))]
    for candidate in candidates:
        acct._write_credentials(candidate, {'claudeAiOauth': {'accessToken': 'dummy-staged'}})
    deleted = Mock()
    monkeypatch.setattr(acct, '_keychain_delete', deleted)
    operation(a)
    assert all(not acct._cred_path(candidate).exists() for candidate in candidates)
    assert {call.args[0] for call in deleted.call_args_list} == {
        acct.keychain_service(candidate) for candidate in candidates}


def test_verified_browser_retry_survives_temporary_status_failure(monkeypatch, tmp_path):
    async def go():
        a = acct.Account('a', 'claude', 'Dummy', home=str(tmp_path / 'active'), logged_in=True)
        candidate = replace(a, home=str(Path(a.home) / '.divan-login'))
        acct._write_credentials(a, {'claudeAiOauth': {'accessToken': 'dummy-previous'}})
        acct._write_credentials(candidate, {'claudeAiOauth': {'accessToken': 'dummy-new'}})
        login = acct.LoginSession(a, AsyncMock(), install=AsyncMock(side_effect=acct.Err('busy', 'Dummy')))
        login._candidate = candidate
        await login._finish()
        monkeypatch.setattr(acct.tools, 'find_cli', lambda _: '/dummy/cli')
        monkeypatch.setattr(acct, '_spawn_pty', Mock(side_effect=AssertionError('Must retain verified retry')))
        monkeypatch.setattr(acct, 'refresh', lambda c: setattr(c, 'logged_in', False) or c)
        failed = acct.LoginSession(a, AsyncMock())
        await failed.start()
        assert not failed.ok and acct._cred_path(candidate).exists()
        monkeypatch.setattr(acct, 'refresh', lambda c: setattr(c, 'logged_in', True) or c)
        retried = acct.LoginSession(a, AsyncMock())
        await retried.start()
        assert retried.ok
        assert acct.export_credentials(a)['claudeAiOauth']['accessToken'] == 'dummy-new'
    asyncio.run(go())


def test_verified_browser_retry_cannot_restore_a_superseded_signin(monkeypatch, tmp_path):
    async def go():
        a = acct.Account('a', 'claude', 'Dummy', home=str(tmp_path / 'active'), logged_in=True)
        candidate = replace(a, home=str(Path(a.home) / '.divan-login'))
        acct._write_credentials(a, {'claudeAiOauth': {'accessToken': 'dummy-previous'}})
        acct._write_credentials(candidate, {'claudeAiOauth': {'accessToken': 'dummy-staged'}})
        login = acct.LoginSession(a, AsyncMock(), install=AsyncMock(side_effect=acct.Err('busy', 'Dummy')))
        login._candidate = candidate
        await login._finish()
        latest = {'claudeAiOauth': {'accessToken': 'dummy-later-login'}}
        acct._write_credentials(a, latest)
        monkeypatch.setattr(acct.tools, 'find_cli', lambda _: '/dummy/cli')
        spawn = Mock(side_effect=RuntimeError('Dummy fresh browser login'))
        monkeypatch.setattr(acct, '_spawn_pty', spawn)
        with pytest.raises(RuntimeError, match='fresh browser login'):
            await acct.LoginSession(a, AsyncMock()).start()
        spawn.assert_called_once()
        assert acct.export_credentials(a) == latest
    asyncio.run(go())


@pytest.mark.parametrize('boundary', ['pool', 'rebuild'])
def test_prepare_rechecks_credential_fence_after_last_suspension(host, tmp_path, boundary):
    async def go():
        chat, s = chat_session(host, tmp_path)
        s.resolve_account = host._resolve_account_home
        existing = SimpleNamespace(run=AsyncMock(), close=AsyncMock())
        s.provider = existing
        s._make_provider = Mock(side_effect=AssertionError('Must not construct a provider during replacement'))

        async def changed_account(*args):
            await asyncio.sleep(0)
            host._credential_writes = {'a'}
            return chat

        s._pool_before_turn = changed_account if boundary == 'pool' else AsyncMock(return_value=chat)
        if boundary == 'rebuild':
            s.dirty = True
            s._rebuild = changed_account
        with pytest.raises(acct.Err) as caught:
            await s.send('Dummy', None)
        assert (caught.value.__cause__ or caught.value).code == 'busy'
        existing.run.assert_not_awaited()
        s._make_provider.assert_not_called()
    asyncio.run(go())


def test_reset_wait_respects_an_existing_delivery_stop(host, tmp_path):
    import time

    async def go():
        _, s = chat_session(host, tmp_path)
        s._stopped = asyncio.Event()
        s._stopped.set()
        assert not await s._wait_for_reset(time.time() + 3600, True)
        assert s._wake is None
        host.broadcast.assert_not_awaited()
    asyncio.run(go())


def test_fenced_send_leaves_no_reset_wait_for_the_next_message(host, tmp_path):
    async def go():
        async with host._credential_write(host.accounts['a']):
            # A chat loaded while the sign-in is replaced is not among the
            # sessions the replacement wakes when it ends.
            chat, s = chat_session(host, tmp_path)
            s.pool_pick = host._pool_pick
            s.resolve_account = host._resolve_account_home
            s._wait_for_reset = AsyncMock(return_value=True)
            provider = SimpleNamespace(run=AsyncMock(return_value=TurnResult('dummy-new', None, None, None, None, False)),
                                       close=AsyncMock(), has_pending=lambda: False, interrupt=AsyncMock())
            s._make_provider = Mock(return_value=provider)
            with pytest.raises(acct.Err) as caught:
                await s.send('First try.', None)
            assert caught.value.code == 'busy'
        await s.send('Second try.', None)
        await s.running
        # The fence's hour-long wait belonged to the refused send only.
        s._wait_for_reset.assert_not_awaited()
        assert provider.run.await_args.args[0].endswith('Second try.')
        await s.close()
    asyncio.run(go())


def test_send_refused_by_replacement_fence_is_not_written_down(host, tmp_path):
    async def go():
        chat, s = chat_session(host, tmp_path)
        s.pool_pick = host._pool_pick
        s.resolve_account = host._resolve_account_home
        provider = SimpleNamespace(run=AsyncMock(return_value=TurnResult('dummy-new', None, None, None, None, False)),
                                   close=AsyncMock(), has_pending=lambda: False, interrupt=AsyncMock())
        s._make_provider = Mock(return_value=provider)
        async with host._credential_write(host.accounts['a']):
            with pytest.raises(acct.Err) as caught:
                await s.send('Run this once.', None, client_id='dummy-client')
            assert caught.value.code == 'busy'
        # The phone resends a refused message under the same client id, and
        # chat.send answers a client id already in the timeline as accepted
        # without running it. A refusal must leave nothing there.
        said = host.db.tail_events(chat['id'], ('message.user',), limit=10)
        assert said == []
        await s.send('Run this once.', None, client_id='dummy-client')
        await s.running
        said = host.db.tail_events(chat['id'], ('message.user',), limit=10)
        assert [e['data']['client_id'] for e in said] == ['dummy-client']
        assert provider.run.await_args.args[0].endswith('Run this once.')
        await s.close()
    asyncio.run(go())


def test_released_chats_move_to_a_subscription_not_a_metered_default(host, tmp_path):
    async def go():
        # The computer's own account holds a key that bills per call.
        host.accounts['default-claude'] = replace(host.accounts['default-claude'], api_key='dummy-metered')
        host._signed_in = AsyncMock(return_value=True)
        host.sessions.drop = AsyncMock()
        chat, _ = chat_session(host, tmp_path)
        await host._release_chats('a')
        assert host.db.get_chat(chat['id'])['account_id'] == 'b'
        # A spent subscription is still better than the key: the pool waits.
        block(host, 'b')
        other = host.db.create_chat(provider='claude', model='dummy', cwd=str(tmp_path),
                                    account_id='a', title='Dummy')
        await host._release_chats('a')
        assert host.db.get_chat(other['id'])['account_id'] == 'b'
        # With no subscription left, the chat keeps the released id and
        # refuses to run rather than falling to the key.
        host.accounts.pop('a')
        await host._release_chats('b')
        assert host.db.get_chat(other['id'])['account_id'] == 'b'
    asyncio.run(go())


def test_held_message_refused_by_replacement_fence_reports_its_failure(host, tmp_path):
    async def go():
        chat, s = chat_session(host, tmp_path)
        s.pool_pick = host._pool_pick
        s.resolve_account = host._resolve_account_home
        await s.hold('Held through a restart.', None, client_id='dummy-held')
        [held] = host.db.deliveries(chat['id'])
        async with host._credential_write(host.accounts['a']):
            with pytest.raises(acct.Err) as caught:
                await s.release('Held through a restart.', None, held['seq'])
        # Its bubble is already in the timeline: the failure is told there,
        # as delivery_failed, not dropped as a silent busy.
        assert caught.value.code == 'delivery_failed'
        assert host.db.tail_events(chat['id'], ('turn.error',), 1)
        await s.close()
    asyncio.run(go())


def test_an_agent_made_without_an_account_is_not_put_on_a_metered_default(host):
    async def go():
        host.accounts['default-claude'] = replace(host.accounts['default-claude'], api_key='dummy-metered')
        host._signed_in = AsyncMock(return_value=True)
        assert await host._live_account({'provider': 'claude', 'account_id': None}) is None
        assert await host._unmetered_account('claude') in ('a', 'b')
        for aid in ('a', 'b'):
            host.accounts.pop(aid)
        assert await host._unmetered_account('claude') is None
    asyncio.run(go())


@pytest.mark.parametrize("mid_turn", [False, True])
def test_unanswered_chat_with_expired_claude_moves_to_codex(host, tmp_path, monkeypatch, mid_turn):
    async def go():
        chat, s = chat_session(host, tmp_path)
        for account in host.accounts.values():
            account.logged_in = False
        host.accounts['default-codex'] = acct.Account('default-codex', 'codex', 'Codex', logged_in=True)
        s.live_account = host._live_account
        if mid_turn:
            monkeypatch.setattr(sessions, 'AUTH_RETRY_MAX', 0)
            refused = TurnResult(None, None, None, None, None, is_error=True, auth_failed=True)
            s._build_provider = Mock(return_value=AsyncMock())
            s._run_provider = AsyncMock(return_value=TurnResult('ok', None, None, 1, 1))
            result, _ = await s._past_auth_failure(refused, 'claude:a', 'Hello', 'Hello', None)
            assert not result.is_error and s._run_provider.await_args.args[0].endswith('Hello')
            updated = host.db.get_chat(chat['id'])
        else:
            updated = await s._pool_before_turn(chat)
        assert (updated['provider'], updated['account_id']) == ('codex', 'default-codex')
        await s.close()
    asyncio.run(go())


def test_a_sign_in_move_to_another_tool_sends_its_transcript_note(host, tmp_path, monkeypatch):
    async def go():
        chat, s = chat_session(host, tmp_path)
        monkeypatch.setattr(sessions, 'AUTH_RETRY_MAX', 0)
        s.live_account = AsyncMock(return_value={
            'account_id': 'default-gemini', 'provider': 'gemini', 'handoff': 'NOTE\n'})
        refused = TurnResult(None, None, None, None, None, is_error=True, auth_failed=True)
        s._build_provider = Mock(return_value=AsyncMock())
        s._run_provider = AsyncMock(return_value=TurnResult('ok', None, None, 1, 1))
        await s._past_auth_failure(refused, 'claude:a', 'Hello', 'Hello', None)
        assert s._run_provider.await_args.args[0] == 'NOTE\nHello' and s._handoff is None
        await s.close()
    asyncio.run(go())


def test_a_sign_in_check_never_shows_a_signed_in_account_as_signed_out(monkeypatch, tmp_path):
    # Read while its CLI runs (an overlapping list, a chat choosing its
    # sign-in), the account still says what it said before the check.
    a = acct.Account('c', 'codex', 'Codex', home=str(tmp_path / 'c'), logged_in=True, detail='Logged in')
    seen = []

    def run(*args, **kwargs):
        seen.append(a.logged_in)
        return SimpleNamespace(stdout='Logged in using ChatGPT\n', stderr='', returncode=0)
    monkeypatch.setattr(acct.tools, 'find_cli', lambda name: '/usr/bin/true')
    monkeypatch.setattr(acct.subprocess, 'run', run)
    assert REFRESH_ACCOUNT(a) is a and a.logged_in and a.detail == 'Logged in using ChatGPT'
    assert seen == [True]


def test_overlapping_account_lists_share_one_round_of_checks(host, monkeypatch):
    import threading
    asked, gate = [], threading.Event()

    def slow(a):
        asked.append(a.id)
        gate.wait(5)
        return a
    monkeypatch.setattr(acct, 'refresh', slow)

    async def go():
        first = asyncio.ensure_future(host.h_account_list(None, {}))
        await asyncio.sleep(0.05)
        second = asyncio.ensure_future(host.h_account_list(None, {}))
        await asyncio.sleep(0.05)
        gate.set()
        return await first, await second
    one, two = asyncio.run(go())
    assert sorted(asked) == sorted(host.accounts) and one == two
