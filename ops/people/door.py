#!/usr/bin/env python3
"""The team door: one public name for everybody's Divan on this Mac.

cloudflared hands every request for the team's hostname to this, on loopback
(door.port of the site pack, inside the ports the firewall keeps other users
off). Cloudflare Access has signed somebody in by then and says who in a
signed token; this checks the token and passes the request, unchanged, to that
person's own daemon. Nobody else's can be named: the port comes from the mail
in the token and from doors.json, never from anything the request says.

Two things stand behind it, so that a mistake here opens nothing by itself:
the person's daemon checks the same token again and takes only their own mail
(`tunnel_access_emails`), and it asks for a device token of its own.

A request without CF-Connecting-IP did not come through the tunnel and is
refused: passed on, the daemon would take it for one from this machine.

doors.json (in the site pack): {"team": "...", "aud": "...", "people": {"mail":
port}}; read again when it changes. Another hostname with an Access
application of its own (on another Cloudflare account, say) is one more of the
same under "doors", keyed by the hostname: {"doors": {"host": {"team": ...,
"aud": ..., "people": ...}}}. The Host cloudflared sends picks it; any other
Host gets the top-level door.

Somebody whose Divan is on another computer has that computer's link door
(docs/LINK.md) in place of a port: {"mail": {"fp": ..., "tunnel": ...}}, the line
`door.py pair` prints for a `divan pair --link` link of theirs on stdin. The
sign-in goes along and is checked again over there as it is here.

Run by the admin's launchd job com.divan.people.door (divan-people install)
with the admin's daemon Python, from the admin's checkout.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import secrets
import sys
from pathlib import Path
from typing import Callable

import httpx
import uvicorn
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake

from divan import link_peer
from divan.security import AccessRefused, Told, TunnelAccess

HERE = Path(__file__).resolve().parent
HOP = {b"connection", b"keep-alive", b"proxy-authenticate", b"proxy-authorization", b"te", b"trailer",
       b"transfer-encoding", b"upgrade", b"proxy-connection"}
CACHE = {b"cache-control", b"expires", b"pragma", b"cdn-cache-control",
         b"cloudflare-cdn-cache-control", b"surrogate-control"}
WS_OWN = {b"sec-websocket-key", b"sec-websocket-version", b"sec-websocket-extensions", b"sec-websocket-protocol"}

#: The header the door shows its own ports to other computers (`Far`).
WORD = b"divan-door"
FAR_READ_TIMEOUT_S = 60.0
FAR_POOL_TIMEOUT_S = 5.0

log = logging.getLogger("door")


def _git_head(checkout: Path) -> str:
    """The checkout's current commit SHA without spawning git, or ''."""
    dot = checkout / ".git"
    try:
        if dot.is_file():
            line = dot.read_text(encoding="utf-8").strip()
            git_dir = (checkout / line.removeprefix("gitdir:").strip()).resolve()
        elif dot.is_dir():
            git_dir = dot
        else:
            return ""
        common = git_dir
        if (git_dir / "commondir").is_file():
            common = (git_dir / (git_dir / "commondir").read_text(encoding="utf-8").strip()).resolve()
        head = (git_dir / "HEAD").read_text(encoding="utf-8").strip()
        if not head.startswith("ref:"):
            return head
        ref = head.removeprefix("ref:").strip()
        for base in (git_dir, common):
            if (base / ref).is_file():
                return (base / ref).read_text(encoding="utf-8").strip()
        packed = common / "packed-refs"
        if packed.is_file():
            for ln in packed.read_text(encoding="utf-8").splitlines():
                parts = ln.split()
                if len(parts) == 2 and parts[1] == ref:
                    return parts[0]
        return head
    except OSError:
        return ""


def code_revision(checkout: Path | None = None) -> tuple:
    """Revision stamp of the checkout and loaded modules so the door exits for
    a clean KeepAlive restart when the checkout updates."""
    root = checkout if checkout is not None else HERE.parent.parent
    files = [Path(__file__)]
    for mod_name in ("divan.link_peer", "divan.security"):
        mod = sys.modules.get(mod_name)
        mod_file = getattr(mod, "__file__", None)
        if mod_file:
            files.append(Path(mod_file))
    stamps = []
    for p in files:
        try:
            stamps.append(p.stat().st_mtime_ns)
        except OSError:
            stamps.append(0)
    return (_git_head(root), *stamps)


class Far(link_peer.Local):
    """The port here of a Divan on another computer, for this process alone.

    Any program on this computer can dial it, and only a connection's first
    request is looked at. One without CF-Connecting-IP passes over there for one
    from that computer itself, past the Access check: the door never sends one,
    and nobody else knows the word it says (`Door.word`). Each far computer gets
    its own connection pool and timeouts."""

    def __init__(self, route: link_peer.Route, pem: Path, token: str, *,
                 max_connections: int = link_peer.OPEN_MAX // 2,
                 read_timeout: float = FAR_READ_TIMEOUT_S,
                 pool_timeout: float = FAR_POOL_TIMEOUT_S) -> None:
        super().__init__(route, pem, token)
        self.http = httpx.AsyncClient(
            timeout=httpx.Timeout(read_timeout, connect=5.0, write=30.0, pool=pool_timeout),
            follow_redirects=False, trust_env=False,
            limits=httpx.Limits(max_connections=max_connections, keepalive_expiry=3))

    def _admitted(self, head: bytes) -> bool:
        said = [ln.partition(b":")[2].strip() for ln in head.split(b"\r\n")[1:]
                if ln.partition(b":")[0].strip().lower() == WORD]
        return any(secrets.compare_digest(v, self.token.encode()) for v in said)

    async def close(self) -> None:
        await self.http.aclose()
        await super().close()


class Door:
    def __init__(self, conf: Path, access: TunnelAccess | None = None, *,
                 far_max_connections: int = link_peer.OPEN_MAX // 2,
                 far_read_timeout: float = FAR_READ_TIMEOUT_S,
                 far_pool_timeout: float = FAR_POOL_TIMEOUT_S,
                 checkout: Path | None = None,
                 on_code_change: Callable[[], None] | None = None,
                 code_check_interval: float = 5.0) -> None:
        self.conf = conf
        self.access = access or TunnelAccess()
        self.told = Told()
        self._read: tuple[float, dict] | None = None
        self.http = httpx.AsyncClient(
            timeout=httpx.Timeout(None, connect=5), follow_redirects=False, trust_env=False,
            # A connection of its own for every request: two people's never share one.
            limits=httpx.Limits(max_keepalive_connections=0))
        self._far_max_connections = far_max_connections
        self._far_read_timeout = far_read_timeout
        self._far_pool_timeout = far_pool_timeout
        self.far: dict[str, Far] = {}
        self.word = secrets.token_urlsafe(32)
        self._opening = asyncio.Lock()
        self._checkout = checkout if checkout is not None else HERE.parent.parent
        self._revision = code_revision(self._checkout)
        self._on_code_change = on_code_change
        self._code_check_interval = code_check_interval

    async def _watch_code(self) -> None:
        while True:
            await asyncio.sleep(self._code_check_interval)
            if code_revision(self._checkout) != self._revision:
                if self._on_code_change is not None:
                    self._on_code_change()
                return

    def settings(self) -> dict:
        at = self.conf.stat().st_mtime
        if self._read is None or self._read[0] != at:
            self._read = (at, json.loads(self.conf.read_text()))
        return self._read[1]

    async def port_for(self, scope) -> tuple[int, str]:
        """Whose daemon this request is for, with its pin when it is on another
        computer, or AccessRefused."""
        if not any(n.lower() == b"cf-connecting-ip" for n, _ in scope["headers"]):
            raise AccessRefused("not through the tunnel")
        try:
            s = self.settings()
            host = next((v for n, v in scope["headers"] if n.lower() == b"host"), b"")
            s = s.get("doors", {}).get(host.decode("latin-1").split(":")[0].lower(), s)
            people = {str(m).strip().lower(): link_peer.Route.of(p) if isinstance(p, dict) else int(p)
                      for m, p in s["people"].items()}
            team, aud = str(s["team"]), str(s["aud"])
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            raise AccessRefused(f"doors.json: {exc!r}") from None
        if not people:
            raise AccessRefused("nobody in doors.json")
        mail = await self.access.email(TunnelAccess.token(scope), team, aud, set(people))
        if mail not in people:           # a token with no mail in it is nobody's
            raise AccessRefused("a token with no mail")
        at = people[mail]
        if at is None:
            raise AccessRefused("doors.json: a person with no way to their computer")
        if isinstance(at, int):
            return at, ""
        async with self._opening:
            far = self.far.get(at.fp)
            if far is None or far.route != at:
                if far is not None:
                    await self.far.pop(at.fp).close()
                far = Far(at, link_peer.pem_path(at.fp), self.word,
                          max_connections=self._far_max_connections,
                          read_timeout=self._far_read_timeout,
                          pool_timeout=self._far_pool_timeout)
                await far.start()
                self.far[at.fp] = far
        return far.port, at.fp

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "lifespan":
            watcher: asyncio.Task | None = None
            while True:
                m = await receive()
                if m["type"] == "lifespan.startup" and self._on_code_change is not None:
                    watcher = asyncio.create_task(self._watch_code())
                await send({"type": m["type"] + ".complete"})
                if m["type"] == "lifespan.shutdown":
                    if watcher is not None:
                        watcher.cancel()
                        with contextlib.suppress(asyncio.CancelledError):
                            await watcher
                    await self.http.aclose()
                    for far in self.far.values():
                        await far.close()
                    return
        try:
            port, fp = await self.port_for(scope)
        except AccessRefused as exc:
            self.told(f"refused:{exc}", "refused: %s", exc)
            if scope["type"] == "websocket":
                await receive()
                await send({"type": "websocket.close", "code": 1008})
            else:
                await self.say(send, 403, b"forbidden\n")
            return
        if scope["type"] == "websocket":
            await self.ws(scope, receive, send, port, fp)
        else:
            await self.request(scope, receive, send, port, fp)

    @staticmethod
    async def say(send, status: int, body: bytes) -> None:
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"text/plain"), (b"cache-control", b"no-store")]})
        await send({"type": "http.response.body", "body": body})

    @staticmethod
    def target(scope) -> str:
        raw = scope.get("raw_path") or scope["path"].encode()
        path = raw.split(b"?")[0].decode("latin-1")
        if not path.startswith("/"):
            path = "/" + path
        query = scope.get("query_string") or b""
        return path + ("?" + query.decode("latin-1") if query else "")

    @staticmethod
    def headers(scope, drop: set[bytes]) -> list[tuple[bytes, bytes]]:
        named = {t.strip().lower() for n, v in scope["headers"] if n.lower() == b"connection" for t in v.split(b",")}
        return [(n, v) for n, v in scope["headers"] if n.lower() not in HOP | drop and
                (n.lower() not in named or n.lower().startswith(b"cf-"))]

    @staticmethod
    def moved_in(scope, fp: str) -> list[tuple[bytes, bytes]]:
        """For the first page a browser gets from a Divan on another computer:
        what it kept under this name is another Divan's, a device token this one
        refuses among it, and goes. A cookie says it is done."""
        sent = {n.lower(): v for n, v in scope["headers"]}
        mark = b"divan_far=" + fp[:16].encode()
        if not fp or sent.get(b"sec-fetch-dest") != b"document" or any(
                c.strip() == mark for n, v in scope["headers"] if n.lower() == b"cookie" for c in v.split(b";")):
            return []
        return [(b"clear-site-data", b'"storage"'),
                (b"set-cookie", mark + b"; Path=/; Max-Age=31536000; Secure; HttpOnly; SameSite=Lax")]

    async def request(self, scope, receive, send, port: int, fp: str = "") -> None:
        headers = self.headers(scope, set()) + ([(WORD, self.word.encode())] if fp else [])
        has_body = any(n.lower() in (b"content-length", b"transfer-encoding") for n, _ in scope["headers"])
        body_q: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=4)
        disconnected = False
        started = False
        work: asyncio.Task | None = None

        async def watch_client() -> None:
            nonlocal disconnected
            reading = has_body
            while True:
                m = await receive()
                if m["type"] == "http.disconnect":
                    disconnected = True
                    if reading:
                        with contextlib.suppress(asyncio.QueueFull):
                            body_q.put_nowait(None)
                    if work is not None:
                        work.cancel()
                    return
                if reading:
                    chunk = m.get("body") or b""
                    if chunk:
                        await body_q.put(chunk)
                    if not m.get("more_body"):
                        await body_q.put(None)
                        reading = False

        async def body():
            while True:
                chunk = await body_q.get()
                if chunk is None:
                    if disconnected:
                        raise ConnectionError("the browser went away")
                    return
                yield chunk

        async def forward() -> None:
            nonlocal started
            far = self.far.get(fp) if fp else None
            http = far.http if far is not None else self.http
            req = http.build_request(scope["method"], f"http://127.0.0.1:{port}{self.target(scope)}",
                                     headers=headers, content=body() if has_body else None)
            res = await http.send(req, stream=True)
            try:
                started = True
                # One shared hostname serves different origins by signed-in identity:
                # responses are marked private and never cached across people.
                out_headers = ([(n.lower(), v) for n, v in res.headers.raw if n.lower() not in HOP | CACHE]
                               + [(b"cache-control", b"private, no-store")]
                               + self.moved_in(scope, fp))
                await send({"type": "http.response.start", "status": res.status_code, "headers": out_headers})
                if scope["method"] != "HEAD":
                    async for chunk in res.aiter_raw():
                        await send({"type": "http.response.body", "body": chunk, "more_body": True})
                await send({"type": "http.response.body", "body": b""})
            finally:
                await res.aclose()

        work = asyncio.create_task(forward())
        watcher = asyncio.create_task(watch_client())
        try:
            await work
        except asyncio.CancelledError:
            if not disconnected:
                raise
        except (httpx.HTTPError, httpx.InvalidURL, ConnectionError) as exc:
            if started or disconnected:
                if not disconnected:
                    raise
            else:
                self.told(f"down:{port}", "port %s: %r", port, exc)
                await self.say(send, 502, b"this computer's Divan is not answering\n")
        finally:
            watcher.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await watcher

    async def ws(self, scope, receive, send, port: int, fp: str = "") -> None:
        await receive()                                          # websocket.connect
        try:
            up = await connect(
                f"ws://127.0.0.1:{port}{self.target(scope)}",
                additional_headers=[(n.decode("latin-1"), v.decode("latin-1"))
                                    for n, v in self.headers(scope, WS_OWN | {b"host", b"origin", b"user-agent"})
                                    + ([(WORD, self.word.encode())] if fp else [])],
                origin=next((v.decode("latin-1") for n, v in scope["headers"] if n.lower() == b"origin"), None),
                user_agent_header=next((v.decode("latin-1") for n, v in scope["headers"] if n.lower() == b"user-agent"), None),
                subprotocols=list(scope.get("subprotocols") or []) or None,
                compression=None, max_size=64 << 20, ping_interval=None, open_timeout=10, proxy=None)
        except (OSError, asyncio.TimeoutError, InvalidHandshake) as exc:
            self.told(f"ws:{port}", "port %s would not open a socket: %r", port, exc)
            await send({"type": "websocket.close", "code": 1008 if isinstance(exc, InvalidHandshake) else 1013})
            return
        await send({"type": "websocket.accept", "subprotocol": up.subprotocol})

        async def out() -> None:
            while True:
                m = await receive()
                if m["type"] == "websocket.disconnect":
                    return
                await up.send(m["text"] if m.get("text") is not None else m.get("bytes") or b"")

        async def back() -> None:
            async for m in up:
                await send({"type": "websocket.send", **({"text": m} if isinstance(m, str) else {"bytes": m})})

        ways = [asyncio.create_task(out()), asyncio.create_task(back())]
        done, _ = await asyncio.wait(ways, return_when=asyncio.FIRST_COMPLETED)
        for t in ways:
            t.cancel()
        results = await asyncio.gather(*ways, return_exceptions=True)
        if ways[1] in done or isinstance(results[0], ConnectionClosed):
            # The daemon ended it: 4401 and the like mean something to the panel.
            code = up.close_code
            try:
                await send({"type": "websocket.close", "code": code if code and code not in (1005, 1006, 1015) else 1011,
                            "reason": up.close_reason or ""})
            except Exception:
                pass
        await up.close()


async def pair(text: str) -> None:
    """Spend the pairing link of a Divan on another computer and print what
    doors.json calls its person. The device token that comes with it is not
    kept: this door carries requests there and signs in as nobody."""
    got = link_peer.parse(text)
    if got is None:
        sys.exit("not a link `divan pair --link` printed")
    route, code, _ = got
    _, pem = await link_peer.pair(route, code)
    link_peer.keep(route.fp, pem)
    print(json.dumps(route.as_dict()))


def main() -> None:
    if sys.argv[1:] == ["pair"]:
        return asyncio.run(pair(sys.stdin.read()))
    sys.path.insert(0, str(HERE))
    import sitepack
    conf = sitepack.read_conf()
    site = Path(os.environ.get("DIVAN_SITE_DIR", "").strip() or conf["SITE_DIR"])
    checkout = Path(conf.get("CHECKOUT") or HERE.parent.parent)
    state_dir = os.environ.get("DIVAN_PEOPLE_STATE", "").strip() or conf.get("STATE") or ""
    if state_dir:
        with contextlib.suppress(OSError):
            st = Path(state_dir)
            st.mkdir(parents=True, exist_ok=True)
            (st / "door.commit").write_text(_git_head(checkout) + "\n", encoding="utf-8")
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING, format="%(asctime)s %(name)s %(message)s")
    server: uvicorn.Server | None = None

    def reload_on_update() -> None:
        if server is not None:
            log.warning("checkout updated; exiting for launchd KeepAlive restart")
            server.should_exit = True

    app = Door(site / "doors.json", checkout=checkout, on_code_change=reload_on_update)
    server = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=int(conf["DOOR_PORT"]), log_level="warning", proxy_headers=False,
        server_header=False, date_header=False, ws_max_size=64 << 20, ws_ping_interval=None,
        ws_ping_timeout=None, timeout_graceful_shutdown=5, access_log=False))
    server.run()


if __name__ == "__main__":
    main()
