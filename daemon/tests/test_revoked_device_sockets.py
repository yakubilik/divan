"""A device revoked while its sockets are open loses them.

    uv run python -m pytest -q tests/test_revoked_device_sockets.py

A token was checked when a socket opened and never again, so a phone revoked
from the CLI went on hearing every event and sending requests for as long as
its socket stayed up. The busy socket is cut at its next request; the idle one
by `close_revoked`, which the daemon runs every second.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

HOME = tempfile.mkdtemp(prefix="divan-revoked-")
os.environ["DIVAN_HOME"] = HOME
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402
from starlette.websockets import WebSocketDisconnect  # noqa: E402

from divan import config  # noqa: E402
from divan.config import Config  # noqa: E402
from divan.server import Server  # noqa: E402


def closed(ws) -> bool:
    try:
        for _ in range(50):
            ws.receive_text()
    except WebSocketDisconnect:
        return True
    return False


def test_a_revoked_devices_open_sockets_are_closed(monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", Path(HOME))
    monkeypatch.setattr(config, "CONFIG_PATH", Path(HOME) / "config.toml")
    monkeypatch.setattr(config, "LOG_DIR", Path(HOME) / "logs")
    dev, token = Config.load().add_device("phone")
    srv = Server(Config.load())
    try:
        with TestClient(srv.app) as client:
            with client.websocket_connect(f"/ws?token={token}") as busy, \
                    client.websocket_connect(f"/ws?token={token}") as idle:
                for ws in (busy, idle):
                    assert json.loads(ws.receive_text())["event"] == "host.status"
                Config.load().revoke(dev.id)        # `divan revoke`, another process
                assert client.get("/files", params={"path": "/x", "token": token}).status_code == 401
                busy.send_text(json.dumps({"id": 1, "type": "ping", "data": {}}))
                assert closed(busy)
                client.portal.call(srv.close_revoked)
                assert closed(idle)
                assert not srv.clients
    finally:
        shutil.rmtree(HOME, ignore_errors=True)
