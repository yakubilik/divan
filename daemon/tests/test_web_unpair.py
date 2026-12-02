"""An acknowledged self-revocation persists for only the requesting device."""
import asyncio
from types import SimpleNamespace

from divan import config
from divan.config import Config, Device
from divan.server import Server


def test_self_revocation_is_durable_before_acknowledgement(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.toml")
    monkeypatch.setattr(config, "LOG_DIR", tmp_path / "logs")
    cfg = Config()
    tokens = {"browser": "dummy-browser-token", "other": "dummy-other-token"}
    for name, token in tokens.items():
        cfg.devices[name] = Device(name, name, Config.hash_token(token), 1.0)
    cfg.save()
    dev = cfg.find_device_by_token(tokens["browser"])
    assert dev is not None

    result = asyncio.run(Server.h_device_revoke_self(SimpleNamespace(cfg=cfg), dev, {}))

    assert result == {}
    persisted = Config.load()
    assert persisted.find_device_by_token(tokens["browser"]) is None
    assert persisted.was_revoked(tokens["browser"])
    assert persisted.find_device_by_token(tokens["other"]).id == "other"
