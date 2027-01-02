"""A dev server on loopback, through the daemon's own door (preview.py, docs/PREVIEW.md).

    python -m pytest -q tests/test_preview.py

A throwaway upstream (Starlette under uvicorn, on a port of its own) stands in
for `vite`, and the daemon runs under uvicorn too, so a streamed answer is
seen arriving piece by piece rather than after the whole body was read. The
tunnel's requests come from loopback with `CF-Connecting-IP`, as cloudflared's
do; the forged one comes from a test client with a tailnet address.
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import io
import json
import os
import shutil
import socket
import tempfile
import threading
import time
import tomllib
from pathlib import Path

import httpx
import jwt
import pytest
import tomli_w
import uvicorn
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route, WebSocketRoute
from websockets.sync.client import connect as ws_connect

import divan.__main__ as cli
from divan import config, preview
from divan import server as servermod
from divan.config import Config
from divan.server import Server

TUNNEL_IP = "203.0.113.4"
TEAM, AUD, ME = "divan-test", "0123abcd", "me@example.com"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


# ── the throwaway dev server ──────────────────────────────────────────────
release = threading.Event()


async def echo(request: Request) -> Response:
    body = await request.body()
    return JSONResponse({"method": request.method, "path": request.scope["raw_path"].decode(),
                         "query": request.url.query, "body": body.decode(),
                         "headers": [[k, v] for k, v in request.headers.items()]},
                        headers={"X-Upstream": "yes"})


async def stream(request: Request) -> Response:
    async def chunks():
        yield b"first\n"
        # The second piece waits until the browser has seen the first: a proxy
        # that read the whole body before answering would never let it.
        await asyncio.to_thread(release.wait, 10)
        yield b"second\n"
    return StreamingResponse(chunks(), media_type="text/plain")


async def redirect(request: Request) -> Response:
    r = Response(status_code=302, headers={"Location": request.query_params["to"]})
    r.raw_headers.append((b"set-cookie", b"sid=1; Path=/; HttpOnly"))
    r.raw_headers.append((b"set-cookie", b"divan_preview=evil; Path=/"))
    r.raw_headers.append((b"set-cookie", b"CF_Authorization=evil; Path=/"))
    return r


async def ws_echo(ws) -> None:
    await ws.accept(subprotocol=(ws.scope.get("subprotocols") or [None])[0])
    try:
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                return
            if msg.get("text") is not None:
                await ws.send_text("echo:" + msg["text"])
            else:
                await ws.send_bytes(b"echo:" + msg["bytes"])
    except Exception:
        return


async def ws_origin(ws) -> None:
    """Says which `Origin` reached it, as a dev server that checks it would see."""
    await ws.accept()
    await ws.send_text(ws.headers.get("origin") or "")
    await ws.close()


UPSTREAM = Starlette(routes=[
    Route("/echo", echo, methods=["GET", "POST", "PUT"]),
    Route("/base/preview/{port}/echo", echo),
    Route("/preview/{port}/echo", echo),
    Route("/stream", stream),
    Route("/redirect", redirect),
    WebSocketRoute("/ws", ws_echo),
    WebSocketRoute("/ws-origin", ws_origin),
    WebSocketRoute("/preview/{port}/ws", ws_echo),
])


class Running:
    """An ASGI app under uvicorn on a loopback port of its own, in a thread."""

    def __init__(self, app) -> None:
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="warning"))
        self.thread = threading.Thread(target=self.server.run, kwargs={"sockets": [self.sock]}, daemon=True)
        self.thread.start()
        deadline = time.time() + 10
        while not self.server.started:
            assert time.time() < deadline, "server did not start"
            time.sleep(0.02)

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(10)
        self.sock.close()


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def configure(**settings) -> None:
    """Edit config.toml by hand, as its owner would, under a running daemon."""
    raw = tomllib.loads(config.CONFIG_PATH.read_text())
    before = config.CONFIG_PATH.stat().st_mtime_ns
    config.CONFIG_PATH.write_text(tomli_w.dumps({**raw, **settings}))
    if config.CONFIG_PATH.stat().st_mtime_ns <= before:
        os.utime(config.CONFIG_PATH, ns=(before + 1, before + 1))


def signed(**claims) -> str:
    body = {"aud": [AUD], "iss": f"https://{TEAM}.cloudflareaccess.com", "exp": time.time() + 600,
            "email": ME, **claims}
    return jwt.encode(body, KEY, algorithm="RS256", headers={"kid": "k1"})


async def jwks(url: str) -> dict:
    return {"keys": [{**jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key(), as_dict=True), "kid": "k1"}]}


@pytest.fixture()
def env(monkeypatch):
    home = Path(tempfile.mkdtemp(prefix="divan-preview-"))
    for mod in (config, servermod, cli):
        monkeypatch.setattr(mod, "CONFIG_DIR", home, raising=False)
    monkeypatch.setattr(config, "CONFIG_PATH", home / "config.toml")
    monkeypatch.setattr(config, "LOG_DIR", home / "logs")
    monkeypatch.setattr(cli, "CONFIG_PATH", home / "config.toml", raising=False)
    upstream = Running(UPSTREAM)
    dead = free_port()              # in the range, nothing listening
    lo, hi = min(upstream.port, dead), max(upstream.port, dead)
    cfg = Config.load()
    local, local_tok = cfg.add_device("phone")
    tunnel, tunnel_tok = cfg.add_device("tunnel browser", tunnel=True)
    # Previews on 127.0.0.1, the panel on `localhost`: two names, two origins,
    # one daemon, as a preview hostname beside the panel's on the same tunnel.
    configure(preview_ports=f"{lo}-{hi}", tunnel_allow_ips=[TUNNEL_IP], preview_host="127.0.0.1")
    srv = Server(Config.load())
    srv.tunnel_access.fetch = jwks
    daemon = Running(srv.app)
    release.clear()
    ns = argparse.Namespace(srv=srv, up=upstream.port, dead=dead, lo=lo, hi=hi, local=local,
                            local_tok=local_tok, tunnel=tunnel, tunnel_tok=tunnel_tok,
                            base=f"http://127.0.0.1:{daemon.port}", panel=f"http://localhost:{daemon.port}",
                            port=daemon.port, home=home)
    try:
        yield ns
    finally:
        release.set()
        daemon.stop()
        upstream.stop()
        shutil.rmtree(home, ignore_errors=True)


def ticket(env, port: int, dev, keep: bool = False, now: float | None = None) -> str:
    return preview.mint_ticket(env.srv.preview_key, port, dev.id, now, keep=keep)


def open_link(env, port: int, dev=None, via: str | None = None, keep: bool = False, **headers) -> str:
    """Open a fresh link and return the cookie it left."""
    dev = dev or env.local
    h = {"CF-Connecting-IP": via, **headers} if via else headers
    r = httpx.get(f"{env.base}/preview/{port}/?{preview.TICKET_PARAM}={ticket(env, port, dev, keep)}&x=1",
                  headers=h)
    assert r.status_code == 303, (r.status_code, r.text)
    assert r.headers["location"] == f"/preview/{port}/?x=1"
    set_cookie = r.headers["set-cookie"]
    assert f"Path=/preview/{port}/" in set_cookie and "HttpOnly" in set_cookie and "SameSite=Lax" in set_cookie
    assert "Max-Age=43200" in set_cookie
    # Host-only: a Domain would hand it to the panel's host as well.
    assert "domain" not in set_cookie.lower()
    assert ("Secure" in set_cookie) == bool(via)
    return set_cookie.split(";")[0]


# ── the proxy ─────────────────────────────────────────────────────────────
def test_get_post_stream_and_websocket_come_back_unchanged(env):
    cookie = open_link(env, env.up)
    h = {"Cookie": cookie}
    r = httpx.get(f"{env.base}/preview/{env.up}/echo?a=1&b=%20x", headers=h)
    assert r.status_code == 200 and r.headers["x-upstream"] == "yes"
    got = r.json()
    assert got["method"] == "GET" and got["path"] == "/echo" and got["query"] == "a=1&b=%20x"
    direct = httpx.get(f"http://127.0.0.1:{env.up}/echo?a=1&b=%20x").json()
    assert got["body"] == direct["body"] == ""

    payload = "x" * 300_000
    r = httpx.post(f"{env.base}/preview/{env.up}/echo", headers=h, content=payload)
    assert r.status_code == 200 and r.json()["method"] == "POST" and r.json()["body"] == payload

    def chunked():
        yield b"part one, "
        yield b"part two"
    r = httpx.put(f"{env.base}/preview/{env.up}/echo", headers=h, content=chunked())
    assert r.json()["body"] == "part one, part two"

    with httpx.stream("GET", f"{env.base}/preview/{env.up}/stream", headers=h, timeout=10) as r:
        assert r.status_code == 200
        pieces = r.iter_raw()
        began = time.monotonic()
        first = next(pieces)
        # Before the server has finished: it waits up to ten seconds for this.
        assert first == b"first\n" and time.monotonic() - began < 5
        release.set()
        assert b"".join(pieces) == b"second\n"

    with ws_connect(f"{env.base.replace('http', 'ws')}/preview/{env.up}/ws", additional_headers={"Cookie": cookie},
                    subprotocols=["vite-hmr"], open_timeout=5) as ws:
        assert ws.subprotocol == "vite-hmr"
        ws.send("hello")
        assert ws.recv(5) == "echo:hello"
        ws.send(b"\x00\x01")
        assert ws.recv(5) == b"echo:\x00\x01"


def test_keep_prefix_asks_for_the_whole_path(env):
    cookie = open_link(env, env.up, keep=True)
    r = httpx.get(f"{env.base}/preview/{env.up}/echo", headers={"Cookie": cookie})
    assert r.status_code == 200 and r.json()["path"] == f"/preview/{env.up}/echo"
    with ws_connect(f"{env.base.replace('http', 'ws')}/preview/{env.up}/ws",
                    additional_headers={"Cookie": cookie}, open_timeout=5) as ws:
        ws.send("hi")
        assert ws.recv(5) == "echo:hi"


def test_bare_prefix_gains_its_slash(env):
    r = httpx.get(f"{env.base}/preview/{env.up}?{preview.TICKET_PARAM}=abc")
    assert r.status_code == 308 and r.headers["location"] == f"/preview/{env.up}/?{preview.TICKET_PARAM}=abc"


def test_vite_timestamp_query_reaches_the_dev_server(env):
    cookie = open_link(env, env.up)
    r = httpx.get(f"{env.base}/preview/{env.up}/echo?t=1767200000000", headers={"Cookie": cookie})
    assert r.status_code == 200
    assert r.json()["path"] == "/echo" and r.json()["query"] == "t=1767200000000"


# ── refusals ──────────────────────────────────────────────────────────────
def test_ports_outside_the_range_are_403_and_a_silent_one_is_502(env):
    cookie = open_link(env, env.up)
    outside = env.hi + 1 if env.hi < 65535 else env.lo - 1
    for port in (outside, 22, 0):
        r = httpx.get(f"{env.base}/preview/{port}/", headers={"Cookie": cookie})
        assert r.status_code == 403, (port, r.status_code)
    # The same port spelled another way is not a second door.
    assert httpx.get(f"{env.base}/preview/0{env.up}/", headers={"Cookie": cookie}).status_code == 403
    # Nor can a link be minted for it.
    with ws_connect(f"{env.panel.replace('http', 'ws')}/ws?token={env.local_tok}", open_timeout=5) as ws:
        ws.send(json.dumps({"id": 1, "type": "preview.open", "data": {"port": outside}}))
        while (msg := json.loads(ws.recv(10))).get("id") != 1:
            pass
    assert msg["type"] == "error" and msg["data"]["code"] == "forbidden"
    dead_cookie = open_link(env, env.dead)
    r = httpx.get(f"{env.base}/preview/{env.dead}/", headers={"Cookie": dead_cookie})
    assert r.status_code == 502
    assert r.text == f"nothing is listening on port {env.dead}\n"


def test_no_cookie_and_bad_tickets_are_401(env):
    assert httpx.get(f"{env.base}/preview/{env.up}/echo").status_code == 401
    # Somebody else's cookie, or one for another port, is no cookie.
    assert httpx.get(f"{env.base}/preview/{env.up}/echo",
                     headers={"Cookie": "divan_preview=1.2.s.ab.cd"}).status_code == 401
    other = open_link(env, env.dead)
    assert httpx.get(f"{env.base}/preview/{env.up}/echo", headers={"Cookie": other}).status_code == 401
    # Used once, it is spent.
    p = preview.TICKET_PARAM
    t = ticket(env, env.up, env.local)
    assert httpx.get(f"{env.base}/preview/{env.up}/?{p}={t}").status_code == 303
    assert httpx.get(f"{env.base}/preview/{env.up}/?{p}={t}").status_code == 401
    # Ten minutes later it never worked.
    t = ticket(env, env.up, env.local)
    real = time.time
    env.srv.preview_clock = lambda: real() + preview.TICKET_TTL_S + 1
    try:
        assert httpx.get(f"{env.base}/preview/{env.up}/?{p}={t}").status_code == 401
    finally:
        env.srv.preview_clock = real
    # One minted before this daemon started may have been spent with the last one.
    t = ticket(env, env.up, env.local, now=env.srv.started - 5)
    assert httpx.get(f"{env.base}/preview/{env.up}/?{p}={t}").status_code == 401
    # A ticket for another port does not open this one.
    t = ticket(env, env.dead, env.local)
    assert httpx.get(f"{env.base}/preview/{env.up}/?{p}={t}").status_code == 401
    # A forged one is nothing.
    assert httpx.get(f"{env.base}/preview/{env.up}/?{p}={t[:-1]}0").status_code == 401


def test_a_revoked_device_loses_its_previews_at_once(env):
    cookie = open_link(env, env.up)
    h = {"Cookie": cookie}
    assert httpx.get(f"{env.base}/preview/{env.up}/echo", headers=h).status_code == 200
    with ws_connect(f"{env.base.replace('http', 'ws')}/preview/{env.up}/ws",
                    additional_headers=h, open_timeout=5) as ws:
        ws.send("before")
        assert ws.recv(5) == "echo:before"
        # `divan revoke`, from another process.
        assert Config.load().revoke(env.local.id)
        assert httpx.get(f"{env.base}/preview/{env.up}/echo", headers=h).status_code == 401
        # The open hot-reload socket goes too, within a recheck.
        deadline = time.time() + preview.RECHECK_S + 3
        closed = False
        while time.time() < deadline:
            try:
                ws.recv(0.5)
            except TimeoutError:
                continue
            except Exception:
                closed = True
                break
        assert closed
    with pytest.raises(Exception):
        with ws_connect(f"{env.base.replace('http', 'ws')}/preview/{env.up}/ws",
                        additional_headers=h, open_timeout=5):
            pass


# ── the tunnel's rules, as for /files ─────────────────────────────────────
def test_tunnel_requests_follow_the_files_rules(env):
    via = {"CF-Connecting-IP": TUNNEL_IP}
    # A tunnel device's link opens only through the tunnel, and its cookie
    # works only there; a tailnet device's the other way round.
    assert httpx.get(f"{env.base}/preview/{env.up}/?{preview.TICKET_PARAM}={ticket(env, env.up, env.tunnel)}").status_code == 401
    tcookie = open_link(env, env.up, env.tunnel, via=TUNNEL_IP)
    assert httpx.get(f"{env.base}/preview/{env.up}/echo", headers={**via, "Cookie": tcookie}).status_code == 200
    assert httpx.get(f"{env.base}/preview/{env.up}/echo", headers={"Cookie": tcookie}).status_code == 401
    lcookie = open_link(env, env.up, env.local)
    assert httpx.get(f"{env.base}/preview/{env.up}/echo", headers={**via, "Cookie": lcookie}).status_code == 401
    files = {"path": str(env.home / "nothing.txt")}
    # An address not in tunnel_allow_ips: refused before anything, like /files.
    stranger = {"CF-Connecting-IP": "192.0.2.77", "Cookie": tcookie}
    assert httpx.get(f"{env.base}/preview/{env.up}/echo", headers=stranger).status_code == 403
    assert httpx.get(f"{env.panel}/files", params=files,
                     headers={**stranger, "Authorization": f"Bearer {env.tunnel_tok}"}).status_code == 403
    # A locked address is refused as well.
    key = env.srv.cfg.tunnel_key(TUNNEL_IP)
    env.srv.tunnel_lock.until[key] = time.time() + 600
    try:
        assert httpx.get(f"{env.base}/preview/{env.up}/echo",
                         headers={**via, "Cookie": tcookie}).status_code == 401
    finally:
        env.srv.tunnel_lock.unlock(key)

    # The header from anything but loopback is somebody writing it themselves.
    forged = TestClient(env.srv.app, client=("100.101.102.103", 50000))
    for path, extra in ((f"/preview/{env.up}/echo", {"Cookie": tcookie}),
                        ("/files", {"Authorization": f"Bearer {env.tunnel_tok}"})):
        r = forged.get(path, params=files if path == "/files" else None, headers={**via, **extra})
        assert r.status_code == 403, (path, r.status_code)

    # With Access configured, no token or a bad one is refused, as on /files.
    configure(tunnel_access_team=TEAM, tunnel_access_aud=AUD)
    for access in ({}, {"Cf-Access-Jwt-Assertion": "not.a.jwt"},
                   {"Cf-Access-Jwt-Assertion": signed(aud=["another"])}):
        r = httpx.get(f"{env.base}/preview/{env.up}/echo", headers={**via, "Cookie": tcookie, **access})
        assert r.status_code == 403, (access, r.status_code)
        r = httpx.get(f"{env.panel}/files", params=files,
                      headers={**via, "Authorization": f"Bearer {env.tunnel_tok}", **access})
        assert r.status_code == 403
    good = {"Cf-Access-Jwt-Assertion": signed()}
    r = httpx.get(f"{env.base}/preview/{env.up}/echo", headers={**via, "Cookie": tcookie, **good})
    assert r.status_code == 200
    with pytest.raises(Exception):
        with ws_connect(f"{env.base.replace('http', 'ws')}/preview/{env.up}/ws",
                        additional_headers={**via, "Cookie": tcookie}, open_timeout=5):
            pass
    with ws_connect(f"{env.base.replace('http', 'ws')}/preview/{env.up}/ws",
                    additional_headers={**via, "Cookie": tcookie, **good}, open_timeout=5) as ws:
        ws.send("through")
        assert ws.recv(5) == "echo:through"


# ── what crosses ──────────────────────────────────────────────────────────
def test_daemon_credentials_never_reach_the_dev_server(env):
    cookie = open_link(env, env.up)
    access_cookie = "CF_Authorization=edge-token"
    r = httpx.get(f"{env.base}/preview/{env.up}/echo", headers={
        "Cookie": f"theirs=1; {cookie}; {access_cookie}; CF_AppSession=s",
        "Authorization": f"Bearer {env.local_tok}",
        "Cf-Access-Jwt-Assertion": "edge-jwt",
        "Cf-Access-Authenticated-User-Email": ME,
        "Origin": env.base,
        "Connection": "keep-alive, X-Secret",
        "X-Secret": "hop",
        "X-Forwarded-Prefix": "/spoofed",
    })
    assert r.status_code == 200
    seen = {k: v for k, v in r.json()["headers"]}
    raw = json.dumps(r.json()["headers"])
    for secret in (env.local_tok, cookie.split("=", 1)[1], "edge-token", "edge-jwt", "CF_AppSession", ME):
        assert secret not in raw, secret
    assert "authorization" not in seen and "x-secret" not in seen
    assert seen["cookie"] == "theirs=1"
    assert seen["host"] == f"127.0.0.1:{env.up}"
    assert seen["x-forwarded-prefix"] == f"/preview/{env.up}"
    assert seen["x-forwarded-proto"] == "http"
    assert seen["origin"] == f"http://127.0.0.1:{env.up}"
    # The page's own bearer is not ours to take away.
    r = httpx.get(f"{env.base}/preview/{env.up}/echo", headers={"Cookie": cookie, "Authorization": "Bearer app-own"})
    assert dict(r.json()["headers"])["authorization"] == "Bearer app-own"
    # Through the tunnel the scheme the browser used is https.
    tcookie = open_link(env, env.up, env.tunnel, via=TUNNEL_IP)
    r = httpx.get(f"{env.base}/preview/{env.up}/echo", headers={
        "CF-Connecting-IP": TUNNEL_IP, "Cookie": f"{tcookie}; CF_Authorization=edge-token",
        "Authorization": f"Bearer {env.tunnel_tok}"})
    seen = dict(r.json()["headers"])
    assert seen["x-forwarded-proto"] == "https" and "cookie" not in seen and "authorization" not in seen
    assert env.tunnel_tok not in json.dumps(r.json())


def test_a_websocket_through_the_door_reaches_the_dev_server_as_its_own_origin(env):
    """The shared Mac's door hands the daemon `Host: 127.0.0.1`; the browser's
    `Origin` is still the preview hostname. A dev server that checks Origin
    on its hot-reload socket (newer Next.js) must see its own."""
    configure(preview_host="preview.example.dev")
    tcookie = open_link(env, env.up, env.tunnel, via=TUNNEL_IP, Host="preview.example.dev")
    url = f"{env.base.replace('http', 'ws')}/preview/{env.up}/ws-origin"
    h = {"CF-Connecting-IP": TUNNEL_IP, "Cookie": tcookie}
    for origin in ("https://preview.example.dev", "https://preview.example.dev:443"):
        with ws_connect(url, additional_headers={**h, "Origin": origin}, open_timeout=5) as ws:
            assert ws.recv(5) == f"http://127.0.0.1:{env.up}", origin
    # Opened on the preview host itself, the page's Origin is the same.
    with ws_connect(url, additional_headers={**h, "Host": "preview.example.dev",
                                             "Origin": "http://preview.example.dev"}, open_timeout=5) as ws:
        assert ws.recv(5) == f"http://127.0.0.1:{env.up}"
    # A socket with neither Host nor Origin on the preview host is not a preview's.
    assert refused_ws(url, **h)


@pytest.mark.parametrize("to,want", [
    ("/login?next=/a", "/preview/{p}/login?next=/a"),
    ("http://127.0.0.1:{p}/x?y=1", "/preview/{p}/x?y=1"),
    ("http://localhost:{p}/", "/preview/{p}/"),
    ("/preview/{p}/already", "/preview/{p}/already"),
    ("https://example.com/away", "https://example.com/away"),
    ("http://127.0.0.1:1/other-port", "http://127.0.0.1:1/other-port"),
    ("relative/path", "relative/path"),
])
def test_location_stays_under_the_prefix(env, to, want):
    cookie = open_link(env, env.up)
    r = httpx.get(f"{env.base}/preview/{env.up}/redirect", params={"to": to.format(p=env.up)},
                  headers={"Cookie": cookie})
    assert r.status_code == 302
    assert r.headers["location"] == want.format(p=env.up)
    cookies = r.headers.get_list("set-cookie")
    assert cookies == [f"sid=1; Path=/preview/{env.up}/; HttpOnly"], cookies


# ── two origins ───────────────────────────────────────────────────────────
def refused_ws(url: str, **headers) -> bool:
    try:
        with ws_connect(url, additional_headers=headers, open_timeout=5):
            return False
    except Exception:
        return True


def test_previews_and_the_panel_never_share_an_origin(env):
    """A page under preview runs whatever script its dependencies bring. On
    the panel's origin it could read the device tokens the panel keeps in its
    storage and open /ws as the person; so the preview host serves nothing
    but /preview/, and the panel's host serves no /preview/."""
    cookie = open_link(env, env.up)
    bearer = {"Authorization": f"Bearer {env.local_tok}"}
    files = {"path": str(env.home / "nothing.txt")}
    # On the preview host, every panel route is refused, a valid token or not.
    for method, path, kw in (("GET", "/", {}), ("GET", "/index.html", {}), ("GET", "/assets/index.js", {}),
                             ("GET", "/chats/abc", {}), ("GET", "/health", {}),
                             ("GET", "/files", {"params": files}), ("POST", "/upload", {"content": b"x"}),
                             ("GET", "/screen.jpg", {}), ("GET", "/plane/pass", {}),
                             ("OPTIONS", "/files", {"headers": {"Origin": env.base,
                                                                "Access-Control-Request-Method": "GET"}})):
        r = httpx.request(method, env.base + path, headers={**bearer, **kw.pop("headers", {})}, **kw)
        assert r.status_code == 403, (method, path, r.status_code)
        assert r.text == "this host serves previews only\n"
    ws = env.base.replace("http", "ws")
    for path in ("/ws", f"/ws?token={env.local_tok}", "/talk"):
        assert refused_ws(ws + path), path
    # The same routes on the panel's host are untouched.
    assert httpx.get(f"{env.panel}/health").status_code == 200
    assert httpx.get(f"{env.panel}/files", params=files, headers=bearer).status_code == 404
    with ws_connect(f"{env.panel.replace('http', 'ws')}/ws?token={env.local_tok}", open_timeout=5):
        pass
    # A page under preview that dials the panel's host names its origin: refused.
    assert refused_ws(f"{env.panel.replace('http', 'ws')}/ws?token={env.local_tok}", Origin=env.base)
    r = httpx.get(f"{env.panel}/files", params=files, headers={**bearer, "Origin": env.base})
    assert r.status_code == 403

    # On the panel's host, /preview/ is refused: the link, the cookie, the socket.
    pws = f"{env.panel.replace('http', 'ws')}/preview/{env.up}/ws"
    for url, h in ((f"{env.panel}/preview/{env.up}/echo", {"Cookie": cookie}),
                   (f"{env.panel}/preview/{env.up}/?{preview.TICKET_PARAM}={ticket(env, env.up, env.local)}", {}),
                   (f"{env.panel}/preview/{env.up}", {})):
        r = httpx.get(url, headers=h)
        assert r.status_code == 403 and r.text == "previews are served on their own host only\n", url
    assert refused_ws(pws, Cookie=cookie)
    # A proxy in front may give a WebSocket a Host of its own (kapi.py does);
    # the browser's Origin still says it is the preview's.
    with ws_connect(pws, additional_headers={"Cookie": cookie, "Origin": env.base}, open_timeout=5) as sock:
        sock.send("x")
        assert sock.recv(5) == "echo:x"
    # ...but an Origin alone never lets plain HTTP in.
    r = httpx.get(f"{env.panel}/preview/{env.up}/echo", headers={"Cookie": cookie, "Origin": env.base})
    assert r.status_code == 403
    # And on the preview host the preview itself works.
    assert httpx.get(f"{env.base}/preview/{env.up}/echo", headers={"Cookie": cookie}).status_code == 200

    # No preview host, no previews: refused on every host, none minted.
    configure(preview_host="")
    for base in (env.base, env.panel):
        r = httpx.get(f"{base}/preview/{env.up}/echo", headers={"Cookie": cookie})
        assert r.status_code == 403 and r.text.startswith("previews are off"), base
    assert httpx.get(f"{env.base}/health").status_code == 200
    with ws_connect(f"{env.panel.replace('http', 'ws')}/ws?token={env.local_tok}", open_timeout=5) as sock:
        sock.send(json.dumps({"id": 1, "type": "preview.open", "data": {"port": env.up}}))
        while (msg := json.loads(sock.recv(10))).get("id") != 1:
            pass
    assert msg["type"] == "error" and msg["data"]["code"] == "previews_off"


def test_the_preview_host_is_matched_by_name_and_port():
    assert preview.is_host("preview.example.dev", "preview.example.dev")
    assert preview.is_host("Preview.Example.Dev.", "preview.example.dev")
    assert preview.is_host("preview.example.dev:8443", "preview.example.dev")
    assert preview.is_host("preview.example.dev:7000", "preview.example.dev:7000")
    assert not preview.is_host("preview.example.dev:7001", "preview.example.dev:7000")
    assert not preview.is_host("divan.example.dev", "preview.example.dev")
    assert not preview.is_host("preview.example.dev.evil.dev", "preview.example.dev")
    assert not preview.is_host("preview.example.dev", "")
    assert not preview.is_host(None, "preview.example.dev")
    assert preview.is_host("[::1]:7000", "[::1]")
    assert preview.origin_host("https://preview.example.dev") == "preview.example.dev"
    assert preview.origin_host("null") is None
    assert preview.origin_for("preview.example.dev", True, 7000) == "https://preview.example.dev"
    assert preview.origin_for("preview.example.dev", False, 7000) == "http://preview.example.dev:7000"
    assert preview.origin_for("100.64.0.1:7000", False, 1) == "http://100.64.0.1:7000"
    assert preview.origin_for("", True, 7000) is None


# ── minting a link ────────────────────────────────────────────────────────
def test_cli_prints_a_working_link_and_the_base_path(env, monkeypatch):
    monkeypatch.setattr(cli, "_already_serving", lambda port: True)
    configure(preview_host="divan-preview.example.dev")
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        cli.cmd_preview(argparse.Namespace(port=env.up, at="divan-preview.example.dev", name="Preview",
                                           keep_prefix=False))
    text = out.getvalue()
    link = next(line for line in text.splitlines() if line.startswith("https://"))
    assert link.startswith(f"https://divan-preview.example.dev/preview/{env.up}/?{preview.TICKET_PARAM}=")
    assert f"Base path: /preview/{env.up}/" in text
    assert f"--keep-prefix --at divan-preview.example.dev" in text
    assert "Note: the link is on preview_host" not in text
    # The device it made is the tunnel's, and the link opens through the tunnel,
    # on the preview host (cloudflared passes the browser's Host on).
    dev = next(d for d in Config.load().devices.values() if d.name == "Preview")
    assert dev.tunnel
    via = {"CF-Connecting-IP": TUNNEL_IP, "Host": "divan-preview.example.dev"}
    r = httpx.get(env.base + link.removeprefix("https://divan-preview.example.dev"), headers=via)
    assert r.status_code == 303 and "Secure" in r.headers["set-cookie"]
    cookie = r.headers["set-cookie"].split(";")[0]
    r = httpx.get(f"{env.base}/preview/{env.up}/echo", headers={**via, "Cookie": cookie})
    assert r.status_code == 200 and r.json()["path"] == "/echo"
    # Asked with the panel's hostname, the link is still on the preview host.
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        cli.cmd_preview(argparse.Namespace(port=env.up, at="divan.example.dev", name="Preview",
                                           keep_prefix=False))
    assert f"\nhttps://divan-preview.example.dev/preview/{env.up}/?{preview.TICKET_PARAM}=" in out.getvalue()
    assert "https://divan.example.dev" not in out.getvalue()
    # Off the tunnel: http, on the daemon's port.
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        cli.cmd_preview(argparse.Namespace(port=env.up, at=None, name="Preview", keep_prefix=False))
    port = Config.load().port
    assert f"\nhttp://divan-preview.example.dev:{port}/preview/{env.up}/?{preview.TICKET_PARAM}=" in out.getvalue()
    # No preview host, no previews: nothing is minted.
    configure(preview_host="")
    err = io.StringIO()
    with contextlib.redirect_stderr(err), pytest.raises(SystemExit):
        cli.cmd_preview(argparse.Namespace(port=env.up, at="divan.example.dev", name="Preview",
                                           keep_prefix=False))
    assert "Previews are off" in err.getvalue()
    configure(preview_host="divan-preview.example.dev")
    # A second link reuses the device instead of adding another.
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        cli.cmd_preview(argparse.Namespace(port=env.up, at="divan.example.dev", name="Preview",
                                           keep_prefix=True))
    # (one for the tunnel, and the one the tailnet link above made)
    assert sorted(d.tunnel for d in Config.load().devices.values() if d.name == "Preview") == [False, True]
    assert f"vite --host 127.0.0.1 --port {env.up} --base /preview/{env.up}/" in out.getvalue()
    # A port outside the range is refused before anything is printed.
    with pytest.raises(SystemExit):
        cli.cmd_preview(argparse.Namespace(port=env.hi + 1 if env.hi < 65535 else env.lo - 1,
                                           at=None, name="Preview", keep_prefix=False))


def test_preview_open_mints_a_link_for_the_asking_device(env):
    with ws_connect(f"{env.panel.replace('http', 'ws')}/ws?token={env.local_tok}", open_timeout=5) as ws:
        ws.send(json.dumps({"id": 1, "type": "preview.open", "data": {"port": env.up}}))
        while (msg := json.loads(ws.recv(10))).get("id") != 1:
            pass
    assert msg["type"] == "ok", msg
    d = msg["data"]
    assert d["base"] == f"/preview/{env.up}/" and d["listening"] is True and d["keep_prefix"] is False
    assert d["path"] == f"/preview/{env.up}/?{preview.TICKET_PARAM}={d['ticket']}"
    assert d["url"] == f"http://127.0.0.1:{env.srv.cfg.port}{d['path']}"
    r = httpx.get(env.base + d["path"])
    assert r.status_code == 303
    r = httpx.get(f"{env.base}/preview/{env.up}/echo", headers={"Cookie": r.headers["set-cookie"].split(";")[0]})
    assert r.status_code == 200


# ── the range ─────────────────────────────────────────────────────────────
def test_the_default_range_is_this_users_hundred_ports():
    assert preview.default_ports(500) == (20000, 20099)
    assert preview.default_ports(501) == (20100, 20199)
    assert preview.default_ports(502) == (20200, 20299)
    assert preview.default_ports(1000) is None          # past 65535: set it by hand
    assert preview.parse_ports("20100-20199") == (20100, 20199)
    for bad in ("", "20100", "20199-20100", "0-10", "1-70000", "a-b", "20100 - x"):
        assert preview.parse_ports(bad) is None, bad
    assert preview.port_of("20150", "20100-20199") == 20150
    assert preview.port_of("20200", "20100-20199") is None
    assert preview.port_of("020150", "20100-20199") is None
    assert preview.port_of("20150", "garbage") is None
    if hasattr(os, "getuid"):
        assert preview.allowed_range("") == preview.default_ports(os.getuid())
