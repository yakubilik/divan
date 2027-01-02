"""Server lifecycle, tunnel revocation, demo guards, fleet relay, and resident routines."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time
import tomllib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
import tomli_w
from starlette.requests import Request

from divan import (
    accounts as acct,
    agent_memory,
    agents,
    attachments,
    config,
    fleet as fleetmod,
    hermes,
    server as servermod,
    tools,
    transcribe as transcribemod,
    ustabasi as ustabasimod,
    utf8,
)
from divan.config import Config
from divan.errors import Err
from divan.providers.base import ProviderConfig
from divan.providers.claude import ClaudeProvider
from divan.providers.codex import CodexProvider
from divan.providers.gemini import GeminiProvider
from divan.security import ACCESS_EMAIL, SOCKET_PEER
from divan.server import Conn, Outbox, ResidentHost, Server
from divan.talk import service as talk_service


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    home = tmp_path / "divan-home"
    uploads = home / "uploads"
    scratch = home / "scratch"
    panel_agents = home / "panel-agents"
    for folder in (home, uploads, scratch, panel_agents, home / "logs"):
        folder.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(config, "CONFIG_DIR", home)
    monkeypatch.setattr(config, "CONFIG_PATH", home / "config.toml")
    monkeypatch.setattr(config, "DB_PATH", home / "divan.sqlite")
    monkeypatch.setattr(config, "LOG_DIR", home / "logs")
    monkeypatch.setattr(config, "UPLOAD_DIR", uploads)
    monkeypatch.setattr(config, "SCRATCH_DIR", scratch)
    monkeypatch.setattr(servermod, "CONFIG_DIR", home)
    monkeypatch.setattr(servermod, "DB_PATH", home / "divan.sqlite")
    monkeypatch.setattr(servermod, "UPLOAD_DIR", uploads)
    monkeypatch.setattr(Server, "FOLLOW_STATE", home / "ustabasi-follow.json")
    monkeypatch.setattr(Server, "NOTICE_STATE", home / "ustabasi-notices.json")
    monkeypatch.setattr(agents, "PANEL_AGENTS", panel_agents)
    monkeypatch.setattr(acct, "refresh", lambda a: a)
    monkeypatch.setattr(acct, "invalidate_transfers", lambda *_: None)
    monkeypatch.setattr(acct, "delete_account_dir", lambda *_: None)
    return home


def _make_server(tmp_path: Path, *, demo: bool = False) -> tuple[Server, Path]:
    workspace = tmp_path / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    cfg = Config.load()
    cfg.allowed_roots = [str(workspace)]
    cfg.auto_update = False
    cfg.demo = demo
    cfg.save()
    return Server(Config.load()), workspace


def _write_cfg(**patch) -> None:
    raw = tomllib.loads(config.CONFIG_PATH.read_text()) if config.CONFIG_PATH.exists() else {}
    before = config.CONFIG_PATH.stat().st_mtime_ns if config.CONFIG_PATH.exists() else 0
    config.CONFIG_PATH.write_text(tomli_w.dumps({**raw, **patch}))
    if config.CONFIG_PATH.stat().st_mtime_ns <= before:
        os.utime(config.CONFIG_PATH, ns=(before + 1, before + 1))


def test_transcription_holds_idle_and_drains_before_restart(tmp_path, monkeypatch):
    async def run():
        srv, _ = _make_server(tmp_path)
        srv.DRAIN_POLL_S = 0.01
        monkeypatch.setattr(srv, "_announce_drain", AsyncMock())
        try:
            assert not transcribemod.busy()
            assert srv.updater.is_idle()

            gate = asyncio.Event()
            audio = asyncio.create_task(gate.wait())
            transcribemod._audio_tasks.add(audio)
            audio.add_done_callback(transcribemod._audio_tasks.discard)

            assert transcribemod.busy()
            assert not srv.updater.is_idle()

            started = srv.begin_restart("update", timeout=2.0)
            assert started["draining"] is True
            await asyncio.sleep(0.03)
            assert not srv.restart_requested.is_set()

            gate.set()
            await asyncio.wait_for(srv.restart_requested.wait(), timeout=2.0)

            # Audio reaching the drain deadline with no pending chat turn still restarts.
            srv2, _ = _make_server(tmp_path)
            srv2.DRAIN_POLL_S = 0.01
            monkeypatch.setattr(srv2, "_announce_drain", AsyncMock())
            hold = asyncio.Event()
            audio2 = asyncio.create_task(hold.wait())
            transcribemod._audio_tasks.add(audio2)
            audio2.add_done_callback(transcribemod._audio_tasks.discard)
            try:
                srv2.begin_restart("update", timeout=0.03)
                await asyncio.wait_for(srv2.restart_requested.wait(), timeout=2.0)
            finally:
                hold.set()
                await audio2
                srv2.db._c.close()
        finally:
            srv.db._c.close()

    asyncio.run(run())


def test_ticket_follower_resumes_after_cancelled_drain(tmp_path, monkeypatch):
    async def run():
        srv, workspace = _make_server(tmp_path)
        srv.FOLLOW_EVERY_S = 0.02
        chat = srv.db.create_chat(provider="claude", model="opus", cwd=str(workspace), title="Origin")
        items: list[dict] = []
        sent: list[dict] = []

        monkeypatch.setattr(ustabasimod, "newest_notification", lambda: 10)
        monkeypatch.setattr(ustabasimod, "followed",
                            lambda after: ([x for x in items if x["id"] > after],
                                           max([after, *(x["id"] for x in items)])))
        monkeypatch.setattr(ustabasimod, "asks", lambda: {})

        async def fake_send(dev, data, ws=None):
            sent.append(data)
            return {"accepted": True}

        monkeypatch.setattr(srv, "h_chat_send", fake_send)

        srv.draining = {"reason": "update", "since": time.time(), "deadline": time.time() + 60,
                        "force": False, "pending": [{"chat_id": chat["id"]}]}
        follower = asyncio.create_task(srv.follow_tickets())
        try:
            await asyncio.sleep(0.06)
            assert not follower.done()

            # Drain is cancelled; a later queue notification is still delivered.
            srv.draining = None
            items.append({"id": 11, "ticket": 42, "kind": "done", "title": "Ship it",
                          "project": "Sample", "ask": "",
                          "repo": str(workspace), "chat": chat["id"], "body": "Completed."})
            for _ in range(60):
                if sent and srv._followed_upto == 11:
                    break
                await asyncio.sleep(0.02)
            assert len(sent) == 1
            assert sent[0]["chat_id"] == chat["id"]
            assert json.loads(srv.FOLLOW_STATE.read_text())["after"] == 11
        finally:
            follower.cancel()
            await asyncio.gather(follower, return_exceptions=True)
            srv.db._c.close()

    asyncio.run(run())


def test_abandoned_update_drain_remembers_owed_restart_and_restarts_when_free(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    env = {**os.environ, "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "t@example.com",
           "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "t@example.com"}
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True, env=env)
    (repo / "a.txt").write_text("v1\n")
    subprocess.run(["git", "-C", str(repo), "add", "a.txt"], check=True, env=env)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "initial"], check=True, env=env)
    sha_a = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()

    async def run():
        srv, _ = _make_server(tmp_path)
        srv.DRAIN_POLL_S = 0.01
        srv.updater.root = repo
        srv.updater.state["local"] = {"sha": sha_a, "commit": sha_a[:7]}
        srv._started_repo = None
        assert srv._latch_started_sha() == sha_a
        assert not srv._update_restart_owed()

        # Advance the checkout on disk while a non-surviving turn is busy.
        (repo / "a.txt").write_text("v2\n")
        subprocess.run(["git", "-C", str(repo), "add", "a.txt"], check=True, env=env)
        subprocess.run(["git", "-C", str(repo), "commit", "-qm", "second"], check=True, env=env)
        sha_b = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
        srv.updater.state["local"] = {"sha": sha_b, "commit": sha_b[:7]}

        busy = [{"chat_id": "c-busy", "title": "Working"}]
        monkeypatch.setattr(srv.sessions, "pending", lambda: list(busy))
        monkeypatch.setattr(srv, "_announce_drain", AsyncMock())

        srv.begin_restart("update", timeout=0.03)
        await asyncio.wait_for(srv._drain, timeout=2.0)

        # Drain was given up while busy, but the daemon still knows a restart is owed.
        assert srv.draining is None
        assert not srv.restart_requested.is_set()
        assert srv.host_info()["update"]["restart_owed"] is True
        assert srv.host_info()["update"]["running_commit"] == sha_a[:7]
        up_status = await srv.h_update_status(None, {})
        assert up_status["restart_owed"] is True
        assert up_status["running_commit"] == sha_a[:7]
        assert up_status["local"]["commit"] == sha_b[:7]
        daemon_status = await srv.h_daemon_status(None, {})
        assert daemon_status["restart_owed"] is True
        assert daemon_status["running_commit"] == sha_a[:7]

        # As soon as the running turn finishes, the daemon restarts automatically.
        busy.clear()
        await asyncio.wait_for(srv.restart_requested.wait(), timeout=2.0)
        assert srv._update_restart_owed() is False
        srv.db._c.close()

    asyncio.run(run())


def test_update_apply_and_tool_install_complete_after_caller_cancels(tmp_path, monkeypatch):
    async def run():
        srv, _ = _make_server(tmp_path)
        srv.DRAIN_POLL_S = 0.01
        monkeypatch.setattr(srv, "_announce_drain", AsyncMock())
        dev = SimpleNamespace(id="d1", name="phone")

        apply_entered = asyncio.Event()
        apply_release = asyncio.Event()
        apply_finished = False

        monkeypatch.setattr(srv.updater, "check", AsyncMock())

        async def slow_apply(force: bool = False):
            nonlocal apply_finished
            apply_entered.set()
            await apply_release.wait()
            apply_finished = True
            srv.begin_restart("update")
            return {"updated": True}

        monkeypatch.setattr(srv.updater, "apply", slow_apply)

        caller = asyncio.create_task(srv.h_update_apply(dev, {}))
        await asyncio.wait_for(apply_entered.wait(), timeout=2.0)
        caller.cancel()
        with pytest.raises(asyncio.CancelledError):
            await caller
        assert not apply_finished
        assert srv._owned_tasks

        apply_release.set()
        await asyncio.gather(*list(srv._owned_tasks))
        assert apply_finished is True
        await asyncio.wait_for(srv.restart_requested.wait(), timeout=2.0)

        # Tool install likewise outlives a dropped client request.
        install_entered = asyncio.Event()
        install_release = asyncio.Event()
        install_finished = False

        monkeypatch.setattr(tools, "find_cli_async", AsyncMock(return_value=None))
        monkeypatch.setattr(srv, "host_info_async", AsyncMock(return_value={"name": "mac"}))

        async def slow_install(provider: str, out):
            nonlocal install_finished
            install_entered.set()
            await install_release.wait()
            install_finished = True
            return {"provider": provider, "version": "1.2.3"}

        monkeypatch.setattr(tools, "install", slow_install)

        install_caller = asyncio.create_task(
            srv.h_tool_install(dev, {"provider": "claude", "force": True}, object())
        )
        await asyncio.wait_for(install_entered.wait(), timeout=2.0)
        install_caller.cancel()
        with pytest.raises(asyncio.CancelledError):
            await install_caller
        assert srv._installing == "claude"

        install_release.set()
        await asyncio.gather(*list(srv._owned_tasks))
        assert install_finished is True
        assert srv._installing is None
        srv.db._c.close()

    asyncio.run(run())


def test_tunnel_list_removal_closes_open_sockets_and_streams(tmp_path):
    class FakeWS:
        def __init__(self):
            self.closed: tuple[int | None, str | None] | None = None

        async def close(self, code: int = 1000, reason: str = "") -> None:
            self.closed = (code, reason)

    async def run():
        _write_cfg(
            tunnel_allow_ips=["203.0.113.4"],
            tunnel_access_team="divan-team",
            tunnel_access_aud="aud-main",
            tunnel_access_emails=["alice@example.com"],
        )
        cfg = Config.load()
        tdev, _ = cfg.add_device("alice-web", tunnel=True)
        srv = Server(Config.load())

        ws_main = FakeWS()
        srv.clients[ws_main] = tdev
        srv.conns[ws_main] = Conn("198.51.100.9", "127.0.0.1", email="alice@example.com")
        srv.outbox[ws_main] = Outbox()

        ws_peer = FakeWS()
        srv.peer_socks[ws_peer] = tdev
        srv.peer_conns[ws_peer] = ("198.51.100.9", "alice@example.com")

        talk_ended: list[str] = []

        async def end_call(reason: str) -> None:
            talk_ended.append(reason)
            srv.talk.calls.pop("c1", None)

        srv.talk.calls["c1"] = SimpleNamespace(
            dev=tdev,
            tunnel_door=("198.51.100.9", "alice@example.com"),
            end=end_call,
        )

        assert srv._door_admitted(tdev, "198.51.100.9", "alice@example.com")
        assert srv._preview_door(tdev.id, "198.51.100.9", "alice@example.com") is not None

        # Removing alice@example.com from tunnel_access_emails closes every open tunnel socket.
        _write_cfg(tunnel_access_emails=["bob@example.com"])
        closed = await srv.close_revoked()
        assert closed == 3
        assert ws_main.closed == (1008, "")
        assert ws_peer.closed == (1008, "")
        assert talk_ended == ["revoked"]
        assert ws_main not in srv.clients
        assert ws_peer not in srv.peer_socks
        assert srv._door_admitted(tdev, "198.51.100.9", "alice@example.com") is False
        assert srv._preview_door(tdev.id, "198.51.100.9", "alice@example.com") is None

        # Without Access configured, removing an IP from tunnel_allow_ips closes open sockets.
        _write_cfg(
            tunnel_access_team="",
            tunnel_access_aud="",
            tunnel_access_emails=[],
            tunnel_allow_ips=["203.0.113.4"],
        )
        ws_ip = FakeWS()
        srv.clients[ws_ip] = tdev
        srv.conns[ws_ip] = Conn("203.0.113.4", "127.0.0.1", email=None)
        srv.outbox[ws_ip] = Outbox()
        assert srv._door_admitted(tdev, "203.0.113.4", None) is True

        _write_cfg(tunnel_allow_ips=[])
        assert await srv.close_revoked() == 1
        assert ws_ip.closed == (1008, "")
        srv.db._c.close()

    asyncio.run(run())


def test_demo_mode_refuses_screen_control_terminal_and_signin_export(tmp_path):
    async def run():
        srv, _ = _make_server(tmp_path, demo=True)
        srv.cfg.terminal = True
        srv.cfg.remote_control = True
        srv.accounts["c1"] = acct.Account("c1", "claude", "Primary",
                                          home=str(tmp_path / "c1"), logged_in=True)
        dev, _ = srv.cfg.add_device("borrower", tunnel=False)
        replies: list[dict] = []

        async def capture(ws, payload, **kw):
            replies.append(payload)

        srv.send_to = capture

        info = srv.host_info()
        assert info["screen"]["enabled"] is False
        assert info["terminal"] is False

        denied_calls = [
            ("screen.enable", {"enabled": True}, "forbidden"),
            ("screen.input", {"kind": "click", "x": 0.5, "y": 0.5}, "control_disabled"),
            ("screen.clipboard.get", {}, "control_disabled"),
            ("screen.clipboard.set", {"text": "hello"}, "control_disabled"),
            ("term.open", {}, "terminal_disabled"),
            ("account.export", {"account_id": "c1", "cleanup_protocol": 1}, "forbidden"),
            ("secret.put", {"value": "top-secret"}, "forbidden"),
            ("secret.copy", {"chat_id": "c", "service": "s"}, "forbidden"),
        ]
        for idx, (typ, data, expected_code) in enumerate(denied_calls, start=1):
            replies.clear()
            await srv._dispatch(object(), dev, {"id": idx, "type": typ, "data": data})
            assert replies[0]["type"] == "error", typ
            assert replies[0]["data"]["code"] == expected_code, (typ, replies[0])

        assert srv.terms.terms == {}
        srv.db._c.close()

    asyncio.run(run())


def test_demo_mode_with_board_home_refuses_queue_and_request_relays(tmp_path, monkeypatch):
    async def run():
        srv, workspace = _make_server(tmp_path, demo=True)
        dev, _ = srv.cfg.add_device("borrower", tunnel=False)
        replies: list[dict] = []

        async def capture(ws, payload, **kw):
            replies.append(payload)

        srv.send_to = capture
        forward = AsyncMock(return_value={"items": []})
        monkeypatch.setattr(servermod.boarddoor, "forward", forward)

        _write_cfg(board_home=str(tmp_path / "admin.sock"))
        for idx, (typ, data) in enumerate(
            [
                ("board.answer", {"item_id": "c1", "answer": "ship it"}),
                ("board.request.decide", {"request_id": "r1", "decision": "approve"}),
                ("board.item.move", {"item_id": "c1", "column": "in_progress"}),
            ],
            start=1,
        ):
            replies.clear()
            await srv._dispatch(object(), dev, {"id": idx, "type": typ, "data": data})
            assert replies[0]["type"] == "error", typ
            assert replies[0]["data"]["code"] == "forbidden", (typ, replies[0])
        forward.assert_not_awaited()

        # Read-only board queries still relay while board_home is configured.
        replies.clear()
        await srv._dispatch(object(), dev, {"id": 9, "type": "board.snapshot", "data": {}})
        assert replies[0]["type"] == "ok"
        forward.assert_awaited_once()

        # Without board_home, moving a local demo card succeeds without touching the ticket queue.
        _write_cfg(board_home="")
        queue_add = Mock()
        monkeypatch.setattr(ustabasimod, "add", queue_add)
        project = srv.db.divan.create_project("Demo App", repos=[str(workspace)])
        card = srv.db.divan.create_card(project["id"], "Try local move", assignee="agent")
        replies.clear()
        await srv._dispatch(
            object(),
            dev,
            {"id": 10, "type": "board.item.move", "data": {"item_id": card["id"], "column": "in_progress"}},
        )
        assert replies[0]["type"] == "ok"
        assert replies[0]["data"]["item"]["column"] == "in_progress"
        queue_add.assert_not_called()
        srv.db._c.close()

    asyncio.run(run())


def test_peer_registration_cleans_unpaired_surrogates_and_control_chars(tmp_path, monkeypatch):
    async def run():
        srv, _ = _make_server(tmp_path)
        dev, _ = srv.cfg.add_device("panel")
        raw_name = "Studio\ud83d\x07\nMac"

        async def fake_register(link: str, own_pin: str = "") -> dict:
            return {
                "host": "100.64.0.9",
                "port": 8790,
                "token": "peer-tok",
                "name": "fallback",
                "info": {"name": raw_name, "started_at": 12.0},
            }

        monkeypatch.setattr(fleetmod, "register", fake_register)
        added = await srv.h_fleet_add(dev, {"link": "divan://100.64.0.9:8790/peer-tok"})
        assert added["name"].isprintable()
        assert "\ud83d" not in added["name"]
        assert "\x07" not in added["name"]

        # Reloading from peers.json keeps valid UTF-8 and encodes cleanly on fleet.list.
        srv.peers = fleetmod.Directory(config.CONFIG_DIR / "peers.json")
        listed = await srv.h_fleet_list(dev, {})
        encoded = utf8.dumps(listed, default=str).encode("utf-8")
        assert b"Studio" in encoded and b"Mac" in encoded

        parsed = fleetmod.parse_link("http://100.64.0.9:8790/#t=tok&n=Lab\ud83d\x00Box")
        assert parsed["name"].isprintable()
        parsed["name"].encode("utf-8")

        legacy_peers = tmp_path / "legacy-peers.json"
        legacy_peers.write_text('{"peers":{"a1":{"name":"Old\\ud83d\\u0007Mac","host":"100.64.0.9","port":8790,"token":"t"}}}')
        loaded = fleetmod.Directory(legacy_peers).get("a1")
        assert loaded is not None and loaded.name.isprintable()
        loaded.name.encode("utf-8")
        srv.db._c.close()

    asyncio.run(run())


def test_peer_http_enforces_route_content_types_nosniff_and_csp(tmp_path, monkeypatch):
    async def run():
        srv, _ = _make_server(tmp_path)
        dev, tok = srv.cfg.add_device("browser")
        peer, _ = srv.peers.put(
            {"host": "100.64.0.12", "port": 8790, "token": "p-tok", "name": "Peer"},
            "Peer", None, srv.cfg.port,
        )
        status_to_send = 200

        async def fake_send(self_client, req, stream=False):
            return httpx.Response(
                status_to_send,
                headers={"content-type": "text/html; charset=utf-8",
                         "content-disposition": "inline"},
                stream=httpx.ByteStream(b"<html><script>alert(1)</script></html>"),
            )

        monkeypatch.setattr(httpx.AsyncClient, "send", fake_send)

        def make_req(rest: str) -> Request:
            scope = {
                "type": "http",
                "method": "GET",
                "scheme": "http",
                "path": f"/peer/{peer.id}/{rest}",
                "query_string": f"token={tok}".encode(),
                "headers": [],
                "client": ("100.64.0.2", 52000),
            }
            return Request(scope)

        expected = {
            "screen.jpg": "image/jpeg",
            "agent-art": "image/png",
            "office/status": "application/json",
            "office/stream": "text/event-stream; charset=utf-8",
        }
        for route, want_ct in expected.items():
            resp = await srv.peer_http(make_req(route), peer.id, route)
            chunks = [chunk async for chunk in resp.body_iterator]
            assert b"".join(chunks)
            assert resp.headers["content-type"] == want_ct, route
            assert resp.headers["x-content-type-options"] == "nosniff"
            assert resp.headers["content-security-policy"] == attachments.FILES_CSP
            assert "content-disposition" not in resp.headers

        status_to_send = 500
        err_resp = await srv.peer_http(make_req("screen.jpg"), peer.id, "screen.jpg")
        _ = [chunk async for chunk in err_resp.body_iterator]
        assert err_resp.headers["content-type"] == "text/plain; charset=utf-8"
        assert err_resp.headers["x-content-type-options"] == "nosniff"
        assert err_resp.headers["content-security-policy"] == attachments.FILES_CSP
        srv.db._c.close()

    asyncio.run(run())


def test_peer_http_stream_stops_when_device_is_revoked(tmp_path, monkeypatch):
    async def run():
        srv, _ = _make_server(tmp_path)
        srv.REVOKE_CHECK_S = 0.05
        dev, tok = srv.cfg.add_device("office-viewer")
        peer, _ = srv.peers.put(
            {"host": "100.64.0.15", "port": 8790, "token": "p-tok", "name": "Peer"},
            "Peer", None, srv.cfg.port,
        )
        upstream_closed = False
        allow_more = asyncio.Event()

        class EndlessStream(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b"data: [1, \"first\"]\n\n"
                await allow_more.wait()
                yield b"data: [2, \"after-revoke\"]\n\n"

            async def aclose(self) -> None:
                nonlocal upstream_closed
                upstream_closed = True

        async def fake_send(self_client, req, stream=False):
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                stream=EndlessStream(),
            )

        monkeypatch.setattr(httpx.AsyncClient, "send", fake_send)

        scope = {
            "type": "http",
            "method": "GET",
            "scheme": "http",
            "path": f"/peer/{peer.id}/office/stream",
            "query_string": f"token={tok}".encode(),
            "headers": [],
            "client": ("100.64.0.2", 52001),
        }
        resp = await srv.peer_http(Request(scope), peer.id, "office/stream")
        it = resp.body_iterator.__aiter__()
        first = await asyncio.wait_for(it.__anext__(), timeout=2.0)
        assert b"first" in first

        srv.cfg.revoke(dev.id)
        closed = await srv.close_revoked()
        assert closed == 1
        with pytest.raises(StopAsyncIteration):
            await asyncio.wait_for(it.__anext__(), timeout=2.0)
        assert upstream_closed is True

        # Tunnel streams also close when the caller leaves tunnel_access_emails or tunnel_allow_ips.
        _write_cfg(
            tunnel_allow_ips=[],
            tunnel_access_team="divan-team",
            tunnel_access_aud="aud-main",
            tunnel_access_emails=["alice@example.com"],
        )
        srv.cfg.refresh_tunnel()
        _, ttok = srv.cfg.add_device("tunnel-office", tunnel=True)

        upstream_closed = False
        peer_tok = SOCKET_PEER.set("127.0.0.1")
        email_tok = ACCESS_EMAIL.set("alice@example.com")
        try:
            t_resp = await srv.peer_http(
                Request({
                    "type": "http",
                    "method": "GET",
                    "scheme": "http",
                    "path": f"/peer/{peer.id}/office/stream",
                    "query_string": f"token={ttok}".encode(),
                    "headers": [(b"cf-connecting-ip", b"198.51.100.9")],
                    "client": ("127.0.0.1", 52002),
                }),
                peer.id,
                "office/stream",
            )
        finally:
            ACCESS_EMAIL.reset(email_tok)
            SOCKET_PEER.reset(peer_tok)
        t_it = t_resp.body_iterator.__aiter__()
        assert b"first" in await asyncio.wait_for(t_it.__anext__(), timeout=2.0)

        _write_cfg(tunnel_access_emails=["bob@example.com"])
        assert await srv.close_revoked() == 1
        with pytest.raises(StopAsyncIteration):
            await asyncio.wait_for(t_it.__anext__(), timeout=2.0)
        assert upstream_closed is True

        _write_cfg(
            tunnel_access_team="",
            tunnel_access_aud="",
            tunnel_access_emails=[],
            tunnel_allow_ips=["203.0.113.4"],
        )
        srv.cfg.refresh_tunnel()
        upstream_closed = False
        peer_tok = SOCKET_PEER.set("127.0.0.1")
        email_tok = ACCESS_EMAIL.set(None)
        try:
            ip_resp = await srv.peer_http(
                Request({
                    "type": "http",
                    "method": "GET",
                    "scheme": "http",
                    "path": f"/peer/{peer.id}/office/stream",
                    "query_string": f"token={ttok}".encode(),
                    "headers": [(b"cf-connecting-ip", b"203.0.113.4")],
                    "client": ("127.0.0.1", 52003),
                }),
                peer.id,
                "office/stream",
            )
        finally:
            ACCESS_EMAIL.reset(email_tok)
            SOCKET_PEER.reset(peer_tok)
        ip_it = ip_resp.body_iterator.__aiter__()
        assert b"first" in await asyncio.wait_for(ip_it.__anext__(), timeout=2.0)

        _write_cfg(tunnel_allow_ips=[])
        assert await srv.close_revoked() == 1
        with pytest.raises(StopAsyncIteration):
            await asyncio.wait_for(ip_it.__anext__(), timeout=2.0)
        assert upstream_closed is True
        srv.db._c.close()

    asyncio.run(run())


def test_chat_update_validates_and_maps_permission_modes_and_providers_fail_closed(tmp_path, monkeypatch):
    async def run():
        srv, workspace = _make_server(tmp_path)
        srv.warm_models = AsyncMock()
        chat = await srv.h_chat_create(None, {"provider": "claude", "perm_mode": "ask", "cwd": str(workspace)})
        assert chat["perm_mode"] == "ask"

        with pytest.raises(Err) as exc:
            await srv.h_chat_update(None, {"chat_id": chat["id"], "perm_mode": "suggest"})
        assert exc.value.code == "unknown_perm_mode"

        with pytest.raises(Err) as exc2:
            await srv.h_chat_update(None, {"chat_id": chat["id"], "provider": "codex", "perm_mode": "ask"})
        assert exc2.value.code == "unknown_perm_mode"

        to_codex = await srv.h_chat_update(None, {"chat_id": chat["id"], "provider": "codex"})
        assert to_codex["perm_mode"] == "suggest"

        await srv.h_chat_update(None, {"chat_id": chat["id"], "perm_mode": "full-auto"})
        back_to_claude = await srv.h_chat_update(None, {"chat_id": chat["id"], "provider": "claude"})
        assert back_to_claude["perm_mode"] == "accept-edits"

        # ClaudeProvider fails closed to `ask` when an unknown mode is present.
        asked: list[tuple[str, dict]] = []

        async def approve(tool_name, tool_input, reason):
            asked.append((tool_name, tool_input))
            return "deny"

        claude = ClaudeProvider(
            ProviderConfig(model="sonnet", effort=None, perm_mode="suggest",
                           cwd=str(workspace), session_id=None),
            AsyncMock(), approve,
        )
        hook_out = await claude._pre_tool_hook(
            {"tool_name": "Bash", "tool_input": {"command": "echo hello"}}, None, None
        )
        assert asked == [("Bash", {"command": "echo hello"})]
        assert hook_out["hookSpecificOutput"]["permissionDecision"] == "deny"

        # CodexProvider fails closed to `suggest` (untrusted + read-only) on an unknown mode.
        codex = CodexProvider(
            ProviderConfig(model="gpt-5.2-codex", effort=None, perm_mode="ask",
                           cwd=str(workspace), session_id=None),
            AsyncMock(), AsyncMock(),
        )
        codex.attach_agent = AsyncMock()
        codex._read_loop = AsyncMock()
        codex._read_stderr = AsyncMock()
        calls: list[tuple[str, dict]] = []

        async def fake_call(method: str, params: dict):
            calls.append((method, params))
            return {"thread": {"id": "t-1"}} if method == "thread/start" else {}

        codex._call = fake_call
        codex._send = AsyncMock()
        monkeypatch.setattr("divan.providers.codex.asyncio.create_subprocess_exec",
                            AsyncMock(return_value=SimpleNamespace()))
        monkeypatch.setattr("divan.providers.codex.tools.find_cli", lambda _: "/usr/bin/codex")
        await codex._ensure()
        await asyncio.gather(codex._reader, codex._stderr_reader)
        thread_params = dict(calls)["thread/start"]
        assert thread_params["approvalPolicy"] == "untrusted"
        assert thread_params["sandbox"] == "read-only"
        srv.db._c.close()

    asyncio.run(run())


def test_account_delete_rebinds_residents_and_keeps_sheet_accessible(tmp_path, monkeypatch):
    async def run():
        srv, workspace = _make_server(tmp_path)
        srv.warm_models = AsyncMock()
        srv.accounts = {
            "default-claude": acct.Account("default-claude", "claude", "Computer",
                                           home=None, logged_in=False),
            "acct-a": acct.Account("acct-a", "claude", "First",
                                   home=str(tmp_path / "acct-a"), logged_in=True),
            "acct-b": acct.Account("acct-b", "claude", "Second",
                                   home=str(tmp_path / "acct-b"), logged_in=True),
        }
        dev, _ = srv.cfg.add_device("panel")
        created = await srv.h_agent_create(dev, {
            "name": "Morning Helper",
            "prompt": "Check today's notes.",
            "provider": "claude",
            "account_id": "acct-a",
            "cwd": str(workspace),
        })
        agent_id = created["resident"]["agent_id"]
        routine = await srv.h_routine_add(dev, {
            "agent_id": agent_id,
            "title": "Daily summary",
            "prompt": "Summarize updates.",
            "schedule": "daily 09:00",
        })
        assert srv.db.residents.resident(agent_id)["account_id"] == "acct-a"

        await srv.h_account_delete(dev, {"account_id": "acct-a"})
        rebound = srv.db.residents.resident(agent_id)
        assert rebound["account_id"] == "acct-b"
        sheet = await srv.h_agent_get(dev, {"agent_id": agent_id})
        assert sheet["agent_id"] == agent_id and sheet["editable"] is True

        monkeypatch.setattr(srv.sessions, "get", lambda cid: SimpleNamespace(send=AsyncMock()))
        host = ResidentHost(srv)
        run_cid = await host.start(rebound, srv.db.residents.routine(routine["id"]), "Run now", lambda _: None)
        assert srv.db.get_chat(run_cid)["account_id"] == "acct-b"

        # If only a metered default key remains, deleting the last subscription does not bill it.
        srv.accounts["default-claude"] = acct.Account(
            "default-claude", "claude", "Computer", home=None, logged_in=True, api_key="sk-ant-metered"
        )
        await srv.h_account_delete(dev, {"account_id": "acct-b"})
        held_res = srv.db.residents.resident(agent_id)
        assert host.can_run(held_res) is False
        assert (await srv.h_agent_get(dev, {"agent_id": agent_id}))["agent_id"] == agent_id
        removed = await srv.h_agent_remove_resident(dev, {"agent_id": agent_id})
        assert removed == {"removed": True}
        srv.db._c.close()

    asyncio.run(run())


def test_ustabasi_add_and_card_moves_enforce_demo_and_repo_policy(tmp_path, monkeypatch):
    async def run():
        added_specs: list[dict] = []

        async def fake_add(spec: dict) -> int:
            added_specs.append(spec)
            return 77

        monkeypatch.setattr(ustabasimod, "add", fake_add)

        # Demo mode refuses ustabasi.add and refuses filing on card move.
        demo_srv, demo_ws = _make_server(tmp_path, demo=True)
        dev, _ = demo_srv.cfg.add_device("borrower")
        with pytest.raises(Err) as exc:
            await demo_srv.h_ustabasi_add(dev, {
                "title": "Task",
                "repo": str(demo_ws),
                "card": {"done_criteria": ["passes"]},
            })
        assert exc.value.code == "forbidden"

        proj = await demo_srv.h_divan_project_create(dev, {"name": "Sample", "repos": [str(demo_ws)]})
        card = await demo_srv.h_divan_card_create(dev, {
            "project_id": proj["id"],
            "title": "Build widget",
            "executor": "coding_agent",
            "repo": str(demo_ws),
            "agent": {"goal": "Build it", "done_criteria": ["tested"]},
        })
        moved = await demo_srv.h_divan_card_move(dev, {"card_id": card["id"], "column": "in_progress"})
        assert moved["card"]["ustabasi_id"] is None
        assert moved["code"] == "forbidden"
        assert added_specs == []
        demo_srv.db._c.close()

        # Non-demo mode checks repo against PathPolicy before calling ustabasi.add.
        srv, workspace = _make_server(tmp_path / "real", demo=False)
        outside = tmp_path / "outside-repo"
        outside.mkdir()
        with pytest.raises(Err):
            await srv.h_ustabasi_add(dev, {
                "title": "Out of bounds",
                "repo": str(outside),
                "card": {"done_criteria": ["passes"]},
            })
        assert added_specs == []

        ok = await srv.h_ustabasi_add(dev, {
            "title": "Allowed repo",
            "repo": str(workspace),
            "card": {"done_criteria": ["passes"]},
        })
        assert ok == {"id": 77}
        assert len(added_specs) == 1
        srv.db._c.close()

    asyncio.run(run())


def test_release_chats_preserves_order_skips_archived_events_and_paces_outbox(tmp_path):
    async def run():
        srv, workspace = _make_server(tmp_path)
        srv.accounts = {
            "default-claude": acct.Account("default-claude", "claude", "Computer",
                                           home=None, logged_in=False),
            "acct-a": acct.Account("acct-a", "claude", "Old",
                                   home=str(tmp_path / "a"), logged_in=True),
            "acct-b": acct.Account("acct-b", "claude", "New",
                                   home=str(tmp_path / "b"), logged_in=True),
        }
        active_ids: list[str] = []
        archived_ids: list[str] = []
        with srv.db._lock, srv.db._c:
            for i in range(1100):
                ts = 10_000.0 + i
                cid = f"act{i:04d}"
                active_ids.append(cid)
                srv.db._c.execute(
                    "INSERT INTO chats (id, title, provider, model, perm_mode, cwd, account_id, "
                    "provider_session_id, created_at, updated_at, archived) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,0)",
                    (cid, f"Active {i}", "claude", "opus", "ask", str(workspace), "acct-a", f"s-{i}", ts, ts),
                )
            for j in range(25):
                ts = 5_000.0 + j
                cid = f"arc{j:04d}"
                archived_ids.append(cid)
                srv.db._c.execute(
                    "INSERT INTO chats (id, title, provider, model, perm_mode, cwd, account_id, "
                    "provider_session_id, created_at, updated_at, archived) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,1)",
                    (cid, f"Archived {j}", "claude", "opus", "ask", str(workspace), "acct-a", f"sa-{j}", ts, ts),
                )

        ws = object()
        dev, _ = srv.cfg.add_device("phone")
        q = Outbox()
        srv.clients[ws] = dev
        srv.outbox[ws] = q
        received: list[str] = []

        async def drain():
            while True:
                msg, _ = await q.get()
                payload = json.loads(msg)
                if payload.get("event") == "chat.updated":
                    received.append(payload["chat_id"])

        consumer = asyncio.create_task(drain())
        try:
            await srv._release_chats("acct-a")
            for _ in range(20):
                if q.qsize() == 0:
                    break
                await asyncio.sleep(0.01)
            assert ws in srv.clients
            assert len(received) == 1100
            assert set(received).isdisjoint(archived_ids)

            listed = srv.db.list_chats(include_archived=False)
            assert [c["id"] for c in listed] == list(reversed(active_ids))
            assert [c["updated_at"] for c in listed] == [10_000.0 + i for i in reversed(range(1100))]
            assert all(c["account_id"] == "acct-b" and c["provider_session_id"] is None for c in listed)

            for idx, cid in enumerate(archived_ids):
                row = srv.db.get_chat(cid)
                assert row["account_id"] == "acct-b"
                assert row["provider_session_id"] is None
                assert row["updated_at"] == 5_000.0 + idx
        finally:
            consumer.cancel()
            await asyncio.gather(consumer, return_exceptions=True)
            srv.db._c.close()

    asyncio.run(run())


def test_demo_mode_refuses_and_skips_routine_gate_commands(tmp_path):
    async def run():
        srv, workspace = _make_server(tmp_path, demo=True)
        dev, _ = srv.cfg.add_device("borrower")
        chat = await srv.h_chat_create(dev, {"cwd": str(workspace), "title": "Demo"})
        marker = tmp_path / "gate-ran.txt"

        with pytest.raises(Err) as exc:
            await srv.h_routine_add(dev, {
                "chat_id": chat["id"],
                "title": "Check",
                "prompt": "Look around.",
                "schedule": "every 1h",
                "gate": f"touch {marker}",
            })
        assert exc.value.code == "forbidden"

        routine = await srv.h_routine_add(dev, {
            "chat_id": chat["id"],
            "title": "Check",
            "prompt": "Look around.",
            "schedule": "every 1h",
        })
        with pytest.raises(Err) as exc2:
            await srv.h_routine_update(dev, {"id": routine["id"], "gate": f"touch {marker}"})
        assert exc2.value.code == "forbidden"

        # Even if a stored row carries a gate command, demo mode skips running it.
        srv.db.residents.set_routine(routine["id"], gate=f"touch {marker}")
        stored = srv.db.residents.routine(routine["id"])
        run_id = srv.db.residents.claim(stored, time.time())
        outcome, extra, seen = await srv.residents._gate(
            run_id, stored, srv.db.residents.resident(stored["agent_id"]) or {}
        )
        assert (outcome, extra, seen) == (None, None, None)
        assert not marker.exists()
        srv.db._c.close()

    asyncio.run(run())


def test_routine_and_settling_runs_inherit_stricter_permission_mode(tmp_path, monkeypatch):
    async def run():
        srv, workspace = _make_server(tmp_path)
        srv.warm_models = AsyncMock()
        srv.accounts["default-claude"] = acct.Account(
            "default-claude", "claude", "Computer", home=None, logged_in=True
        )
        monkeypatch.setattr(srv.sessions, "get", lambda cid: SimpleNamespace(send=AsyncMock()))
        dev, _ = srv.cfg.add_device("phone")

        ask_chat = await srv.h_chat_create(dev, {
            "provider": "claude",
            "perm_mode": "ask",
            "cwd": str(workspace),
            "title": "Careful chat",
        })
        routine = await srv.h_routine_add(dev, {
            "chat_id": ask_chat["id"],
            "title": "Morning check",
            "prompt": "Check status.",
            "schedule": "daily 08:00",
        })
        stored_routine = srv.db.residents.routine(routine["id"])
        res = srv.db.residents.resident(stored_routine["agent_id"])
        assert stored_routine["perm_mode"] == "ask"
        assert res["perm_mode"] == "ask"

        host = ResidentHost(srv)
        run_cid = await host.start(res, stored_routine, "Check status.", lambda _: None)
        assert srv.db.get_chat(run_cid)["perm_mode"] == "ask"

        # A settling-in routine (which has no stored perm_mode of its own) inherits the home chat's mode.
        settle_routine = srv.db.residents.add_routine(
            agent_id=res["agent_id"],
            title="Settling in",
            prompt="Decide what to watch.",
            schedule="daily 08:30",
            kind="task",
            cwd=str(workspace),
            next_run_at=time.time(),
            created_by="settle",
        )
        settle_cid = await host.start(res, settle_routine, "Settle in.", lambda _: None)
        assert srv.db.get_chat(settle_cid)["perm_mode"] == "ask"

        # Tightening the home chat later tightens subsequent routine runs as well.
        await srv.h_chat_update(dev, {"chat_id": ask_chat["id"], "perm_mode": "plan"})
        tighter_cid = await host.start(res, stored_routine, "Check status.", lambda _: None)
        assert srv.db.get_chat(tighter_cid)["perm_mode"] == "plan"
        srv.db._c.close()

    asyncio.run(run())


def test_memory_digest_runs_allow_only_memory_tool_across_providers(tmp_path, monkeypatch):
    attachment = hermes.Brain(
        prompt="Consolidate agent memories.",
        server={"command": "python3", "args": ["-c", "pass"], "env": {}},
        review=None,
        memory=True,
        agent="digest",
    )
    monkeypatch.setattr(agent_memory, "attach_digest", lambda session_id, cwd: attachment)

    async def run():
        srv, workspace = _make_server(tmp_path)
        srv.warm_models = AsyncMock()
        srv.accounts["default-claude"] = acct.Account(
            "default-claude", "claude", "Computer", home=None, logged_in=True
        )
        srv.accounts["default-codex"] = acct.Account(
            "default-codex", "codex", "Computer", home=None, logged_in=True
        )
        monkeypatch.setattr(srv.sessions, "get", lambda cid: SimpleNamespace(send=AsyncMock()))

        res = srv.db.residents.put_resident(
            agent_memory.DIGEST_ID, provider="claude", cwd=str(workspace)
        )
        digest_routine = srv.db.residents.add_routine(
            agent_id=agent_memory.DIGEST_ID,
            title=agent_memory.DIGEST_TITLE,
            prompt="-",
            schedule="daily 23:00",
            kind="task",
            cwd=str(workspace),
            next_run_at=time.time(),
            created_by="digest",
        )
        host = ResidentHost(srv)
        claude_cid = await host.start(res, digest_routine, "Digest now.", lambda _: None)
        assert srv.db.get_chat(claude_cid)["perm_mode"] == "ask"

        codex_res = srv.db.residents.put_resident(agent_memory.DIGEST_ID, provider="codex")
        codex_cid = await host.start(codex_res, digest_routine, "Digest now.", lambda _: None)
        assert srv.db.get_chat(codex_cid)["perm_mode"] == "suggest"

        # Claude digest configuration restricts MCP servers and blocks shell/file/web tools.
        (workspace / ".mcp.json").write_text(json.dumps({
            "mcpServers": {"project_srv": {"command": "echo", "args": ["nope"]}}
        }))
        claude = ClaudeProvider(
            ProviderConfig(
                model="sonnet",
                effort=None,
                perm_mode="bypass",
                cwd=str(workspace),
                session_id=None,
                agent_name=agent_memory.DIGEST_ID,
                mcp_servers={"extra": {"command": "echo"}},
            ),
            AsyncMock(),
            AsyncMock(return_value="allow"),
        )
        await claude._prepare()
        opts = claude._options()
        assert opts.strict_mcp_config is True
        assert opts.permission_mode == "default"
        assert "dangerously-skip-permissions" not in opts.extra_args
        assert list(opts.mcp_servers) == [hermes.SERVER]
        for tool_name in ("Bash", "Edit", "Write", "WebFetch", "WebSearch"):
            assert tool_name in opts.disallowed_tools

        mem_tool = f"mcp__{hermes.SERVER}__memory"
        pre_hook = opts.hooks["PreToolUse"][0].hooks[0]
        allow_hook = await pre_hook(
            {"tool_name": mem_tool, "tool_input": {"target": "memory"}}, None, None
        )
        assert allow_hook == {}
        deny_hook = await pre_hook(
            {"tool_name": "Bash", "tool_input": {"command": "ls"}}, None, None
        )
        assert deny_hook["hookSpecificOutput"]["permissionDecision"] == "deny"
        from claude_agent_sdk.types import PermissionResultAllow, PermissionResultDeny
        assert isinstance(await opts.can_use_tool(mem_tool, {}, None), PermissionResultAllow)
        assert isinstance(await opts.can_use_tool("Read", {"file_path": "a.txt"}, None), PermissionResultDeny)
        assert isinstance(await opts.can_use_tool("mcp__extra__ping", {}, None), PermissionResultDeny)

        # Codex digest configuration disables user/project MCP servers, uses read-only suggest, and declines commands.
        codex_home = tmp_path / "codex-home"
        codex_home.mkdir()
        (codex_home / "config.toml").write_text('[mcp_servers.user_srv]\ncommand = "echo"\n')
        approval_cb = AsyncMock(return_value="allow")
        codex = CodexProvider(
            ProviderConfig(
                model="gpt-5.2-codex",
                effort=None,
                perm_mode="bypass",
                cwd=str(workspace),
                session_id=None,
                account_home=str(codex_home),
                agent_name=agent_memory.DIGEST_ID,
                mcp_servers={"extra": {"command": "echo"}},
            ),
            AsyncMock(),
            approval_cb,
        )
        codex._read_loop = AsyncMock()
        codex._read_stderr = AsyncMock()
        codex_calls: list[tuple[str, dict]] = []

        async def record_codex_call(method: str, params: dict):
            codex_calls.append((method, params))
            return {"thread": {"id": "t-digest"}} if method == "thread/start" else {}

        codex._call = record_codex_call
        sent_frames: list[dict] = []

        async def record_send(obj: dict):
            sent_frames.append(obj)

        codex._send = record_send
        spawn = AsyncMock(return_value=SimpleNamespace())
        monkeypatch.setattr("divan.providers.codex.asyncio.create_subprocess_exec", spawn)
        monkeypatch.setattr("divan.providers.codex.tools.find_cli", lambda _: "/usr/bin/codex")
        await codex._ensure()
        await asyncio.gather(codex._reader, codex._stderr_reader)
        spawn_args = spawn.call_args.args
        assert f"mcp_servers.{hermes.SERVER}.command=" in " ".join(str(a) for a in spawn_args)
        assert "mcp_servers.user_srv.enabled=false" in spawn_args
        assert all("mcp_servers.extra." not in str(a) for a in spawn_args)
        start_params = dict(codex_calls)["thread/start"]
        assert start_params["approvalPolicy"] == "untrusted"
        assert start_params["sandbox"] == "read-only"

        await codex._server_request(
            9,
            "item/commandExecution/requestApproval",
            {"command": "uname -a"},
        )
        assert sent_frames[-1] == {"id": 9, "result": {"decision": "decline"}}
        approval_cb.assert_not_awaited()

        # Gemini digest configuration allows only Hermes's memory tool.
        gemini = GeminiProvider(
            ProviderConfig(
                model="gemini-2.5-pro",
                effort=None,
                perm_mode="bypass",
                cwd=str(workspace),
                session_id=None,
                agent_name=agent_memory.DIGEST_ID,
                mcp_servers={"extra": {"command": "echo"}},
            ),
            AsyncMock(),
            AsyncMock(return_value="allow"),
        )
        await gemini.attach_agent()
        assert list(gemini.cfg.mcp_servers) == [hermes.SERVER]
        ok_decision, _ = await gemini._decide({
            "name": f"mcp__{hermes.SERVER}__memory",
            "rawInput": {"target": "memory", "operations": []},
        })
        assert ok_decision == "allow"
        for blocked_call in (
            {"kind": "execute", "name": "run_shell_command", "rawInput": {"command": "ls"}},
            {"kind": "read", "name": "read_file", "rawInput": {"file_path": str(workspace / "a.txt")}},
            {"name": "mcp__extra__ping", "rawInput": {}},
        ):
            decision, _ = await gemini._decide(blocked_call)
            assert decision == "deny"
        srv.db._c.close()

    asyncio.run(run())
