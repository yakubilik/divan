"""What the web panel's dictation and calls need of `/talk` and the phone's do
not: the panel's own names given to the recogniser, and the way to a computer
the panel only reaches through another one (`/peer/<id>/talk`).

    uv run python -m pytest -q tests/test_panel_dictation.py
"""
from __future__ import annotations

import asyncio
import json
import threading
import tomllib
from types import SimpleNamespace

import pytest
import tomli_w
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


def test_the_close_says_whether_the_dictation_is_to_be_dialled_again():
    codes = []

    class Socket:
        async def close(self, code):
            codes.append(code)
    svc = SimpleNamespace(server=None, dictations={}, link=SimpleNamespace(done=lambda: None))
    for reason in ("done", "replaced", "revoked", "engine", "shutdown"):
        call = DictationCall(svc, SimpleNamespace(id="d"), {"lang": "en", "codecs": ["pcm16"]})
        call.ws = Socket()
        asyncio.run(call.end(reason))
    assert codes == [1000, 1000, 4401, 1011, 1012]


class Peer:
    """A computer's `/talk` on a port of its own, keeping what it was sent. A
    dictation is said `ready`, a frame is answered with a word and `end` with
    `done`. A call is said `ready` and a greeting's first frame of voice, a
    frame is answered with `state`, and `bye` with `bye`."""

    def __init__(self):
        self.auth, self.paths, self.got = [], [], []
        self.breaks = False         # the line goes at the first sound, with no goodbye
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

    VOICE = b"\x02" + (1).to_bytes(4, "big") + (1).to_bytes(2, "big") + b"\x05\x00" * 480

    async def answer(self, ws):
        self.auth.append(ws.request.headers.get("authorization"))
        self.paths.append(ws.request.path)
        call = False
        async for msg in ws:
            self.got.append(msg)
            if isinstance(msg, bytes):
                if self.breaks:
                    ws.transport.abort()
                    return
                await ws.send(json.dumps({"t": "state", "s": "hearing"}) if call
                              else json.dumps({"t": "words", "n": 1, "text": "hello", "final": False}))
                continue
            m = json.loads(msg)
            if m["t"] == "hello" and m.get("mode") == "dictate":
                await ws.send(json.dumps({"t": "ready", "mode": "dictate", "codec": "pcm16"}))
            elif m["t"] == "hello":
                call = True
                await ws.send(json.dumps({"t": "ready", "call": "k1", "codec": "pcm16", "down_rate": 24000}))
                await ws.send(json.dumps({"t": "utt", "utt": 1, "eos_t": None}))
                await ws.send(self.VOICE)
            elif m["t"] == "end":
                await ws.send(json.dumps({"t": "done", "phrases": 1}))
                return
            elif m["t"] == "bye":
                await ws.send(json.dumps({"t": "bye", "reason": "hangup"}))
                return

    def stop(self):
        self.loop.call_soon_threadsafe(self.server.close)
        self.thread.join(5)


def test_a_dictation_and_a_call_reach_a_peer_through_the_gateway_for_a_browser_allowed_it(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.toml")
    monkeypatch.setattr(config, "LOG_DIR", tmp_path / "logs")
    dev, token = Config.load().add_device("browser")
    other, other_token = Config.load().add_device("somebody else's browser")
    # Two people on the gateway, written by hand as `people` always is; the
    # peer is the first one's, as `fleet.add` registers it for her device.
    path = tmp_path / "config.toml"
    raw = tomllib.loads(path.read_text())
    path.write_text(tomli_w.dumps({**raw, "people": {"ada": [dev.id], "bo": [other.id]}}))
    srv = Server(Config.load())
    far = Peer()
    try:
        peer, _ = srv.peers.put({"host": "127.0.0.1", "port": far.port, "token": "gateway-credential"}, "other", "ada")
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
                with pytest.raises(WebSocketDisconnect) as over:
                    ws.receive_json()
                assert over.value.code == 1000
            # The peer is given this computer's credential, never the browser's token.
            assert far.auth == ["Bearer gateway-credential"] and far.paths == ["/talk"]
            assert far.got == [json.dumps(hello), frame, json.dumps({"t": "end"})]

            # A call, both ways: its hello, the caller's sound and the hang-up
            # up; `ready`, the voice (binary, as it was sent) and `bye` back.
            call = {"t": "hello", "v": 1, "kind": "chat", "chat_id": "c1", "lang": "tr", "codecs": ["pcm16"]}
            with client.websocket_connect(f"/peer/{peer.id}/talk?token={token}") as ws:
                ws.send_text(json.dumps(call))
                assert ws.receive_json() == {"t": "ready", "call": "k1", "codec": "pcm16", "down_rate": 24000}
                assert ws.receive_json() == {"t": "utt", "utt": 1, "eos_t": None}
                assert ws.receive_bytes() == Peer.VOICE
                ws.send_bytes(frame)
                assert ws.receive_json() == {"t": "state", "s": "hearing"}
                ws.send_text(json.dumps({"t": "bye"}))
                assert ws.receive_json() == {"t": "bye", "reason": "hangup"}
                with pytest.raises(WebSocketDisconnect):
                    ws.receive_json()
            assert far.auth[-1] == "Bearer gateway-credential" and far.paths == ["/talk", "/talk"]
            assert far.got[3:] == [json.dumps(call), frame, json.dumps({"t": "bye"})]

            # A peer whose line breaks is not a dictation that is over: the
            # browser is told by the code to dial again.
            before, far.breaks = (list(far.auth), list(far.got)), True
            with client.websocket_connect(f"/peer/{peer.id}/talk?token={token}") as ws:
                ws.send_text(json.dumps(hello))
                assert ws.receive_json()["t"] == "ready"
                ws.send_bytes(frame)
                with pytest.raises(WebSocketDisconnect) as broke:
                    ws.receive_json()
                assert broke.value.code == 1011
            (far.auth, far.got), far.breaks = before, False

            # Somebody else's browser is not allowed that peer: neither a call
            # nor a dictation is passed on, as `/peer/<id>/ws` passes nothing.
            for asked in (call, hello):
                with pytest.raises(WebSocketDisconnect) as refused:
                    with client.websocket_connect(f"/peer/{peer.id}/talk?token={other_token}") as ws:
                        ws.send_text(json.dumps(asked))
                        ws.receive_json()
                assert refused.value.code == 1008
            with pytest.raises(WebSocketDisconnect) as refused:
                with client.websocket_connect(f"/peer/{peer.id}/ws?token={other_token}") as ws:
                    ws.receive_json()
            assert refused.value.code == 1008
            assert len(far.auth) == 2 and len(far.got) == 6, "the peer was never dialled for it"

            # A first frame that is not a hello opens nothing.
            with client.websocket_connect(f"/peer/{peer.id}/talk?token={token}") as ws:
                ws.send_text(json.dumps({"t": "ping", "n": 1}))
                with pytest.raises(WebSocketDisconnect):
                    ws.receive_json()
            assert len(far.got) == 6

            dialled = len(far.auth)
            with client.websocket_connect(f"/peer/{peer.id}/talk?token=wrong") as ws:
                with pytest.raises(WebSocketDisconnect) as refused:
                    ws.receive_json()
            assert refused.value.code == 4401 and len(far.auth) == dialled, "a wrong token never dials the peer"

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


def test_a_phrase_that_only_repeats_the_lead_in_is_heard_again_without_it(tmp_path, monkeypatch):
    from divan import server as server_mod
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.toml")
    monkeypatch.setattr(config, "LOG_DIR", tmp_path / "logs")
    _, token = Config.load().add_device("browser")
    srv = Server(Config.load())
    leads: list = []
    alone = "Shall we eat?"

    async def yes():
        return True

    async def hear(data, prompt=None, language=None, peek=False):
        leads.append(prompt)
        return {"text": "We test on Friday." if "Friday" in (prompt or "") else alone, "language": "en"}
    monkeypatch.setattr(srv, "learn_transcription", yes)
    monkeypatch.setattr(server_mod, "dictate", hear)
    with TestClient(srv.app) as client:
        def say():
            return client.post("/dictate", params={"prompt": "Quire", "lang": "en", "context": "We test on Friday."},
                               headers={"authorization": f"Bearer {token}"}, content=b"\x01\x00" * 16000).json()["text"]
        assert say() == "Shall we eat?" and leads == ["Quire We test on Friday.", "Quire"]
        alone = "We test on Friday."
        assert say() == "We test on Friday.", "said twice, written twice"
