"""Transfer receipts use temporary credential stores, never a provider or OS login."""
import asyncio
import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from divan import accounts as acct, fleet
from divan.db import DB
from divan.server import Server


@pytest.fixture
def host(tmp_path, monkeypatch):
    monkeypatch.setattr(acct, 'CONFIG_DIR', tmp_path / 'state')
    monkeypatch.setattr(acct.subprocess, 'run', Mock(side_effect=AssertionError('No real CLI or Keychain')))
    monkeypatch.setattr(acct, 'refresh', lambda a: a)
    s = object.__new__(Server)
    s.db = DB(tmp_path / 'chat.sqlite')
    s.limits = {}
    s.sessions = SimpleNamespace(sessions={})
    s._usage_asked = {}
    s.accounts = {'a': acct.Account('a', 'codex', 'Source', home=str(tmp_path / 'a'), logged_in=True)}
    acct._write_credentials(s.accounts['a'], {'tokens': {'access_token': 'dummy-old'}})
    s.logins = {}
    s._save_accounts = Mock()
    s._refresh_account_chats = AsyncMock()
    s._release_chats = AsyncMock()
    s._cancel_account_login = AsyncMock()
    s.send_to = AsyncMock()
    return s


PHONE = SimpleNamespace(tunnel=False, name='Dummy phone')


async def export(s):
    return await s.h_account_export(PHONE, {'account_id': 'a', 'cleanup_protocol': 1})


async def cleanup(s, exported, account_id='a'):
    return await s.h_account_transfer_cleanup(PHONE, {
        'account_id': account_id, 'cleanup_token': exported['cleanup_token'],
    })


def test_lost_ack_restart_and_relogin_preserve_new_credentials(host, monkeypatch):
    async def go():
        moved = await export(host)
        assert moved['cleanup_protocol'] == 1
        await cleanup(host, moved)  # The response is lost.
        # A new process reloads the same slot and signs in again.
        host.accounts['a'] = replace(host.accounts['a'], logged_in=True)
        monkeypatch.setattr(acct, 'check_api_key', lambda *_: (True, ''))
        monkeypatch.setattr(acct, 'verify_signed_in', lambda *_: (True, ''))
        await host.h_account_import(PHONE, {'account_id': 'a', 'credentials': {'tokens': {'access_token': 'dummy-new'}}})
        generation = host.db.quota_generation('a')
        assert generation > 0
        host._release_chats.reset_mock()
        host._cancel_account_login.reset_mock()
        result = await cleanup(host, moved)
        assert result == {'cleaned': True}
        assert host.db.quota_generation('a') == generation
        assert acct.export_credentials(host.accounts['a'])['tokens']['access_token'] == 'dummy-new'
        host._release_chats.assert_not_awaited()
        host._cancel_account_login.assert_not_awaited()
    asyncio.run(go())


@pytest.mark.parametrize('replacement', ['different', 'same', 'refresh'])
def test_pending_cleanup_rejects_replaced_stores_before_any_side_effect(host, replacement):
    async def go():
        moved = await export(host)
        blob = moved['credentials'] if replacement == 'same' else {'tokens': {'access_token': 'dummy-' + replacement}}
        acct._write_credentials(host.accounts['a'], blob)
        host.logins['a'] = SimpleNamespace(done=False)
        with pytest.raises(acct.Err, match='changed|sign-in'):
            await cleanup(host, moved)
        assert acct.export_credentials(host.accounts['a']) == blob
        host._release_chats.assert_not_awaited()
        host._cancel_account_login.assert_not_awaited()
    asyncio.run(go())


def test_same_credentials_relogin_invalidates_receipt_even_if_import_rolls_back(host, monkeypatch):
    async def go():
        moved = await export(host)
        monkeypatch.setattr(acct, 'verified_import', lambda a, _: (a, False, 'Dummy failure'))
        await host.h_account_import(PHONE, {'account_id': 'a', 'credentials': moved['credentials']})
        host._cancel_account_login.reset_mock()
        with pytest.raises(acct.Err, match='changed'):
            await cleanup(host, moved)
        assert acct.export_credentials(host.accounts['a']) == moved['credentials']
        host._release_chats.assert_not_awaited()
        host._cancel_account_login.assert_not_awaited()
    asyncio.run(go())


def test_receipt_is_scoped_to_account_and_real_storage(host, tmp_path):
    async def go():
        moved = await export(host)
        host.accounts['b'] = replace(host.accounts['a'], id='b')
        with pytest.raises(acct.Err):
            await cleanup(host, moved, 'b')
        host.accounts['a'] = replace(host.accounts['a'], home=str(tmp_path / 'different'))
        acct._write_credentials(host.accounts['a'], moved['credentials'])
        with pytest.raises(acct.Err):
            await cleanup(host, moved)
        host._release_chats.assert_not_awaited()
        host._cancel_account_login.assert_not_awaited()
    asyncio.run(go())


def test_legacy_requests_cannot_export_or_clear_credentials(host):
    async def go():
        for handler in (host.h_account_export, host.h_account_forget):
            with pytest.raises(acct.Err, match='[Uu]pdate'):
                await handler(PHONE, {'account_id': 'a'})
        host._release_chats.assert_not_awaited()
        host._cancel_account_login.assert_not_awaited()
        assert acct.export_credentials(host.accounts['a'])
    asyncio.run(go())


def test_guarded_cleanup_is_tailnet_only_and_not_forwarded(host):
    async def go():
        moved = await export(host)
        with pytest.raises(acct.Err) as caught:
            await host.h_account_transfer_cleanup(SimpleNamespace(tunnel=True), {
                'account_id': 'a', 'cleanup_token': moved['cleanup_token'],
            })
        assert caught.value.code == 'forbidden'
        for name in ('account.transfer_cleanup', 'account_transfer_cleanup'):
            forwarded, answer = fleet.filter_request(json.dumps({'id': 1, 'type': name, 'data': {}}))
            assert forwarded is None and answer['data']['code'] == 'forbidden'
        host._release_chats.assert_not_awaited()
    asyncio.run(go())


@pytest.mark.parametrize('store', ['file', 'keychain', 'both'])
def test_native_partial_cleanup_restart_and_changed_keychain(host, monkeypatch, store):
    monkeypatch.setattr(acct.sys, 'platform', 'darwin')
    a = host.accounts['a']
    acct._cred_path(a).unlink()
    a.provider = 'claude'
    old = {'claudeAiOauth': {'accessToken': 'dummy-old'}}
    if store != 'keychain':
        acct._write_credentials(a, old)
    native = {'secret': json.dumps(old) if store != 'file' else None, 'locked': False}
    fail_delete = True
    def run(command, **_):
        nonlocal fail_delete
        if command[1] == 'find-generic-password':
            if native['locked']:
                return SimpleNamespace(returncode=36, stdout='')
            return SimpleNamespace(returncode=0 if native['secret'] else 44,
                                   stdout=(native['secret'] if '-w' in command else 'dummy-modification-date') or '')
        assert command[1] == 'delete-generic-password'
        if fail_delete:
            return SimpleNamespace(returncode=36)
        native['secret'] = None
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(acct.subprocess, 'run', run)
    async def go():
        nonlocal fail_delete
        moved = await export(host)
        native['locked'] = True
        with pytest.raises(acct.Err):
            await cleanup(host, moved)
        host._release_chats.assert_not_awaited()
        host._cancel_account_login.assert_not_awaited()
        native['locked'] = False
        with pytest.raises(acct.Err):
            await cleanup(host, moved)
        assert not acct._cred_path(a).exists()
        # Reconstruct the server: receipts and the partial cleanup live on disk.
        restarted = object.__new__(Server)
        restarted.__dict__.update(host.__dict__)
        restarted.__dict__.pop('_account_locks', None)
        if native['secret']:
            original = native['secret']
            native['secret'] = json.dumps({'claudeAiOauth': {'accessToken': 'dummy-renewed'}})
            host._release_chats.reset_mock()
            host._cancel_account_login.reset_mock()
            with pytest.raises(acct.Err, match='changed'):
                await cleanup(restarted, moved)
            host._release_chats.assert_not_awaited()
            host._cancel_account_login.assert_not_awaited()
            native['secret'] = original
        fail_delete = False
        assert await cleanup(restarted, moved) == {'cleaned': True}
        assert native['secret'] is None
        assert await cleanup(restarted, moved) == {'cleaned': True}
    asyncio.run(go())


def test_crash_after_removal_before_receipt_completion_can_retry(host, monkeypatch):
    save = acct._save_transfer_state
    fail = True
    def crash(acc, state):
        if fail and any(r['status'] == 'done' for r in state.values()):
            raise OSError('Dummy disk failure')
        save(acc, state)
    monkeypatch.setattr(acct, '_save_transfer_state', crash)
    async def go():
        nonlocal fail
        moved = await export(host)
        with pytest.raises(OSError, match='disk failure'):
            await cleanup(host, moved)
        assert not acct._cred_path(host.accounts['a']).exists()
        fail = False
        assert await cleanup(host, moved) == {'cleaned': True}
    asyncio.run(go())


def test_replacement_during_chat_drain_is_not_deleted(host):
    async def go():
        moved = await export(host)
        async def refreshed(_):
            acct._write_credentials(host.accounts['a'], {'tokens': {'access_token': 'dummy-refreshed'}})
        host._release_chats.side_effect = refreshed
        with pytest.raises(acct.Err, match='changed'):
            await cleanup(host, moved)
        assert acct.export_credentials(host.accounts['a'])['tokens']['access_token'] == 'dummy-refreshed'
    asyncio.run(go())


def test_cleanup_holds_account_lock_until_receipt_is_durable(host, monkeypatch):
    async def go():
        moved = await export(host)
        entered, release = asyncio.Event(), asyncio.Event()
        async def drain(_):
            entered.set()
            await release.wait()
        host._release_chats.side_effect = drain
        monkeypatch.setattr(acct, 'verify_signed_in', lambda *_: (True, ''))
        first = asyncio.create_task(cleanup(host, moved))
        await entered.wait()
        replacement = asyncio.create_task(host.h_account_import(PHONE, {
            'account_id': 'a', 'credentials': {'tokens': {'access_token': 'dummy-new'}},
        }))
        try:
            done, _ = await asyncio.wait({replacement}, timeout=0.05)
            assert not done
        finally:
            release.set()
            await asyncio.gather(first, replacement)
        assert await cleanup(host, moved) == {'cleaned': True}
        assert acct.export_credentials(host.accounts['a'])['tokens']['access_token'] == 'dummy-new'
    asyncio.run(go())



def test_receipt_history_is_bounded_and_evicted_proof_cannot_clear_a_login(host):
    async def go():
        old = await export(host)
        for _ in range(64):
            recent = await export(host)
        assert len(acct._transfer_state(host.accounts['a'])) == 64
        with pytest.raises(acct.Err):
            await cleanup(host, old)
        host._release_chats.assert_not_awaited()
        assert await cleanup(host, recent) == {'cleaned': True}
        state = acct._transfer_state(host.accounts['a'])
        done = [r for r in state.values() if r['status'] == 'done']
        assert done == [{'status': 'done'}]
        acct.invalidate_transfers(host.accounts['a'])
        assert all('snapshot' not in r for r in acct._transfer_state(host.accounts['a']).values())
    asyncio.run(go())


@pytest.mark.parametrize('corrupt', ['{', '[]', '{"bad": {"status": "done"}}'])
def test_corrupt_receipts_fail_closed_but_allow_a_deliberate_new_login(host, monkeypatch, corrupt):
    async def go():
        moved = await export(host)
        acct._transfer_path(host.accounts['a']).write_text(corrupt)
        with pytest.raises(acct.Err):
            await cleanup(host, moved)
        host._release_chats.assert_not_awaited()
        host._cancel_account_login.assert_not_awaited()
        monkeypatch.setattr(acct, 'verify_signed_in', lambda *_: (True, ''))
        result = await host.h_account_import(PHONE, {
            'account_id': 'a', 'credentials': {'tokens': {'access_token': 'dummy-new'}},
        })
        assert result['verified']
        assert acct.export_credentials(host.accounts['a'])['tokens']['access_token'] == 'dummy-new'
        assert (await export(host))['cleanup_token'] != moved['cleanup_token']
    asyncio.run(go())
