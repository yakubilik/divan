"""A command's throwaway device must not put back settings the daemon wrote meanwhile.

`divan captcha` and friends load config.toml, mint a device, talk to the daemon
for as long as the call takes, then drop the device. Saving their own copy at
the end undid whatever the daemon had saved in between — on 23 Nov 2026 the
account pool, switched on from the phone, was off on disk again.

Minting the device did the same at the start of the call. On 15 Dec 2026 a
helper that loaded config.toml once and then called the daemon every 20 s for
hours wrote its old picture of the file back on every call: whatever had been
written since it started (a pool switched on, an `[executor]` table, an
account's key expiry) was gone again within seconds.
"""
import asyncio
import json
import tomllib
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import websockets

from divan import config
from divan import __main__ as cli
from divan.config import Config

EXPIRES = 1_800_000_000.0
EXECUTOR = '\n[executor]\npeer = "thinkpad"\nkeep_local = ["~/projects/secret"]\n'


def _isolate(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.toml")
    monkeypatch.setattr(config, "LOG_DIR", tmp_path / "logs")
    Config().save()


def _write_settings_elsewhere() -> None:
    """What the daemon and a person write while a command holds an old copy:
    the pool switched on from the phone, an account whose key has an expiry,
    and an `[executor]` table added to the file by hand."""
    daemon = Config.load()
    daemon.pool = {"enabled": True}
    daemon.accounts = {"claude-2": {"provider": "claude", "label": "work",
                                    "api_key": "not-a-real-key", "key_expires_at": EXPIRES}}
    daemon.save()
    with open(config.CONFIG_PATH, "a") as f:
        f.write(EXECUTOR)


def _assert_settings_kept() -> None:
    raw = tomllib.loads(config.CONFIG_PATH.read_text())
    assert raw["pool"] == {"enabled": True}
    assert raw["accounts"]["claude-2"]["key_expires_at"] == EXPIRES
    assert raw["executor"] == {"peer": "thinkpad", "keep_local": ["~/projects/secret"]}


def test_dropping_call_device_keeps_daemon_writes(tmp_path: Path, monkeypatch):
    _isolate(tmp_path, monkeypatch)

    command = Config.load()
    dev, _ = command.add_device("cli")

    # The daemon, during the call: the phone switches the pool on.
    daemon = Config.load()
    daemon.pool = {"enabled": True}
    daemon.save()

    command.drop_call_device(dev.id)

    after = Config.load()
    assert after.pool == {"enabled": True}
    assert dev.id not in after.devices
    assert dev.id not in command.devices


def test_adding_a_device_keeps_settings_written_since_the_load(tmp_path: Path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    command = Config.load()             # read hours ago
    _write_settings_elsewhere()

    dev, token = command.add_device("cli")

    _assert_settings_kept()
    on_disk = tomllib.loads(config.CONFIG_PATH.read_text())["devices"]
    assert on_disk[dev.id]["token_hash"] == Config.hash_token(token)
    assert command.devices[dev.id] is dev
    assert command.find_device_by_token(token) is dev
    assert Config.load().find_device_by_token(token) is not None


def test_a_device_added_from_an_old_copy_can_still_be_revoked_elsewhere(tmp_path: Path, monkeypatch):
    """The command's copy holds the device as one that is on disk: when another
    process takes it off the file, the command lets go of it too."""
    _isolate(tmp_path, monkeypatch)
    command = Config.load()
    dev, token = command.add_device("cli")

    Config.load().drop_call_device(dev.id)

    assert command.find_device_by_token(token) is None
    assert dev.id not in command.devices


def test_adding_a_device_with_no_file_yet_writes_this_copy(tmp_path: Path, monkeypatch):
    """No file, nothing to write over: the copy in hand is the file, settings and all."""
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.toml")
    monkeypatch.setattr(config, "LOG_DIR", tmp_path / "logs")
    cfg = Config()
    cfg.allowed_roots = ["/somewhere"]

    dev, token = cfg.add_device("phone")

    after = Config.load()
    assert after.allowed_roots == ["/somewhere"]
    assert after.find_device_by_token(token) is not None
    assert cfg.devices[dev.id] is dev


def test_protocol_round_trips_keep_settings_written_since_the_load(tmp_path: Path, monkeypatch):
    """The helper of 15 Dec: one load, then `_protocol` call after call, while
    the daemon and a person write settings before and during each call."""
    _isolate(tmp_path, monkeypatch)
    helper = Config.load()              # loaded once, at the start of the night
    _write_settings_elsewhere()
    seen: list[str | None] = []
    held: list[bool] = []

    async def answer(ws):
        """The daemon: knows the call's token from the file as it is now, finds
        the settings written before the call still there, and while it works
        the phone changes a setting, which is written down."""
        token = parse_qs(urlparse(ws.request.path).query)["token"][0]
        dev = Config.load().find_device_by_token(token)
        seen.append(dev.name if dev else None)
        raw = tomllib.loads(config.CONFIG_PATH.read_text())
        held.append(raw.get("pool", {}).get("enabled") is True and "claude-2" in raw.get("accounts", {})
                    and "executor" in raw)
        msg = json.loads(await ws.recv())
        phone = Config.load()
        phone.pool = {"enabled": True, "turn": len(seen)}
        phone.save()
        await ws.send(json.dumps({"id": msg["id"], "type": "ok", "data": {"n": len(seen)}}))

    async def calls() -> list[dict]:
        async with websockets.serve(answer, "127.0.0.1", 0) as server:
            helper.port = server.sockets[0].getsockname()[1]
            return [await cli._protocol(helper, "project.list", {}) for _ in range(3)]

    answers = asyncio.run(calls())

    assert answers == [{"n": 1}, {"n": 2}, {"n": 3}]
    assert seen == ["cli", "cli", "cli"]
    assert held == [True, True, True]
    raw = tomllib.loads(config.CONFIG_PATH.read_text())
    assert raw["pool"] == {"enabled": True, "turn": 3}
    assert raw["accounts"]["claude-2"]["key_expires_at"] == EXPIRES
    assert raw["executor"] == {"peer": "thinkpad", "keep_local": ["~/projects/secret"]}
    assert not any(d.get("name") == "cli" for d in raw.get("devices", {}).values())
    assert not any(d.name == "cli" for d in helper.devices.values())
