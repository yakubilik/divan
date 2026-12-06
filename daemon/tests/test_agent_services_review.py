"""Service lifecycle regressions using temporary state and dummy providers only."""
import asyncio
import itertools
import json
import os
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import tomli_w

from divan import accounts as acct, config, looplag
from divan.server import Server


@pytest.fixture
def isolated_config(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.toml")
    monkeypatch.setattr(config, "LOG_DIR", tmp_path / "logs")
    return config.Config.load()


def test_record_preserves_external_switch_and_path_edits(isolated_config):
    cfg = isolated_config
    raw = tomllib.loads(config.CONFIG_PATH.read_text())
    changes = {"auto_update": False, "allowed_roots": ["/fixture/allowed"],
               "denied_paths": ["/fixture/denied"]}
    config.CONFIG_PATH.write_text(tomli_w.dumps({**raw, **changes}))
    cfg.record()
    loaded = config.Config.load()
    assert all(getattr(loaded, key) == value for key, value in changes.items())
    # Explicit in-process changes still save, including lists changed in place.
    cfg.auto_update = True
    cfg.allowed_roots.append("/fixture/second")
    cfg.denied_paths.clear()
    cfg.save()
    loaded = config.Config.load()
    assert loaded.auto_update and loaded.allowed_roots == ["/fixture/allowed", "/fixture/second"]
    assert loaded.denied_paths == []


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


@pytest.mark.parametrize("missing", [False, True])
def test_lag_watch_survives_unavailable_load_average(monkeypatch, caplog, missing):
    if missing:
        monkeypatch.delattr(looplag.os, "getloadavg", raising=False)
    else:
        monkeypatch.setattr(looplag.os, "getloadavg", Mock(side_effect=OSError("Unavailable")), raising=False)
    thread = Mock()
    monkeypatch.setattr(looplag.threading, "Thread", thread)
    monkeypatch.setattr(looplag.time, "monotonic", lambda: next(ticks))
    ticks = itertools.count()
    calls = 0
    async def sleep(_):
        nonlocal calls
        calls += 1
        if calls == 3:
            raise asyncio.CancelledError
    monkeypatch.setattr(looplag.asyncio, "sleep", sleep)
    watch = looplag.LoopWatch(every=0.1, threshold=0.1)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(watch.run())
    assert watch.worst > 0 and calls == 3
    assert caplog.text.count("load unavailable") == 2
    assert thread.call_args.kwargs["args"][0].is_set()


def test_server_can_initialize_when_office_has_no_unix_hook_apis(tmp_path):
    script = r'''
import asyncio, builtins, os, subprocess
from pathlib import Path
from unittest.mock import Mock
Path.home = classmethod(lambda cls: Path(os.environ["DIVAN_HOME"]))
subprocess.run = Mock(side_effect=AssertionError("No real CLI or keychain"))
original = builtins.__import__
def importing(name, *args, **kwargs):
    # Other modules already choose platform-specific implementations. Only
    # Office's import is under test; the interpreter itself is still POSIX.
    if name == "fcntl" and args and args[0].get("__name__") == "divan.office":
        raise ImportError("No fcntl on native Windows")
    return original(name, *args, **kwargs)
builtins.__import__ = importing
if hasattr(os, "getuid"):
    del os.getuid
from divan.server import Server
from divan.config import Config
async def check():
    for enabled in (False, True):
        server = Server(Config(office=enabled))
        try:
            await server._start_office()
            if enabled:
                await server._office_task
                assert server.office.mode == "unsupported"
                chat = server.db.create_chat(provider="claude", model="dummy", cwd=os.environ["DIVAN_HOME"], title="Fixture")
                first = server.office_feed.poll(0)
                assert first["rooms"]["count"] == 1 and len(first["backlog"]) == 2
            else:
                assert server._office_task is None
        finally:
            server.db._c.close()
asyncio.run(check())
'''
    env = {**os.environ, "DIVAN_HOME": str(tmp_path), "DIVAN_LANG_DIR": str(tmp_path / "lang"),
           "PYTHONPATH": str(Path(__file__).resolve().parents[1])}
    result = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr
