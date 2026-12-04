"""Concurrent account requests use dummy credentials and real mutation handlers."""
import asyncio
import threading
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from divan import accounts as acct
from divan.server import Server


@pytest.fixture
def host(monkeypatch, tmp_path):
    monkeypatch.setattr(acct, 'CONFIG_DIR', tmp_path / 'state')
    monkeypatch.setattr(acct.subprocess, 'run', Mock(side_effect=AssertionError('No real CLI')))
    monkeypatch.setattr(acct, '_transfer_snapshot', lambda a: {'file': acct._cred_path(a).read_text()})
    monkeypatch.setattr(acct, '_keychain_read', lambda *_: None)
    monkeypatch.setattr(acct, '_keychain_delete', lambda *_: None)
    monkeypatch.setattr(acct, '_keychain_exists', lambda *_: False)
    monkeypatch.setattr(acct, 'refresh', lambda a: a)
    s = object.__new__(Server)
    s.accounts = {'a': acct.Account('a', 'claude', 'First', home=str(tmp_path / 'a'),
                                   logged_in=True, imported=True)}
    acct._write_credentials(s.accounts['a'], blob('old'))
    s.logins = {}
    s.sessions = SimpleNamespace(sessions={})
    s.captchas = None
    s._save_accounts = Mock()
    s._replace_account_quota = Mock()
    s._refresh_account_chats = AsyncMock()
    s._release_chats = AsyncMock()
    s.send_to = AsyncMock()
    return s


def blob(value):
    return {'claudeAiOauth': {'accessToken': 'dummy-' + value}}


@pytest.mark.parametrize('first', ['import', 'key'])
@pytest.mark.parametrize('following', ['delete', 'logout', 'import', 'key', 'rename', 'export'])
def test_credential_requests_wait_for_inflight_validation(host, monkeypatch, first, following):
    async def go():
        entered, release = asyncio.Event(), threading.Event()
        loop = asyncio.get_running_loop()
        calls = 0
        def validate(candidate):
            nonlocal calls
            calls += 1
            assert calls == 1 or release.is_set(), 'Credential validations overlapped'
            loop.call_soon_threadsafe(entered.set)
            assert release.wait(5)
            candidate.logged_in = True
            return True, ''
        monkeypatch.setattr(acct, 'verify_signed_in', validate)
        monkeypatch.setattr(acct, 'check_api_key', lambda *_: (True, ''))
        dev = SimpleNamespace(tunnel=False, name='Dummy phone')
        data = {'account_id': 'a'}
        async def change(kind):
            if kind == 'key':
                return await host.h_account_login(dev, {**data, 'method': 'api_key',
                                                        'api_key': 'sk-ant-oat-dummy'}, None)
            return await host.h_account_import(dev, {**data, 'credentials': blob('new')})
        initial = asyncio.create_task(change(first))
        await asyncio.wait_for(entered.wait(), 2)
        async def next_request():
            if following in ('import', 'key'):
                return await change(following)
            handler = getattr(host, 'h_account_' + following)
            return await handler(dev, {**data, 'label': 'Renamed', 'cleanup_protocol': 1})
        second = asyncio.create_task(next_request())
        try:
            done, _ = await asyncio.wait({second}, timeout=0.05)
            assert not done, 'A credential mutation completed while verification still owned the account'
        finally:
            release.set()
            results = await asyncio.gather(initial, second, return_exceptions=True)
        assert not any(isinstance(result, BaseException) for result in results), results
        if following == 'delete':
            assert 'a' not in host.accounts
            assert not Path(host._deleted_home).exists()
        elif following == 'logout' and first == 'key':
            assert host.accounts['a'].api_key is None
        elif following == 'logout':
            assert not acct._cred_path(host.accounts['a']).exists()
        elif following == 'rename':
            assert host.accounts['a'].label == 'Renamed'
        elif following == 'export':
            assert results[1]['credentials'] == (blob('new') if first == 'import' else blob('old'))
    host._deleted_home = host.accounts['a'].home
    asyncio.run(go())


def test_cancelled_import_keeps_ownership_until_its_thread_finishes(host, monkeypatch):
    async def go():
        entered, release = asyncio.Event(), threading.Event()
        loop = asyncio.get_running_loop()
        def validate(candidate):
            loop.call_soon_threadsafe(entered.set)
            assert release.wait(5)
            candidate.logged_in = True
            return True, ''
        monkeypatch.setattr(acct, 'verify_signed_in', validate)
        dev = SimpleNamespace(tunnel=False, name='Dummy phone')
        home = Path(host.accounts['a'].home)
        initial = asyncio.create_task(host.h_account_import(dev, {'account_id': 'a', 'credentials': blob('new')}))
        await asyncio.wait_for(entered.wait(), 2)
        initial.cancel()
        await asyncio.sleep(0)
        initial.cancel()
        deletion = asyncio.create_task(host.h_account_delete(dev, {'account_id': 'a'}))
        try:
            done, _ = await asyncio.wait({deletion}, timeout=0.05)
            assert not done, 'Cancellation released ownership while its thread could still install credentials'
        finally:
            release.set()
            results = await asyncio.gather(initial, deletion, return_exceptions=True)
        assert isinstance(results[0], asyncio.CancelledError)
        assert results[1] == {}
        assert 'a' not in host.accounts
        assert not home.exists()
    asyncio.run(go())


@pytest.mark.parametrize('following', ['delete', 'logout', 'import', 'key', 'cancel'])
def test_mutations_join_browser_login_before_touching_credentials(host, monkeypatch, following):
    async def go():
        entered, release = asyncio.Event(), threading.Event()
        loop = asyncio.get_running_loop()
        home = Path(host.accounts['a'].home)
        calls = 0
        def refresh(candidate):
            nonlocal calls
            calls += 1
            if calls == 1:
                loop.call_soon_threadsafe(entered.set)
                assert release.wait(5)
                acct._write_credentials(candidate, blob('browser'))
            candidate.logged_in = True
            return candidate
        monkeypatch.setattr(acct, 'refresh', refresh)
        monkeypatch.setattr(acct, 'verify_signed_in', lambda _: (True, ''))
        monkeypatch.setattr(acct.tools, 'find_cli', lambda _: '/dummy/cli')
        tty = SimpleNamespace(alive=lambda: True, read=lambda: b'', kill=Mock(), close=Mock())
        monkeypatch.setattr(acct, '_spawn_pty', lambda *_: tty)
        dev = SimpleNamespace(tunnel=False, name='Dummy phone')
        await host.h_account_login(dev, {'account_id': 'a', 'method': 'subscription'}, None)
        login = host.logins['a']
        await asyncio.wait_for(entered.wait(), 2)
        async def change():
            if following == 'key':
                return await host.h_account_login(dev, {'account_id': 'a', 'method': 'api_key',
                                                       'api_key': 'sk-ant-oat-dummy'}, None)
            if following == 'import':
                return await host.h_account_import(dev, {'account_id': 'a', 'credentials': blob('new')})
            handler = getattr(host, 'h_account_' + ('login_cancel' if following == 'cancel' else following))
            return await handler(dev, {'account_id': 'a'})
        mutation = asyncio.create_task(change())
        try:
            done, _ = await asyncio.wait({mutation}, timeout=0.05)
            assert not done, 'Browser auth status can still write after the mutation reports success'
        finally:
            release.set()
            results = await asyncio.gather(mutation, return_exceptions=True)
            await asyncio.gather(login._task, return_exceptions=True)
        assert not isinstance(results[0], BaseException), results
        assert login._task.done()
        tty.kill.assert_called_once()
        if following == 'delete':
            assert 'a' not in host.accounts and not home.exists()
        elif following == 'logout':
            assert not acct._cred_path(host.accounts['a']).exists()
        elif following == 'import':
            assert acct.export_credentials(host.accounts['a']) == blob('new')
        elif following == 'key':
            assert host.accounts['a'].api_key == 'sk-ant-oat-dummy'
    asyncio.run(go())


def test_waiting_request_reloads_account_and_other_accounts_remain_available(host, monkeypatch):
    async def go():
        entered, release = asyncio.Event(), threading.Event()
        loop = asyncio.get_running_loop()
        def validate(candidate):
            loop.call_soon_threadsafe(entered.set)
            assert release.wait(5)
            return True, ''
        monkeypatch.setattr(acct, 'verify_signed_in', validate)
        host.accounts['b'] = acct.Account('b', 'claude', 'Other', home=host.accounts['a'].home + '-other')
        dev = SimpleNamespace(tunnel=False, name='Dummy phone')
        initial = asyncio.create_task(host.h_account_import(dev, {'account_id': 'a', 'credentials': blob('new')}))
        await asyncio.wait_for(entered.wait(), 2)
        deletion = asyncio.create_task(host.h_account_delete(dev, {'account_id': 'a'}))
        await asyncio.sleep(0)
        later = asyncio.create_task(host.h_account_import(dev, {'account_id': 'a', 'credentials': blob('late')}))
        try:
            renamed = await asyncio.wait_for(host.h_account_rename(dev, {'account_id': 'b', 'label': 'Changed'}), 1)
            assert renamed['label'] == 'Changed'
        finally:
            release.set()
            results = await asyncio.gather(initial, deletion, later, return_exceptions=True)
        assert results[1] == {}
        assert getattr(results[2], 'code', None) == 'account_gone'
        assert 'a' not in host.accounts
    asyncio.run(go())


def test_invalid_account_requests_do_not_retain_lock_slots(host):
    async def go():
        for account_id in [[], {}, None, 1, *('missing-' + str(i) for i in range(25))]:
            with pytest.raises(acct.Err) as caught:
                await host.h_account_delete(None, {'account_id': account_id})
            assert caught.value.code == 'account_gone'
        assert not getattr(host, '_account_locks', {})
        await host.h_account_rename(None, {'account_id': 'a', 'label': 'Changed'})
        assert not getattr(host, '_account_locks', {})
        await host.h_account_rename(None, {'account_id': 'a', 'label': 'Changed again'})
        assert not getattr(host, '_account_locks', {})
    asyncio.run(go())


@pytest.mark.skipif(sys.platform == 'win32', reason='POSIX login process')
def test_delete_waits_for_browser_cli_to_exit(host):
    async def go():
        home = Path(host.accounts['a'].home)
        script = """
import json, signal, sys, time
from pathlib import Path
root = Path(sys.argv[1])
def stop(*_):
    time.sleep(0.1)
    root.mkdir(parents=True, exist_ok=True)
    (root / '.credentials.json').write_text(json.dumps({'claudeAiOauth': {'accessToken': 'dummy-late'}}))
    sys.exit(0)
signal.signal(signal.SIGTERM, stop)
print('ready', flush=True)
while True:
    time.sleep(1)
"""
        tty = acct._PosixPty([sys.executable, '-c', script, str(home)], host.accounts['a'].env())
        login = acct.LoginSession(host.accounts['a'], AsyncMock(), method='subscription')
        login.pty = tty
        host.logins['a'] = login
        try:
            assert b'ready' in await asyncio.wait_for(asyncio.to_thread(tty.read), 2)
            await host.h_account_delete(None, {'account_id': 'a'})
            await asyncio.to_thread(tty.proc.wait, 2)
            assert not home.exists(), 'A cancelled browser CLI recreated deleted credentials'
        finally:
            if tty.proc.poll() is None:
                tty.proc.kill()
                await asyncio.to_thread(tty.proc.wait, 2)
            tty.close()
    asyncio.run(go())
