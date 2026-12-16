"""A device paired from the CLI must survive the running daemon's next save.

The daemon saves config.toml every few seconds. Each save wrote the device list
it had in memory, so a `divan pair` made while it ran was gone before the link
could be used (27 Nov 2026, pairing a second Mac as a peer).
"""
from pathlib import Path

from divan import config
from divan.config import Config


def _isolate(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.toml")
    monkeypatch.setattr(config, "LOG_DIR", tmp_path / "logs")
    Config().save()


def test_cli_pair_survives_daemon_save(tmp_path: Path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    daemon = Config.load()
    dev, token = Config.load().add_device("peer")

    daemon.pool = {"enabled": True}
    daemon.save()

    after = Config.load()
    assert dev.id in after.devices
    assert after.pool == {"enabled": True}
    assert daemon.find_device_by_token(token) is not None


def test_cli_revoke_survives_daemon_save(tmp_path: Path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    dev, token = Config.load().add_device("phone")
    daemon = Config.load()

    Config.load().revoke(dev.id)
    daemon.save()

    after = Config.load()
    assert dev.id not in after.devices
    assert after.was_revoked(token)
    assert daemon.find_device_by_token(token) is None


def test_daemon_revoke_is_not_undone_by_disk(tmp_path: Path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    dev, token = Config.load().add_device("phone")
    daemon = Config.load()
    other, _ = Config.load().add_device("cli")   # the file changes meanwhile

    daemon.revoke(dev.id)

    after = Config.load()
    assert dev.id not in after.devices
    assert other.id in after.devices
    assert after.was_revoked(token)


def test_a_daemon_save_racing_a_cli_revoke_does_not_undo_it(tmp_path: Path, monkeypatch):
    """The CLI's revoke lands while the daemon is between reading the file and
    writing it back: it must wait for the daemon, not be written over."""
    import threading
    import time
    _isolate(tmp_path, monkeypatch)
    dev, token = Config.load().add_device("phone")
    daemon = Config.load()
    dumps = config.tomli_w.dumps
    cli = []

    def daemon_mid_save(data):
        if not cli:
            t = threading.Thread(target=lambda: Config.load().revoke(dev.id))
            cli.append(t)
            t.start()
            time.sleep(0.3)             # unlocked, the revoke is written by now
        return dumps(data)

    monkeypatch.setattr(config.tomli_w, "dumps", daemon_mid_save)
    daemon.save()
    cli[0].join(5)

    after = Config.load()
    assert dev.id not in after.devices
    assert after.was_revoked(token)


def test_the_running_daemon_refuses_a_token_revoked_elsewhere_at_once(tmp_path: Path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    dev, token = Config.load().add_device("phone")
    daemon = Config.load()
    assert daemon.find_device_by_token(token) is not None

    Config.load().revoke(dev.id)        # `divan revoke`, nothing else in between

    assert daemon.find_device_by_token(token) is None


def test_a_device_the_daemon_adds_survives_its_next_save(tmp_path: Path, monkeypatch):
    """The daemon's own pairing (link.py) writes only its new device onto the
    file: the device is found by its token at once, the daemon's next save
    keeps it with what was set on it since, and a `divan pair` made since the
    daemon last read the file is kept as well."""
    _isolate(tmp_path, monkeypatch)
    daemon = Config.load()
    peer, peer_token = Config.load().add_device("peer")

    dev, token = daemon.add_device("phone")
    assert daemon.find_device_by_token(token) is dev
    assert dev.id in Config.load().devices
    dev.link_fp = "ab" * 32
    daemon.save()

    after = Config.load()
    assert after.devices[dev.id].link_fp == "ab" * 32
    assert peer.id in after.devices
    assert daemon.find_device_by_token(token) is dev
    assert daemon.find_device_by_token(peer_token) is not None
