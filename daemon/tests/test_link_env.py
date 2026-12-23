"""The link door a shared Mac's launchd job opens for a person's daemon
(`DIVAN_LINK_PORT`, `DIVAN_LINK_TUNNEL`; docs/MULTIUSER.md): this process runs
it, and config.toml never hears of it.

    python -m pytest -q tests/test_link_env.py
"""
from __future__ import annotations

import tomllib

from divan import config
from divan.config import Config


def test_the_door_from_the_environment_is_never_written_back(monkeypatch):
    cfg = Config.load()
    cfg.link, cfg.link_port, cfg.link_tunnel = False, 0, ""
    cfg.save()
    monkeypatch.setenv("DIVAN_LINK_PORT", "8902")
    monkeypatch.setenv("DIVAN_LINK_TUNNEL", "mira-link.example.org")
    cfg = Config.load()
    assert (cfg.link, cfg.resolve_link_port(), cfg.resolve_link_carrier_port(), cfg.link_tunnel) == \
        (True, 8902, 8903, "mira-link.example.org")
    cfg.save()
    raw = tomllib.loads(config.CONFIG_PATH.read_text())
    assert (raw["link"], raw["link_port"], raw["link_tunnel"]) == (False, 0, "")
    assert cfg.link and cfg.link_port == 8902, "a save keeps what this process runs"
    monkeypatch.setenv("DIVAN_LINK_PORT", "not a port")
    assert not Config.load().link
    monkeypatch.delenv("DIVAN_LINK_PORT")
    assert not Config.load().link
