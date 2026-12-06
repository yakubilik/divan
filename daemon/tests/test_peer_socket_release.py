"""A browser's socket to a peer is not kept for its next one when that would
leave something on the peer held: a mouse button pressed on its screen, or a
session of a device that was revoked while it sat idle. Either way the socket
to the peer is closed at once, so the peer releases what was tied to it.

    uv run python -m pytest -q tests/test_peer_socket_release.py
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

HOME = tempfile.mkdtemp(prefix="divan-peer-release-")
os.environ["DIVAN_HOME"] = HOME
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402
from starlette.websockets import WebSocketDisconnect  # noqa: E402

from divan import config  # noqa: E402
from divan import fleet as fleetmod  # noqa: E402
from divan.config import Config  # noqa: E402
from divan.server import Server  # noqa: E402

HELLO = json.dumps({"seq": 1, "chat_id": None, "event": "host.status", "data": {}})


class FakePeer:
    """The peer's end of a dialled socket: answers every request with `ok`."""

    def __init__(self):
        self.close_code = None
        self.sent: list[str] = []
        self._q: asyncio.Queue | None = None

    def _queue(self) -> asyncio.Queue:
        if self._q is None:
            self._q = asyncio.Queue()
        return self._q

    async def send(self, text: str) -> None:
        self.sent.append(text)
        rid = json.loads(text).get("id")
        await self._queue().put(json.dumps({"id": rid, "type": "ok", "data": {}}))

    async def close(self) -> None:
        if self.close_code is None:
            self.close_code = 1000
            await self._queue().put(None)

    def __aiter__(self):
        return self

    async def __anext__(self) -> str:
        msg = await self._queue().get()
        if msg is None:
            raise StopAsyncIteration
        return msg


def closed(ws) -> bool:
    try:
        for _ in range(50):
            ws.receive_text()
    except WebSocketDisconnect:
        return True
    return False


def setup(monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", Path(HOME))
    monkeypatch.setattr(config, "CONFIG_PATH", Path(HOME) / "config.toml")
    monkeypatch.setattr(config, "LOG_DIR", Path(HOME) / "logs")
    dev, token = Config.load().add_device("phone")
    srv = Server(Config.load())
    peer, _ = srv.peers.put({"host": "127.0.0.1", "port": 1, "token": "t"}, "other", None)
    dialled: list[FakePeer] = []

    async def dial(host, port, token, once=False):
        up = FakePeer()
        dialled.append(up)
        return up, HELLO

    monkeypatch.setattr(fleetmod, "dial", dial)
    return srv, dev, token, peer, dialled


def settle(cond) -> bool:
    for _ in range(100):
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_a_socket_that_pressed_a_button_on_the_peer_is_closed_not_kept(monkeypatch):
    srv, dev, token, peer, dialled = setup(monkeypatch)
    try:
        with TestClient(srv.app) as client:
            # Routine use: the socket is kept for the browser's next one.
            with client.websocket_connect(f"/peer/{peer.id}/ws?token={token}") as ws:
                assert json.loads(ws.receive_text())["event"] == "host.status"
                ws.send_text(json.dumps({"id": 1, "type": "chat.list", "data": {}}))
                assert json.loads(ws.receive_text())["id"] == 1
            assert settle(lambda: len(srv.peer_spares) == 1)
            assert dialled[0].close_code is None
            # A drag that never let go: the browser leaves mid-press.
            with client.websocket_connect(f"/peer/{peer.id}/ws?token={token}") as ws:
                assert json.loads(ws.receive_text())["event"] == "host.status"
                ws.send_text(json.dumps({"id": 2, "type": "screen.input",
                                         "data": {"kind": "down", "x": 0.5, "y": 0.5}}))
                assert json.loads(ws.receive_text())["id"] == 2
            assert len(dialled) == 1            # the kept socket was reused
            assert settle(lambda: dialled[0].close_code is not None)
            assert len(srv.peer_spares) == 0
    finally:
        shutil.rmtree(HOME, ignore_errors=True)


def test_an_idle_socket_of_a_revoked_device_is_closed_not_kept(monkeypatch):
    srv, dev, token, peer, dialled = setup(monkeypatch)
    try:
        with TestClient(srv.app) as client:
            with client.websocket_connect(f"/peer/{peer.id}/ws?token={token}") as ws:
                assert json.loads(ws.receive_text())["event"] == "host.status"
                Config.load().revoke(dev.id)        # `divan revoke`, another process
                client.portal.call(srv.close_revoked)
                assert closed(ws)
                ws.close(1000)      # the browser's answer to the close, as a real one sends it
                assert settle(lambda: dialled[0].close_code is not None)
                assert settle(lambda: not srv.peer_socks)
                assert len(srv.peer_spares) == 0
    finally:
        shutil.rmtree(HOME, ignore_errors=True)
