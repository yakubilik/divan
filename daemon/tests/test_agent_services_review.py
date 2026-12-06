"""Service lifecycle regressions using temporary state and dummy providers only."""
import asyncio
import itertools
import os
import subprocess
import sys
import tomllib
from pathlib import Path
from unittest.mock import Mock

import pytest
import tomli_w

from divan import config, looplag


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
