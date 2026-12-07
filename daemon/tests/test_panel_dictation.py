"""What the web panel's dictation needs of `/talk` and the phone's does not:
the panel's own names given to the recogniser, and the way to a computer the
panel only reaches through another one (`/peer/<id>/talk`).

    uv run python -m pytest -q tests/test_panel_dictation.py
"""
from __future__ import annotations

import asyncio
import json
import threading
from types import SimpleNamespace

import pytest
import websockets
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from divan import config
from divan.config import Config
from divan.server import Server
from divan.talk.dictation import DictationCall


def test_the_panels_names_stand_in_for_the_computers_own():
    server = SimpleNamespace(policy=SimpleNamespace(list_projects=lambda: [{"name": "shop"}]),
                             db=SimpleNamespace(get_chat=lambda cid: None))

    def hint(**hello):
        return DictationCall(SimpleNamespace(server=server), SimpleNamespace(id="d"),
                             {"lang": "en", "codecs": ["pcm16"], **hello})._hint()
    assert hint(prompt="Quire, studio, commit.") == "Quire, studio, commit."
    # As long as POST /dictate takes it, so the work words at its end are kept.
    assert len(hint(prompt="Quire, " * 900)) == 600
    assert hint().startswith("shop, ") and hint(prompt=7) == hint(prompt=" ") == hint()


def test_a_busy_computer_keeps_the_chats_title_and_the_work_words():
    projects = [{"name": "build"}, *({"name": f"project-number-{i}"} for i in range(40))]
    server = SimpleNamespace(policy=SimpleNamespace(list_projects=lambda: projects),
                             db=SimpleNamespace(get_chat=lambda cid: {"title": "Payment page bug"}))
    hint = DictationCall(SimpleNamespace(server=server), SimpleNamespace(id="d"),
                         {"lang": "tr", "codecs": ["pcm16"], "chat_id": "c1"})._hint()
    assert len(hint) <= DictationCall.HINT_CHARS
    assert hint.startswith("project-number-0, ")  # a project called "build" stays a work word, last
    assert hint.endswith("Payment page bug, " + ", ".join(DictationCall.TRADE))


class Peer:
    """A computer's `/talk` on a port of its own: says `ready`, answers a frame
    with a word and `end` with `done`, and keeps what it was sent."""

    def __init__(self):
        self.auth, self.paths, self.got = [], [], []
        self.loop = asyncio.new_event_loop()
        up = threading.Event()

        async def serve():
            self.server = await websockets.serve(self.answer, "127.0.0.1", 0)
            self.port = self.server.sockets[0].getsockname()[1]
            up.set()
            await self.server.wait_closed()
        self.thread = threading.Thread(target=self.loop.run_until_complete, args=(serve(),), daemon=True)
        self.thread.start()
        assert up.wait(5)

    async def answer(self, ws):
        self.auth.append(ws.request.headers.get("authorization"))
        self.paths.append(ws.request.path)
        async for msg in ws:
            self.got.append(msg)
            if isinstance(msg, bytes):
                await ws.send(json.dumps({"t": "words", "n": 1, "text": "hello", "final": False}))
            elif json.loads(msg)["t"] == "hello":
                await ws.send(json.dumps({"t": "ready", "mode": "dictate", "codec": "pcm16"}))
            elif json.loads(msg)["t"] == "end":
                await ws.send(json.dumps({"t": "done", "phrases": 1}))
                return

    def stop(self):
        self.loop.call_soon_threadsafe(self.server.close)
        self.thread.join(5)


def test_a_dictation_reaches_a_peer_through_the_gateway_and_a_call_does_not(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.toml")
    monkeypatch.setattr(config, "LOG_DIR", tmp_path / "logs")
    dev, token = Config.load().add_device("browser")
    srv = Server(Config.load())
    far = Peer()
    try:
        peer, _ = srv.peers.put({"host": "127.0.0.1", "port": far.port, "token": "gateway-credential"}, "other", None)
        hello = {"t": "hello", "v": 1, "mode": "dictate", "lang": "tr", "codecs": ["pcm16"]}
        frame = b"\x01" + b"\x00" * 8 + b"\x07" * 640
        with TestClient(srv.app) as client:
            with client.websocket_connect(f"/peer/{peer.id}/talk?token={token}") as ws:
                ws.send_text(json.dumps(hello))
                assert ws.receive_json()["t"] == "ready"
                ws.send_bytes(frame)
                assert ws.receive_json()["text"] == "hello"
                ws.send_text(json.dumps({"t": "end"}))
                assert ws.receive_json()["t"] == "done"
                with pytest.raises(WebSocketDisconnect):
                    ws.receive_json()
            # The peer is given this computer's credential, never the browser's token.
            assert far.auth == ["Bearer gateway-credential"] and far.paths == ["/talk"]
            assert far.got == [json.dumps(hello), frame, json.dumps({"t": "end"})]

            with client.websocket_connect(f"/peer/{peer.id}/talk?token={token}") as ws:
                ws.send_text(json.dumps({"t": "hello", "v": 1, "kind": "general", "lang": "tr"}))
                with pytest.raises(WebSocketDisconnect):
                    ws.receive_json()
            assert len(far.got) == 3, "a call is not passed on"

            with client.websocket_connect(f"/peer/{peer.id}/talk?token=wrong") as ws:
                with pytest.raises(WebSocketDisconnect) as refused:
                    ws.receive_json()
            assert refused.value.code == 4401 and len(far.auth) == 2

            # Revoked in the middle of a sentence: closed like its other sockets.
            with client.websocket_connect(f"/peer/{peer.id}/talk?token={token}") as ws:
                ws.send_text(json.dumps(hello))
                assert ws.receive_json()["t"] == "ready"
                Config.load().revoke(dev.id)
                client.portal.call(srv.close_revoked)
                with pytest.raises(WebSocketDisconnect) as refused:
                    ws.receive_json()
                assert refused.value.code == 4401
                ws.close(1000)      # the browser's answer to the close, as a real one sends it
    finally:
        far.stop()
