"""Account identity and credential-store regressions with mocked providers."""
import asyncio
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from divan import accounts as acct, config
from divan.server import Server


@pytest.fixture
def isolated_config(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.toml")
    monkeypatch.setattr(config, "LOG_DIR", tmp_path / "logs")
    return config.Config.load()


@pytest.fixture
def dummy_cli(monkeypatch, tmp_path):
    monkeypatch.setattr(acct.tools, "find_cli", lambda _: "/dummy/claude")
    monkeypatch.setattr(acct, "machine_home", lambda _: tmp_path / "machine")
    monkeypatch.setattr(acct, "machine_home_moved", lambda _: None)
    monkeypatch.setattr(acct, "_cred_written_at", lambda _: 1)
    monkeypatch.setattr(acct, "_keychain_read", lambda *args: None)
    monkeypatch.setattr(acct, "verify_signed_in", Mock(return_value=(True, "")))
    monkeypatch.setattr(acct, "check_api_key", Mock(return_value=(True, "")))
    status = {"loggedIn": True, "email": "other@example.test", "authMethod": "claude.ai"}
    monkeypatch.setattr(acct.subprocess, "run", lambda *args, **kwargs:
                        SimpleNamespace(returncode=0, stdout=json.dumps(status), stderr=""))
    return status


@pytest.mark.parametrize("custom", [False, True])
def test_wrong_login_remains_unselectable_after_save_reload_and_refresh(
        isolated_config, dummy_cli, tmp_path, custom):
    account = acct.Account("fixture", "claude", "Fixture", home=str(tmp_path / "account") if custom else None)
    emit = AsyncMock()
    login = acct.LoginSession(account, emit, email="expected@example.test")
    asyncio.run(login._finish())
    assert not login.ok and login.error_code == "wrong_account" and not account.logged_in
    assert emit.call_args.args[1]["ok"] is False
    host = object.__new__(Server)
    host.cfg, host.accounts, host._live_checked = isolated_config, {account.id: account}, {}
    host._save_accounts()
    host.cfg = config.Config.load()
    host._load_accounts()
    restored = host.accounts[account.id]
    assert restored.expected_email == "expected@example.test"
    assert not asyncio.run(host._signed_in(restored, fresh=True))
    retry = acct.LoginSession(restored, AsyncMock())
    asyncio.run(retry._finish())
    assert not retry.ok and restored.expected_email == "expected@example.test"
    # A missing identity cannot make the rejected credential usable either.
    dummy_cli.pop("email")
    assert not asyncio.run(host._signed_in(restored, fresh=True))
    dummy_cli["email"] = "expected@example.test"
    retry = acct.LoginSession(restored, AsyncMock(), email="expected@example.test")
    asyncio.run(retry._finish())
    assert retry.ok and asyncio.run(host._signed_in(restored, fresh=True))


def test_login_without_reported_email_keeps_the_existing_flow(dummy_cli, tmp_path):
    dummy_cli.pop("email")
    account = acct.Account("fixture", "claude", "Fixture", home=str(tmp_path / "account"))
    login = acct.LoginSession(account, AsyncMock(), email="expected@example.test")
    asyncio.run(login._finish())
    assert login.ok and account.expected_email is None
    assert acct.refresh(account).logged_in


@pytest.mark.parametrize("key", ["dummy-api-key", "sk-ant-oat-dummy"])
@pytest.mark.parametrize("accepted", [False, True])
def test_replacement_clears_hold_only_after_validation(dummy_cli, monkeypatch, tmp_path, key, accepted):
    held = time.time()
    account = acct.Account("fixture", "claude", "Fixture", home=str(tmp_path / "account"),
                           api_key="dummy-old", auth_failed_at=held, expected_email="expected@example.test")
    monkeypatch.setattr(acct, "check_api_key", Mock(return_value=(accepted, "Dummy rejection")))
    monkeypatch.setattr(acct, "verify_signed_in", Mock(return_value=(accepted, "Dummy rejection")))
    result, ok, _ = acct.login_with_key(account, key)
    assert ok == accepted
    assert account.api_key == "dummy-old" and account.auth_failed_at == held
    if accepted:
        assert result.auth_failed_at is None and result.expected_email is None
        assert acct.refresh(result).logged_in and result.api_key == key
    else:
        assert result is account and acct.auth_broken(result)


@pytest.mark.parametrize("custom", [False, True])
@pytest.mark.parametrize("stores", ["file", "keychain", "both"])
def test_export_reads_each_profile_store_and_selects_renewed_record(monkeypatch, tmp_path, custom, stores):
    monkeypatch.setattr(acct, "machine_home", lambda _: tmp_path)
    monkeypatch.setattr(acct, "machine_home_moved", lambda _: None)
    account = acct.Account("fixture", "claude", "Fixture", home=str(tmp_path) if custom else None)
    old = {"claudeAiOauth": {"accessToken": "dummy-file", "expiresAt": 100}, "mcpOAuth": {"dummy": "not-exported"}}
    renewed = {"claudeAiOauth": {"accessToken": "dummy-keychain", "expiresAt": 200}}
    if stores != "keychain":
        acct._cred_path(account).write_text(json.dumps(old))
    read = Mock(return_value=json.dumps(renewed) if stores != "file" else None)
    monkeypatch.setattr(acct, "_keychain_read", read)
    assert acct.export_credentials(account) == {"claudeAiOauth": (old if stores == "file" else renewed)["claudeAiOauth"]}
    read.assert_called_once_with(acct.keychain_service(account))
    if stores == "both":
        old["claudeAiOauth"]["expiresAt"] = 300
        acct._cred_path(account).write_text(json.dumps(old))
        assert acct.export_credentials(account)["claudeAiOauth"]["accessToken"] == "dummy-file"
