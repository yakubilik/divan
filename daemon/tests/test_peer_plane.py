"""Local fixtures for the selected peer's Office and Plane routes."""
import asyncio
import time
import tomllib
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlsplit

import httpx
import tomli_w
from fastapi import FastAPI
from starlette.requests import Request

from divan import config, peer_plane, plane_gateway as gw, server as servermod
from divan.config import Config
from divan.security import ACCESS_EMAIL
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
        server = SimpleNamespace(
            plane_key=b"dummy-gateway-key", cfg=cfg,
            _still_paired=lambda key: paired.get(key, False),
            _peer_for=lambda device, key: {"desk": peer, "second": second}.get(key) if device is dev else None,
        )
        remote_dev = SimpleNamespace(id="remote-device")
        authenticated = []

        def device(auth, cf):
            authenticated.append(auth)
            assert auth in ("Bearer dummy-peer", "Bearer dummy-second") and cf is None
            return remote_dev

        remote = SimpleNamespace(
            plane_key=b"dummy-remote-key", _device=device,
            cfg=SimpleNamespace(plane={"url": "http://plane.invalid"}, person_of=lambda key: "Reader"),
            plane_holder=lambda key: "Reader" if paired.get(key) else None,
        )
        endpoint = peer_plane.Endpoint(remote)
        app = FastAPI()
        app.mount("/plane/forward", endpoint)
        calls = []
        session_reads = []
        original = httpx.AsyncClient

        async def handler(request):
            if request.url.host == "desk.invalid":
                async with original(transport=httpx.ASGITransport(app=app), base_url="http://desk.invalid") as client:
                    response = await client.request(request.method, str(request.url),
                                                    headers=request.headers, content=await request.aread())
                    return httpx.Response(response.status_code, headers=response.headers,
                                          stream=httpx.ByteStream(response.content))
            assert request.url.host == "plane.invalid"
            calls.append((request.method, request.url.path, dict(request.headers), await request.aread()))
            assert "authorization" not in request.headers
            assert "divan_" not in request.headers.get("cookie", "")
            if request.url.path == "/workspace/":
                return httpx.Response(
                    200,
                    headers={"content-type": "text/html", "cache-control": "public, max-age=3600"},
                    stream=httpx.ByteStream(
                        b'<html><head><link rel="stylesheet" href="/assets/app.css">'
                        b'<script type="module" src="/assets/entry.js"></script></head><body>Board</body></html>'
                    ),
                )
            if request.url.path in ("/assets/entry.js", "/assets/chunk-1.js", "/assets/chunk-2.js"):
                return httpx.Response(
                    200,
                    headers={"content-type": "text/javascript"},
                    stream=httpx.ByteStream(f"export default '{request.url.path}';".encode()),
                )
            if request.url.path == "/assets/app.css":
                return httpx.Response(
                    200,
                    headers={"content-type": "text/css"},
                    stream=httpx.ByteStream(b"@font-face { src: url('/fonts/inter.woff2'); }"),
                )
            if request.url.path == "/fonts/inter.woff2":
                return httpx.Response(
                    200,
                    headers={"content-type": "font/woff2"},
                    stream=httpx.ByteStream(b"WOFF2"),
                )
            if request.url.path == "/assets/missing.js":
                return httpx.Response(
                    200,
                    headers={"content-type": "text/html"},
                    stream=httpx.ByteStream(b"<html><head></head><body>Fallback</body></html>"),
                )
            if request.url.path == "/start/":
                return httpx.Response(
                    302,
                    headers={"location": "http://plane.invalid/workspace/?tab=issues#top"},
                    stream=httpx.ByteStream(b""),
                )
            if request.url.path == "/relative-start/":
                return httpx.Response(
                    302,
                    headers={"location": "/workspace/?tab=rel"},
                    stream=httpx.ByteStream(b""),
                )
            if request.url.path == "/external-oauth/":
                return httpx.Response(
                    302,
                    headers={"location": "https://idp.example.org/oauth/authorize?client_id=1"},
                    stream=httpx.ByteStream(b""),
                )
            if request.url.path == "/assets/root-abc.js":
                return httpx.Response(200, headers={"content-type": "text/javascript",
                                                    "cache-control": "public, max-age=31536000, immutable",
                                                    "expires": "Wed, 21 Oct 2030 07:28:00 GMT",
                                                    "set-cookie": "divan_plane=spoofed; Path=/"},
                                      stream=httpx.ByteStream(b"window.ok=1;"))
            if request.url.path == "/api/users/me/" and "session-id" not in request.headers.get("cookie", ""):
                return httpx.Response(401, stream=httpx.ByteStream(b"sign in"))
            if request.url.path == "/api/private/":
                return httpx.Response(403, stream=httpx.ByteStream(b"access denied"))
            if request.url.path == "/login/":
                return httpx.Response(302, headers={"location": "http://plane.invalid/workspace/",
                                      "set-cookie": "session-id=dummy-session; Path=/; HttpOnly"},
                                      stream=httpx.ByteStream(b""))
            return httpx.Response(200, stream=httpx.ByteStream(b'{"ok":true}'))

        def read_session(person):
            session_reads.append(person)
            return None

        monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(
            **{**kw, "transport": httpx.MockTransport(handler)}))
        monkeypatch.setattr(gw, "stored_session", read_session)
        boards = peer_plane.Boards(server, None, ["http://gateway.invalid:8790"])
        try:
            async with original(transport=httpx.ASGITransport(app=boards),
                                base_url="http://gateway.invalid:8791") as browser:
                pass_value = peer_plane.ticket(server, "desk", "browser", nonce="nonce-1")
                # Without the browser's ticket-nonce cookie, a ticket link is refused.
                unpaired_trade = await browser.get("/workspace/", params={peer_plane.PARAM: pass_value, "view": "all"})
                assert unpaired_trade.status_code == 401
                browser.cookies.set(peer_plane.ticket_cookie("desk"), "nonce-1")
                result = await browser.get("/workspace/", params={peer_plane.PARAM: pass_value, "view": "all"})
                assert result.status_code == 303
                loc = result.headers["location"]
                assert loc.startswith("/workspace/?view=all&divan_peer_context=desk.")
                # Replaying the same ticket is refused even if the cookie were restored.
                browser.cookies.set(peer_plane.ticket_cookie("desk"), "nonce-1")
                assert (await browser.get("/workspace/", params={peer_plane.PARAM: pass_value})).status_code == 401

                first_context = dict(parse_qsl(urlsplit(loc).query))[peer_plane.CONTEXT]
                held_pass = browser.cookies.get(peer_plane.pass_cookie("desk"))
                assert held_pass and held_pass not in loc
                result = await browser.get(loc)
                assert result.status_code == 200 and "Board" in result.text
                assert "data-divan-peer" in result.text
                assert first_context in result.text and held_pass not in result.text
                assert peer_plane.CONTEXT not in calls[-1][1]
                assert "gateway.invalid:8790" in result.headers["content-security-policy"]
                assert calls[-1][1] == "/workspace/"

                # Static assets from peers never carry public cache headers or divan_* cookies.
                asset = await browser.get("/assets/root-abc.js", headers={"x-divan-board-pass": first_context})
                assert asset.status_code == 200
                assert asset.headers["cache-control"] == "no-store"
                assert "expires" not in asset.headers
                assert "divan_plane=" not in asset.headers.get("set-cookie", "")
                # ServiceWorker script registration is refused on peer boards.
                sw = await browser.get("/assets/root-abc.js",
                                       headers={"x-divan-board-pass": first_context, "service-worker": "script"})
                assert sw.status_code == 403

                # Browser ES module sub-imports and CSS font subresources carry the asset's own URL in Referer.
                chunk1 = await browser.get(
                    "/assets/chunk-1.js",
                    headers={"referer": "http://gateway.invalid:8791/assets/entry.js", "sec-fetch-dest": "script"},
                )
                assert chunk1.status_code == 200 and "/assets/chunk-1.js" in chunk1.text
                chunk2 = await browser.get(
                    "/assets/chunk-2.js",
                    headers={"referer": "http://gateway.invalid:8791/assets/chunk-1.js", "sec-fetch-dest": "script"},
                )
                assert chunk2.status_code == 200 and "/assets/chunk-2.js" in chunk2.text
                font = await browser.get(
                    "/fonts/inter.woff2",
                    headers={"referer": "http://gateway.invalid:8791/assets/app.css", "sec-fetch-dest": "font"},
                )
                assert font.status_code == 200 and font.content == b"WOFF2"
                missing_js = await browser.get(
                    "/assets/missing.js",
                    headers={"referer": "http://gateway.invalid:8791/assets/entry.js", "sec-fetch-dest": "script"},
                )
                assert missing_js.status_code == 404 and "data-divan-peer" not in missing_js.text
                api_from_js_ref = await browser.get(
                    "/api/users/me/",
                    headers={"referer": "http://gateway.invalid:8791/assets/entry.js", "sec-fetch-dest": "empty"},
                )
                assert api_from_js_ref.status_code == 401

                # Same-origin Plane 302 redirects keep the board selector while external OAuth redirects stay untouched.
                panel_referer = {"referer": "http://gateway.invalid:8790/"}
                redir = await browser.get(
                    f"/start/?{peer_plane.CONTEXT}={first_context}",
                    headers=panel_referer,
                )
                assert redir.status_code == 302
                assert redir.headers["location"] == (
                    f"http://gateway.invalid:8791/workspace/?tab=issues&{peer_plane.CONTEXT}={first_context}#top"
                )
                followed = await browser.get(
                    urlsplit(redir.headers["location"]).path + "?" + urlsplit(redir.headers["location"]).query,
                    headers=panel_referer,
                )
                assert followed.status_code == 200 and "Board" in followed.text
                ext_redir = await browser.get(
                    f"/external-oauth/?{peer_plane.CONTEXT}={first_context}",
                    headers=panel_referer,
                )
                assert ext_redir.status_code == 302
                assert ext_redir.headers["location"] == "https://idp.example.org/oauth/authorize?client_id=1"

                h_ctx = {"x-divan-board-pass": first_context}
                result = await browser.get("/api/users/me/", headers=h_ctx)
                assert (result.status_code, result.text) == (401, "sign in")
                result = await browser.get("/api/private/", headers=h_ctx)
                assert (result.status_code, result.text) == (403, "access denied")
                result = await browser.get("/login/", headers={"referer": "http://gateway.invalid:8791" + loc})
                assert result.headers["location"] == (
                    f"http://gateway.invalid:8791/workspace/?{peer_plane.CONTEXT}={first_context}"
                )
                assert "peer_desk_session-id=" in result.headers["set-cookie"]
                browser.cookies.set("session-id", "dummy-local-session")
                result = await browser.post("/api/workspace/settings/", json={"name": "Fixture"},
                                            headers={"origin": "http://gateway.invalid:8791", **h_ctx})
                assert result.status_code == 200
                assert calls[-1][0:2] == ("POST", "/api/workspace/settings/")
                assert calls[-1][2]["cookie"] == "session-id=dummy-session"
                assert calls[-1][2]["origin"] == "http://plane.invalid"
                assert b"Fixture" in calls[-1][3]
                # Session lookup is cached across requests on Endpoint's reused PlaneGateway.
                assert session_reads == ["Reader"]

                # Outside client without the browser's HttpOnly cookie cannot use the context tag or raw pass.
                async with original(transport=httpx.ASGITransport(app=boards),
                                    base_url="http://gateway.invalid:8791") as outsider:
                    for val in (first_context, held_pass):
                        assert (await outsider.get("/workspace/", headers={"x-divan-board-pass": val})).status_code == 401
                        assert (await outsider.get("/workspace/", params={peer_plane.CONTEXT: val})).status_code == 401

                # Opening a second peer in another tab keeps each peer's HttpOnly pass and selector independent.
                second_pass = gw._mint(server.plane_key, "peer-pass", "second", "browser", 100, None)
                second_context = peer_plane.context_for(server.plane_key, "second", second_pass)
                browser.cookies.set(peer_plane.pass_cookie("second"), second_pass)
                await browser.get("/workspace/", headers={"x-divan-board-pass": first_context})
                assert authenticated[-1] == "Bearer dummy-peer", "An existing document keeps its own target"
                await browser.get("/workspace/", headers={"x-divan-board-pass": second_context})
                assert authenticated[-1] == "Bearer dummy-second", "The second tab uses its own target"
                # A contextless fetch from a clean frame does not fall back to another peer's cookie.
                assert (await browser.get("/workspace/")).status_code == 401

                # Local board isolation: unsigned "local" or empty context cannot select LocalBoard.
                local = peer_plane.LocalBoard("http://plane.invalid", server.plane_key, [],
                                              session_for=lambda p: "local-secret-session")
                boards.local = local
                local_ticket = gw.ticket(server.plane_key, "Reader", "browser")
                enter_local = await browser.get("/workspace/", params={gw.TICKET_PARAM: local_ticket})
                assert enter_local.status_code == 303
                local_loc = enter_local.headers["location"]
                local_ctx = dict(parse_qsl(urlsplit(local_loc).query))[peer_plane.CONTEXT]
                assert local_ctx.startswith("local.")
                browser.cookies.set("peer_desk_session-id", "dummy-remote-session")
                try:
                    before = len(authenticated)
                    assert (await browser.get("/workspace/", headers={"x-divan-board-pass": "local"})).status_code == 401
                    assert (await browser.get("/workspace/", params={peer_plane.CONTEXT: "local"})).status_code == 401
                    assert (await browser.get("/workspace/", params={gw.TICKET_PARAM: "invalid"})).status_code == 401
                    assert (await browser.get("/workspace/")).status_code == 401
                    result = await browser.get(local_loc, headers=panel_referer)
                    assert result.status_code == 200 and "data-divan-peer" in result.text
                    assert len(authenticated) == before
                    assert "peer_" not in calls[-1][2].get("cookie", "")

                    # Local board 302 redirects (upstream-absolute and path-relative) and module/CSS subresources work.
                    local_redir = await browser.get(
                        f"/start/?{peer_plane.CONTEXT}={local_ctx}",
                        headers=panel_referer,
                    )
                    assert local_redir.status_code == 302
                    assert local_redir.headers["location"] == (
                        f"http://gateway.invalid:8791/workspace/?tab=issues&{peer_plane.CONTEXT}={local_ctx}#top"
                    )
                    local_rel = await browser.get(
                        f"/relative-start/?{peer_plane.CONTEXT}={local_ctx}",
                        headers=panel_referer,
                    )
                    assert local_rel.status_code == 302
                    assert local_rel.headers["location"] == f"/workspace/?tab=rel&{peer_plane.CONTEXT}={local_ctx}"
                    local_followed = await browser.get(local_rel.headers["location"], headers=panel_referer)
                    assert local_followed.status_code == 200 and "Board" in local_followed.text

                    # Even if another peer tab becomes active afterwards, local module/CSS subresources stay on LocalBoard.
                    await browser.get(loc)
                    assert authenticated[-1] == "Bearer dummy-peer"
                    before_local_sub = len(authenticated)
                    l_chunk1 = await browser.get(
                        "/assets/chunk-1.js",
                        headers={"referer": "http://gateway.invalid:8791/assets/entry.js", "sec-fetch-dest": "script"},
                    )
                    assert l_chunk1.status_code == 200 and "/assets/chunk-1.js" in l_chunk1.text
                    l_chunk2 = await browser.get(
                        "/assets/chunk-2.js",
                        headers={"referer": "http://gateway.invalid:8791/assets/chunk-1.js", "sec-fetch-dest": "script"},
                    )
                    assert l_chunk2.status_code == 200 and "/assets/chunk-2.js" in l_chunk2.text
                    l_font = await browser.get(
                        "/fonts/inter.woff2",
                        headers={"referer": "http://gateway.invalid:8791/assets/app.css", "sec-fetch-dest": "font"},
                    )
                    assert l_font.status_code == 200 and l_font.content == b"WOFF2"
                    assert len(authenticated) == before_local_sub, "Local subresources stay on LocalBoard"
                finally:
                    await local.client.aclose()

                # Dot segments and prefix escapes are rejected before reaching the peer or Plane.
                before_calls = len(calls)
                before_auth = len(authenticated)
                for bad in ("/../../files", "/%2e%2e/%2e%2e/files", "/../forward%2F@other.invalid/x"):
                    r = await browser.get("/workspace/", headers={"x-divan-board-pass": first_context},
                                          extensions={})
                    assert r.status_code == 200
                    sent = []

                    async def recv_empty():
                        return {"type": "http.request", "body": b"", "more_body": False}

                    async def collect(msg):
                        sent.append(msg)

                    await boards({
                        "type": "http", "method": "GET", "path": bad, "raw_path": bad.encode("latin-1"),
                        "query_string": b"", "scheme": "http", "client": ("127.0.0.1", 50000),
                        "headers": [
                            (b"host", b"gateway.invalid:8791"),
                            (b"x-divan-board-pass", first_context.encode("latin-1")),
                            (b"cookie", f"{peer_plane.pass_cookie('desk')}={held_pass}".encode("latin-1")),
                        ],
                    }, recv_empty, collect)
                    assert sent[0]["status"] == 400
                assert len(authenticated) == before_auth + 3  # only the 3 valid /workspace/ checks above

                # Direct Endpoint call with encoded slash after prefix is rejected with 400.
                ep_sent = []

                async def ep_recv():
                    return {"type": "http.request", "body": b"", "more_body": False}

                async def ep_send(msg):
                    ep_sent.append(msg)

                await endpoint({
                    "type": "http", "method": "GET",
                    "path": "/plane/forward/@other.invalid/x",
                    "raw_path": b"/plane/forward%2F@other.invalid/x",
                    "root_path": "/plane/forward", "query_string": b"", "scheme": "http",
                    "client": ("127.0.0.1", 50000),
                    "headers": [
                        (b"authorization", b"Bearer dummy-peer"),
                        (b"x-divan-board-origin", b"http://gateway.invalid:8791"),
                    ],
                }, ep_recv, ep_send)
                assert ep_sent[0]["status"] == 400
                assert len(calls) == before_calls + 3

                # Revocation of the gateway device closes its board without a network call.
                before = len(authenticated)
                paired["browser"] = False
                assert (await browser.get("/workspace/", headers={"x-divan-board-pass": first_context})).status_code == 401
                assert len(authenticated) == before
        finally:
            await boards.aclose()
            await endpoint.aclose()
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
        server.link_peers = SimpleNamespace(listening=lambda *args: True)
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
            resp = await client.get("/peer/desk/plane/pass")
            result = resp.json()
            assert result["base"] == "http://gateway.invalid:8791"
            assert result["upstream"] == "http://private-plane.invalid"
            assert result["ticket_param"] == peer_plane.PARAM
            assert result["forward"] is True
            assert gw.pass_of(server.plane_key, result["ticket"], kind="peer-ticket") == ("desk", "browser")
            assert peer_plane.ticket_cookie("desk") + "=" in resp.headers["set-cookie"]
            assert "HttpOnly" in resp.headers["set-cookie"]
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
                                     person_of=lambda key: "Reader", refresh_tunnel=lambda: False)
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
        ctx = peer_plane.context_for(server.plane_key, "desk", value)
        scope = {"type": "websocket", "path": "/live/", "raw_path": b"/live/", "scheme": "ws",
                 "headers": [(b"host", b"gateway.invalid:8791"),
                             (b"cookie", f"{peer_plane.pass_cookie('desk')}={value}".encode())],
                 "query_string": f"room=fixture&{peer_plane.CONTEXT}={ctx}".encode(),
                 "client": ("127.0.0.1", 1234)}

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

        try:
            await invoke(boards, scope)
            assert calls[-1][0] == "ws://desk.invalid:8790/plane/forward/live/?room=fixture"
            headers = dict(calls[-1][1]["additional_headers"])
            assert headers["Authorization"] == "Bearer dummy-peer"
            remote = SimpleNamespace(
                plane_key=b"dummy-remote-key", _device=lambda *args: dev,
                cfg=SimpleNamespace(plane={"url": "http://plane.invalid"}, person_of=lambda key: "Reader"),
                plane_holder=lambda key: "Reader",
            )
            ep = peer_plane.Endpoint(remote)
            try:
                await invoke(ep, {
                    **scope, "path": "/plane/forward/live/", "raw_path": b"/plane/forward/live/",
                    "query_string": b"room=fixture",
                    "root_path": "/plane/forward",
                    "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
                })
                assert calls[-1][0] == "ws://plane.invalid/live/?room=fixture"
                assert "authorization" not in dict(calls[-1][1]["additional_headers"])
            finally:
                await ep.aclose()
        finally:
            await boards.aclose()
    asyncio.run(run())


def test_peer_board_passes_respect_live_tunnel_lists_lock_and_doors(tmp_path, monkeypatch):
    async def run():
        home = tmp_path / "home"
        home.mkdir()
        for mod in (config, servermod):
            monkeypatch.setattr(mod, "CONFIG_DIR", home, raising=False)
        monkeypatch.setattr(config, "CONFIG_PATH", home / "config.toml")
        monkeypatch.setattr(config, "LOG_DIR", home / "logs")

        cfg = Config.load()
        local_dev, _ = cfg.add_device("local-browser")
        tunnel_dev, _ = cfg.add_device("tunnel-browser", tunnel=True)

        def write_cfg(**patch):
            raw = tomllib.loads(config.CONFIG_PATH.read_text())
            before = config.CONFIG_PATH.stat().st_mtime_ns
            config.CONFIG_PATH.write_text(tomli_w.dumps({**raw, **patch}))
            if config.CONFIG_PATH.stat().st_mtime_ns <= before:
                import os as _os
                _os.utime(config.CONFIG_PATH, ns=(before + 1, before + 1))

        write_cfg(
            plane={"public": "https://plane.example.dev"},
            tunnel_allow_ips=["203.0.113.4"],
            tunnel_access_team="divan-test",
            tunnel_access_aud="aud-1",
            tunnel_access_emails=["alice@example.com"],
        )
        srv = Server(Config.load())
        peer = SimpleNamespace(id="desk", host="desk.invalid", port=8790,
                               token="dummy-peer", link=None, owner=None)
        monkeypatch.setattr(srv.peers, "get", lambda key: peer if key == "desk" else None)

        original = httpx.AsyncClient

        async def handler(request):
            return httpx.Response(200, headers={"content-type": "text/plain"},
                                  stream=httpx.ByteStream(b"ok"))

        monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(
            **{**kw, "transport": httpx.MockTransport(handler)}))
        boards = peer_plane.Boards(srv, None, ["https://*.example.dev"])
        try:
            tok_var = ACCESS_EMAIL.set("alice@example.com")
            try:
                tok = peer_plane.ticket(srv, "desk", tunnel_dev.id,
                                        email=ACCESS_EMAIL.get(), nonce="nonce-t")
            finally:
                ACCESS_EMAIL.reset(tok_var)

            async def ask(headers, query=b""):
                sent = []

                async def recv():
                    return {"type": "http.request", "body": b"", "more_body": False}

                async def send(msg):
                    sent.append(msg)

                await boards({
                    "type": "http", "method": "GET", "path": "/workspace/", "raw_path": b"/workspace/",
                    "query_string": query, "scheme": "https", "client": ("127.0.0.1", 50000),
                    "headers": headers,
                }, recv, send)
                return sent[0]

            host_h = (b"host", b"plane.example.dev")
            via_h = (b"cf-connecting-ip", b"198.51.100.22")
            nonce_cookie = (b"cookie", f"{peer_plane.ticket_cookie('desk')}=nonce-t".encode())

            # Tunnel ticket refused off the tunnel.
            assert (await ask([host_h, nonce_cookie], f"{peer_plane.PARAM}={tok}".encode()))["status"] == 401
            # Traded through the tunnel, it succeeds.
            traded = await ask([host_h, via_h, nonce_cookie], f"{peer_plane.PARAM}={tok}".encode())
            assert traded["status"] == 303
            hdrs = traded["headers"]
            loc = next(v for k, v in hdrs if k == b"location").decode()
            ctx = dict(parse_qsl(urlsplit(loc).query))[peer_plane.CONTEXT]
            set_cookies = [v.decode() for k, v in hdrs if k == b"set-cookie"]
            pass_val = next(c for c in set_cookies if c.startswith(peer_plane.pass_cookie("desk") + "=")).split(";", 1)[0].split("=", 1)[1]
            req_headers = [host_h, via_h,
                           (b"cookie", f"{peer_plane.pass_cookie('desk')}={pass_val}".encode()),
                           (b"x-divan-board-pass", ctx.encode())]

            assert (await ask(req_headers))["status"] == 200
            # Tunnel pass refused off the tunnel.
            assert (await ask([h for h in req_headers if h != via_h]))["status"] == 401
            # Local device pass refused through the tunnel.
            local_pass = gw._mint(srv.plane_key, "peer-pass", "desk", local_dev.id, gw.PASS_TTL_S, None)
            local_ctx = peer_plane.context_for(srv.plane_key, "desk", local_pass)
            assert (await ask([
                host_h, via_h,
                (b"cookie", f"{peer_plane.pass_cookie('desk')}={local_pass}".encode()),
                (b"x-divan-board-pass", local_ctx.encode()),
            ]))["status"] == 401

            # Removing the email from tunnel_access_emails cuts off peer board access immediately.
            write_cfg(tunnel_access_emails=["someone-else@example.com"])
            assert (await ask(req_headers))["status"] == 401
            write_cfg(tunnel_access_emails=["alice@example.com"])
            assert (await ask(req_headers))["status"] == 200

            # Locking the tunnel IP cuts off peer board access immediately.
            lkey = srv.cfg.tunnel_key("198.51.100.22")
            srv.tunnel_lock.until[lkey] = time.time() + 600
            assert (await ask(req_headers))["status"] == 401
            srv.tunnel_lock.unlock(lkey)
            assert (await ask(req_headers))["status"] == 200

            # Without Access configured, removing IP from tunnel_allow_ips cuts off peer board access immediately.
            write_cfg(tunnel_access_team="", tunnel_access_aud="", tunnel_access_emails=[],
                      tunnel_allow_ips=["203.0.113.4"])
            ip_pass = gw._mint(srv.plane_key, "peer-pass", "desk", tunnel_dev.id, gw.PASS_TTL_S, None)
            ip_ctx = peer_plane.context_for(srv.plane_key, "desk", ip_pass)
            ip_headers = [
                host_h, (b"cf-connecting-ip", b"203.0.113.4"),
                (b"cookie", f"{peer_plane.pass_cookie('desk')}={ip_pass}".encode()),
                (b"x-divan-board-pass", ip_ctx.encode()),
            ]
            assert (await ask(ip_headers))["status"] == 200
            write_cfg(tunnel_allow_ips=[])
            assert (await ask(ip_headers))["status"] == 401
        finally:
            await boards.aclose()
    asyncio.run(run())
