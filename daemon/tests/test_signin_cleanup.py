"""Local transfer cleanup, with temporary files and a mocked OS keychain only."""
from pathlib import Path
from types import SimpleNamespace
import subprocess

import pytest
from divan import accounts as acct
from divan.errors import Err


@pytest.mark.parametrize('custom', [False, True])
@pytest.mark.parametrize('stores', ['file', 'keychain', 'both'])
def test_forget_clears_all_local_stores_and_can_be_retried(tmp_path, monkeypatch, custom, stores):
    monkeypatch.setattr(acct.sys, 'platform', 'darwin')
    monkeypatch.setattr(acct, 'machine_home', lambda _: tmp_path)
    monkeypatch.setattr(acct, 'machine_home_moved', lambda _: None)
    account = acct.Account(id='fixture', provider='claude', label='Example',
                           home=str(tmp_path) if custom else None, logged_in=True)
    path = tmp_path / '.credentials.json'
    if stores != 'keychain':
        path.write_text('{"dummy": "fixture"}')
    keychain = {acct.keychain_service(account)} if stores != 'file' else set()
    commands = []

    def run(command, **kwargs):
        commands.append(command)
        service = command[-1]
        found = service in keychain
        keychain.discard(service)
        return SimpleNamespace(returncode=0 if found else 44)

    monkeypatch.setattr(acct.subprocess, 'run', run)
    for _ in range(2):
        assert acct.forget_credentials(account) is account
        assert not path.exists() and not keychain and not account.logged_in
    assert commands == [['security', 'delete-generic-password', '-s', acct.keychain_service(account)]] * 2


@pytest.mark.parametrize('failure', ['file', 'keychain', 'timeout'])
def test_cleanup_failure_is_reported_without_claiming_signed_out(tmp_path, monkeypatch, failure):
    monkeypatch.setattr(acct.sys, 'platform', 'darwin')
    account = acct.Account(id='fixture', provider='claude', label='Example',
                           home=str(tmp_path), logged_in=True)
    path = tmp_path / '.credentials.json'
    path.write_text('{"dummy": "fixture"}')

    def run(command, **kwargs):
        if failure == 'timeout':
            raise subprocess.TimeoutExpired(command, 15)
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr(acct.subprocess, 'run', run)
    if failure == 'file':
        def unlink(self, **kwargs):
            raise PermissionError('Fixture is read-only')
        monkeypatch.setattr(Path, 'unlink', unlink)
    with pytest.raises(Err) as caught:
        acct.forget_credentials(account)
    assert caught.value.code == 'cleanup_failed'
    assert account.logged_in


def test_codex_cleanup_uses_only_its_local_file(tmp_path, monkeypatch):
    account = acct.Account(id='fixture', provider='codex', label='Example', home=str(tmp_path), logged_in=True)
    path = tmp_path / 'auth.json'
    path.write_text('{"dummy": "fixture"}')
    monkeypatch.setattr(acct.subprocess, 'run', lambda *args, **kwargs: pytest.fail('No CLI call expected'))
    acct.forget_credentials(account)
    assert not path.exists() and not account.logged_in


def test_partial_cleanup_retries_the_remaining_store(tmp_path, monkeypatch):
    monkeypatch.setattr(acct.sys, 'platform', 'darwin')
    account = acct.Account(id='fixture', provider='claude', label='Example',
                           home=str(tmp_path), logged_in=True)
    path = tmp_path / '.credentials.json'
    path.write_text('{"dummy": "fixture"}')
    results = iter([1, 0])
    monkeypatch.setattr(acct.subprocess, 'run',
                        lambda *args, **kwargs: SimpleNamespace(returncode=next(results)))
    with pytest.raises(Err, match='stored sign-in'):
        acct.forget_credentials(account)
    assert account.logged_in and not path.exists()
    acct.forget_credentials(account)
    assert not account.logged_in and not path.exists()
