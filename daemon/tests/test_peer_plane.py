"""Local fixtures for the selected peer's Office and Plane routes."""
import asyncio
from types import SimpleNamespace

import httpx
from fastapi import FastAPI
from starlette.requests import Request

from divan import peer_plane, plane_gateway as gw
from divan.server import Server


def test_board_listener_skips_an_occupied_port_and_closes_its_own_socket():
    import socket
    from divan.__main__ import _serve_board

    listeners = []

    async def serve(*, sockets):
        listener, = sockets
        assert listener.getsockname()[1] > 0
        listeners.append(listener)

    board = SimpleNamespace(config=SimpleNamespace(host="127.0.0.1", port=0), serve=serve)
    with socket.create_server(("127.0.0.1", 0)) as busy:
        board.config.port = busy.getsockname()[1]
        asyncio.run(_serve_board(board))
        assert not listeners
    asyncio.run(_serve_board(board))
    assert len(listeners) == 1 and listeners[0].fileno() == -1


def test_peer_board_keeps_remote_identity_paths_and_sessions(monkeypatch):
    async def run():
        dev = SimpleNamespace(id="browser")
        peer = SimpleNamespace(id="desk", host="desk.invalid", port=8790,
                               token="dummy-peer", link=None)
        paired = {"browser": True, "remote-device": True}
        second = SimpleNamespace(id="second", host="desk.invalid", port=8790,
                                 token="dummy-second", link=None)
        cfg = SimpleNamespace(devices={"browser": dev})
        server = SimpleNamespace(plane_key=b"dummy-gateway-key", cfg=cfg,
                                 _still_paired=lambda key: paired.get(key, False),
                                 _peer_for=lambda device, key: {"desk": peer, "second": second}.get(key) if device is dev else None)
        remote_dev = SimpleNamespace(id="remote-device")
        authenticated = []
        def device(auth, cf):
            authenticated.append(auth)
            assert auth in ("Bearer dummy-peer", "Bearer dummy-second") and cf is None
            return remote_dev
        remote = SimpleNamespace(
            plane_key=b"dummy-remote-key", _device=device,
            cfg=SimpleNamespace(plane={"url": "http://plane.invalid"}, person_of=lambda key: "Reader"),
            plane_holder=lambda key: "Reader" if paired.get(key) else None)
        app = FastAPI()
        app.mount("/plane/forward", peer_plane.Endpoint(remote))
        calls = []
        original = httpx.AsyncClient
        async def handler(request):
            if request.url.host == "desk.invalid":
                async with original(transport=httpx.ASGITransport(app=app), base_url="http://desk.invalid") as client:
                    response = await client.request(request.method, str(request.url),
                                                    headers=request.headers, content=await request.aread())
                    # MockTransport expects unread streaming content for aiter_raw.
                    return httpx.Response(response.status_code, headers=response.headers,
                                          stream=httpx.ByteStream(response.content))
            assert request.url.host == "plane.invalid"
            calls.append((request.method, request.url.path, dict(request.headers), await request.aread()))
            assert "authorization" not in request.headers
            assert "divan_" not in request.headers.get("cookie", "")
            if request.url.path == "/workspace/":
                return httpx.Response(200, headers={"content-type": "text/html"},
                                      stream=httpx.ByteStream(b"<html><head></head><body>Board</body></html>"))
            if request.url.path == "/api/users/me/" and "session-id" not in request.headers.get("cookie", ""):
                return httpx.Response(401, stream=httpx.ByteStream(b"sign in"))
            if request.url.path == "/api/private/":
                return httpx.Response(403, stream=httpx.ByteStream(b"access denied"))
            if request.url.path == "/login/":
                return httpx.Response(302, headers={"location": "http://plane.invalid/workspace/",
                                      "set-cookie": "session-id=dummy-session; Path=/; HttpOnly"},
                                      stream=httpx.ByteStream(b""))
            return httpx.Response(200, stream=httpx.ByteStream(b'{"ok":true}'))
        monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(
            **{**kw, "transport": httpx.MockTransport(handler)}))
        monkeypatch.setattr(gw, "stored_session", lambda person: None)
        boards = peer_plane.Boards(server, None, ["http://gateway.invalid:8790"])
        async with original(transport=httpx.ASGITransport(app=boards),
                            base_url="http://gateway.invalid:8791") as browser:
            pass_value = peer_plane.ticket(server, "desk", "browser")
            result = await browser.get("/workspace/", params={peer_plane.PARAM: pass_value, "view": "all"})
            assert result.status_code == 303 and result.headers["location"].startswith("/workspace/?view=all&divan_peer_context=")
            result = await browser.get(result.headers["location"])
            assert result.status_code == 200 and "Board" in result.text
            assert 'data-divan-peer' in result.text
            assert peer_plane.CONTEXT not in calls[-1][1]
            assert "gateway.invalid:8790" in result.headers["content-security-policy"]
            assert calls[-1][1] == "/workspace/"
            result = await browser.get("/api/users/me/")
            assert (result.status_code, result.text) == (401, "sign in")
            result = await browser.get("/api/private/")
            assert (result.status_code, result.text) == (403, "access denied")
            result = await browser.get("/login/")
            assert result.headers["location"] == "http://gateway.invalid:8791/workspace/"
            assert "peer_desk_session-id=" in result.headers["set-cookie"]
            browser.cookies.set("session-id", "dummy-local-session")
            result = await browser.post("/api/workspace/settings/", json={"name": "Fixture"},
                                        headers={"origin": "http://gateway.invalid:8791"})
            assert result.status_code == 200
            assert calls[-1][0:2] == ("POST", "/api/workspace/settings/")
            assert calls[-1][2]["cookie"] == "session-id=dummy-session"
            assert calls[-1][2]["origin"] == "http://plane.invalid"
            assert b"Fixture" in calls[-1][3]
            first_context = browser.cookies.get(peer_plane.COOKIE)
            second_context = gw._mint(server.plane_key, "peer-pass", "second", "browser", 100, None)
            browser.cookies.clear()
            browser.cookies.set(peer_plane.COOKIE, second_context)
            await browser.get("/workspace/", headers={"x-divan-board-pass": first_context})
            assert authenticated[-1] == "Bearer dummy-peer", "An existing document keeps its own target"
            await browser.get("/workspace/")
            assert authenticated[-1] == "Bearer dummy-second", "A new document follows the selected board"
            local = peer_plane.LocalBoard("http://plane.invalid", server.plane_key, [], session_for=lambda p: None)
            boards.local = local
            browser.cookies.set(gw.PASS_COOKIE, gw.mint(server.plane_key, "Reader", device="browser"))
            browser.cookies.set("peer_desk_session-id", "dummy-remote-session")
            try:
                before = len(authenticated)
                result = await browser.get("/workspace/", headers={"x-divan-board-pass": "local"})
                assert result.status_code == 200 and 'data-divan-peer' in result.text
                assert len(authenticated) == before
                assert "peer_" not in calls[-1][2].get("cookie", "")
            finally:
                await local.client.aclose()
            # Revocation of the gateway device closes its board without a network call.
            before = len(authenticated)
            paired["browser"] = False
            assert (await browser.get("/workspace/")).status_code == 401
            assert len(authenticated) == before
    asyncio.run(run())


def test_office_peer_dynamic_requests_replace_only_the_browser_credential(monkeypatch):
    async def run():
        peer = SimpleNamespace(id="desk", host="desk.invalid", port=8790, token="dummy-peer", link=None)
        dev = SimpleNamespace(id="browser")
        server = Server.__new__(Server)
        server._device = lambda auth, cf, token: dev if token == "dummy-browser" else None
        server._peer_for = lambda device, key: peer if device is dev and key == "desk" else None
        calls = []
        async def handler(request):
            calls.append(request)
            assert request.headers["authorization"] == "Bearer dummy-peer"
            assert "token" not in request.url.params
            return httpx.Response(200, headers={"content-type": "application/json"},
                                  stream=httpx.ByteStream(b'{"chats":[]}'))
        original = httpx.AsyncClient
        monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(
            **{**kw, "transport": httpx.MockTransport(handler)}))
        app = FastAPI()
        app.api_route("/peer/{peer_id}/{rest:path}", methods=["GET", "POST"])(server.peer_http)
        async with original(transport=httpx.ASGITransport(app=app), base_url="http://gateway.invalid") as client:
            for path in ["office/", "office/office.js", "office/pixtuoid_web.js", "office/pixtuoid_web_bg.wasm"]:
                response = await client.get("/peer/desk/" + path)
                assert response.status_code == 200
            response = await client.get("/peer/desk/office/poll?token=dummy-browser&after=7")
            assert response.json() == {"chats": []}
            assert calls[-1].url.path == "/office/poll" and calls[-1].url.params["after"] == "7"
            response = await client.post("/peer/desk/office/send?token=dummy-browser", json={"chat": "c", "text": "Hello"})
            assert response.status_code == 200 and calls[-1].method == "POST"
            assert (await client.get("/peer/desk/unlisted?token=dummy-browser")).status_code == 404
    asyncio.run(run())


def test_peer_pass_uses_gateway_address_and_gateway_bound_ticket(monkeypatch):
    async def run():
        peer = SimpleNamespace(id="desk", host="desk.invalid", port=8790, token="dummy-peer", link=None)
        dev = SimpleNamespace(id="browser")
        server = Server.__new__(Server)
        server.cfg = SimpleNamespace(port=8790, plane={"public": "https://board.example.test"})
        server.plane_key = b"dummy-key"
        server._device = lambda *args: dev
        server._peer_for = lambda *args: peer
        original = httpx.AsyncClient
        capability = {"forward": True}
        def handler(request):
            assert request.url.path == "/plane/pass"
            assert request.headers["authorization"] == "Bearer dummy-peer"
            return httpx.Response(200, json={"base": "http://desk.invalid:8791",
                                           "upstream": "http://private-plane.invalid", "ticket": "dummy-remote-ticket",
                                           **capability})
        monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(
            **{**kw, "transport": httpx.MockTransport(handler)}))
        app = FastAPI()
        app.get("/peer/{peer_id}/{rest:path}")(server.peer_http)
        async with original(transport=httpx.ASGITransport(app=app), base_url="http://gateway.invalid:8790") as client:
            result = (await client.get("/peer/desk/plane/pass")).json()
            assert result["base"] == "http://gateway.invalid:8791"
            assert result["upstream"] == "http://private-plane.invalid"
            assert result["ticket_param"] == peer_plane.PARAM
            assert result["forward"] is True
            assert gw.pass_of(server.plane_key, result["ticket"], kind="peer-ticket") == ("desk", "browser")
            for advertised in ({}, {"forward": False}):
                capability.clear()
                capability.update(advertised)
                response = await client.get("/peer/desk/plane/pass")
                assert response.status_code == 200
                assert response.headers["cache-control"] == "no-store"
                assert response.json() == {"base": "", "upstream": "http://private-plane.invalid",
                                           "forward": False}
        scope = {"type": "http", "scheme": "https", "server": ("panel.example.test", 443),
                 "path": "/", "headers": [(b"host", b"panel.example.test")]}
        assert server._plane_base(Request(scope), "192.0.2.1") == "https://board.example.test"
    asyncio.run(run())


def test_direct_pass_advertises_forwarding_without_changing_direct_tickets():
    async def run():
        server = Server.__new__(Server)
        server.cfg = SimpleNamespace(port=8790, plane={"url": "http://plane.invalid/"},
                                     person_of=lambda key: "Reader")
        server.plane_key = b"dummy-key"
        server._device = lambda *args: SimpleNamespace(id="browser")
        request = Request({"type": "http", "scheme": "http", "server": ("desk.invalid", 8790),
                           "path": "/plane/pass", "headers": [(b"host", b"desk.invalid:8790")]})
        result = await server.plane_pass(request, "Bearer dummy-browser", None)
        assert result["forward"] is True
        assert result["base"] == "http://desk.invalid:8791"
        assert result["upstream"] == "http://plane.invalid"
        assert gw.pass_of(server.plane_key, result["ticket"], kind="ticket") == ("Reader", "browser")
        server.cfg.plane = {}
        assert await server.plane_pass(request, "Bearer dummy-browser", None) == {
            "base": "", "upstream": "", "forward": False}
    asyncio.run(run())


def test_peer_board_websockets_keep_the_selected_path_and_close(monkeypatch):
    async def run():
        calls, sockets = [], []
        class Socket:
            subprotocol = None
            def __init__(self):
                self.sent, self.closed = [], False
            async def close(self):
                self.closed = True
            async def send(self, value):
                self.sent.append(value)
            async def __aiter__(self):
                yield "dummy-update"
                await asyncio.Event().wait()
        async def connect(url, **options):
            calls.append((url, options))
            socket = Socket()
            sockets.append(socket)
            return socket
        monkeypatch.setattr(gw.websockets, "connect", connect)
        monkeypatch.setattr(gw, "stored_session", lambda person: None)
        dev = SimpleNamespace(id="browser")
        peer = SimpleNamespace(id="desk", host="desk.invalid", port=8790, token="dummy-peer", link=None)
        server = SimpleNamespace(plane_key=b"dummy-key", cfg=SimpleNamespace(devices={"browser": dev}),
                                 _still_paired=lambda key: True, _peer_for=lambda *args: peer)
        boards = peer_plane.Boards(server, None, [])
        value = gw._mint(server.plane_key, "peer-pass", "desk", "browser", 100, None)
        scope = {"type": "websocket", "path": "/live/", "raw_path": b"/live/", "scheme": "ws",
                 "headers": [(b"host", b"gateway.invalid:8791"),
                             (b"cookie", f"{peer_plane.COOKIE}={value}".encode())],
                 "query_string": b"room=fixture", "client": ("127.0.0.1", 1234)}
        async def invoke(app, scope):
            messages = iter([{"type": "websocket.connect"},
                             {"type": "websocket.receive", "text": "dummy-message"},
                             {"type": "websocket.disconnect"}])
            async def receive():
                await asyncio.sleep(0)
                return next(messages)
            sent = []
            async def send(message):
                sent.append(message)
            await app(scope, receive, send)
            assert sent[0]["type"] == "websocket.accept"
            assert sockets[-1].sent == ["dummy-message"] and sockets[-1].closed
        await invoke(boards, scope)
        assert calls[-1][0] == "ws://desk.invalid:8790/plane/forward/live/?room=fixture"
        headers = dict(calls[-1][1]["additional_headers"])
        assert headers["Authorization"] == "Bearer dummy-peer"
        remote = SimpleNamespace(plane_key=b"dummy-remote-key", _device=lambda *args: dev,
                                 cfg=SimpleNamespace(plane={"url": "http://plane.invalid"}, person_of=lambda key: "Reader"),
                                 plane_holder=lambda key: "Reader")
        await invoke(peer_plane.Endpoint(remote), {
            **scope, "path": "/plane/forward/live/", "raw_path": b"/plane/forward/live/",
            "root_path": "/plane/forward",
            "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
        })
        assert calls[-1][0] == "ws://plane.invalid/live/?room=fixture"
        assert "authorization" not in dict(calls[-1][1]["additional_headers"])
    asyncio.run(run())
