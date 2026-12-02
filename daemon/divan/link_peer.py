"""A computer reached through its link door: this daemon's end of link.py.

A phone paired with `divan pair --link` reaches its computer from anywhere: by
the door's own addresses, a relay or a tunnel, over TLS both ends check for
themselves. This is the same for a computer that is a peer of this one
(fleet.py): what the panel here shows of another computer comes through that
computer's door, and the two need no network in common.

Everything that talks to a peer speaks plain `ws://` and `http://` to a host and
a port. So a linked peer has those too: a port on loopback, kept in peers.json,
where `Forwarder` listens, gives each connection a TLS connection of its own to
the door, and joins the two. The key made when the computers paired is in
`link/peers/<pin>.pem`, readable by this user only.
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import re
import secrets
import socket
import ssl
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from . import link as linkmod

log = logging.getLogger("rac.link.peer")

#: The door's own addresses are tried first; the ways round get this much later.
HEAD_START_S = 0.4
#: Doors, by pin, whose own addresses lost the last dial to a way round. The
#: head start is for a door that answers at home in milliseconds. Away from it
#: every dial would wait it out for an address that is not there, so a door
#: that was last reached the long way is dialled every way at once; the day
#: its own address answers first, the head start is back.
_away: set[str] = set()
#: How long reaching the door may take, however it is reached.
DIAL_S = 10
#: Dials in flight at once for one peer. The door gives a source six places for
#: connections that have proved nothing, and shows out the oldest for a seventh;
#: one dial can be two of them, by a relay and by a tunnel.
DIALS_AT_ONCE = 3
#: Connections to one peer at once; its door has room for 64 of a device's.
OPEN_MAX = 48
#: Callers of the local port that have not shown its token yet. Past this the
#: oldest makes way: the daemon's own say what they want at once.
FRESH_MAX = 24
#: What is read of a connection before there is a door to pass it to.
EARLY_MAX = 65536
#: How long a caller has to say what it wants, and how much it may take.
HEAD_S = 10
HEAD_MAX = 16384
#: A door's own addresses: a home network's, a tailnet's, v4 and v6.
ADDRS_MAX = 8
#: Where a linked peer's loopback port is looked for, above the daemon's own.
PORTS = range(30, 60)
#: A tunnel's name, as it is dialled. A test points this at a carrier.
TUNNEL_URL = "wss://{}/"
_ADDR = re.compile(r"(\[[0-9A-Fa-f:]+\]|[^\s:\[\]]+):(\d{1,5})")


class LinkPeerError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _endpoint(text: str) -> tuple[str, int] | None:
    m = _ADDR.fullmatch(text)
    if not m or not 0 < int(m[2]) < 65536:
        return None
    return m[1].strip("[]"), int(m[2])


@dataclass
class Route:
    """Where a door is, as a pairing link named it."""
    fp: str
    addrs: list[str] = field(default_factory=list)
    relay: str = ""
    tunnel: str = ""

    def as_dict(self) -> dict:
        return {"fp": self.fp, "addrs": self.addrs, "relay": self.relay, "tunnel": self.tunnel}

    @classmethod
    def of(cls, raw) -> "Route | None":
        """Out of peers.json, or anything else that might not be one."""
        if not isinstance(raw, dict) or not re.fullmatch(r"[0-9a-f]{64}", str(raw.get("fp") or "")):
            return None
        addrs = list(dict.fromkeys(a for a in raw.get("addrs") or [] if isinstance(a, str) and _endpoint(a)))[:ADDRS_MAX]
        relay = str(raw.get("relay") or "")
        return cls(raw["fp"], addrs, relay if linkmod.parse_relay(relay) else "",
                   linkmod.parse_tunnel(str(raw.get("tunnel") or "")) or "")

    @property
    def label(self) -> str:
        """`host:port` for the panel, which keeps a computer under it: no two may
        have the same, and a home network's addresses are the next home's too."""
        return f"{self.tunnel or 'door-' + self.fp[:12]}:443"


def parse(text: str) -> tuple[Route, str, str] | None:
    """(route, code, name) from what `divan pair --link` prints; None for
    anything else, or for a link with no pin, no code or no way to the door."""
    parts = urlsplit((text or "").strip())
    if parts.scheme != "divan" or parts.netloc != "link":
        return None
    q = parse_qs(parts.query)
    one = lambda k: (q.get(k) or [""])[0]                             # noqa: E731
    route = Route.of({"fp": one("fp").lower(), "addrs": q.get("a") or [], "relay": one("r"), "tunnel": one("w")})
    if one("v") != "2" or route is None or not linkmod.CODE_SHAPE.fullmatch(one("code")):
        return None
    if not (route.addrs or route.relay or route.tunnel):
        return None
    return route, one("code"), one("name")[:80]


def pem_path(fp: str) -> Path:
    return linkmod.link_dir() / "peers" / f"{fp}.pem"


def forget(fp: str) -> None:
    pem_path(fp).unlink(missing_ok=True)


# ── reaching the door ────────────────────────────────────────────────────────

def _context(pem: Path | None) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    # No authority, no name, no date: the certificate is the one whose hash was
    # in the pairing link or it is not, and `_pinned` looks before a byte is sent.
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    if pem is not None:
        ctx.load_cert_chain(str(pem))
    return ctx


def _pinned(writer: asyncio.StreamWriter, fp: str) -> None:
    tls = writer.get_extra_info("ssl_object")
    der = tls.getpeercert(binary_form=True) if tls is not None else None
    if der is None or linkmod.fingerprint(der) != fp:
        writer.transport.abort()
        raise ssl.SSLError("not the door this peer was paired with")


async def _through_tunnel(name: str, ctx: ssl.SSLContext):
    """The door's TLS, carried in a WebSocket's frames (link.Carrier).

    A socket pair stands in for the network: TLS is spoken over one end, and
    what comes out of the other is a frame. The WebSocket's own TLS is to the
    tunnel's edge and trusts what the system trusts.
    """
    from websockets.asyncio.client import connect
    ws = await connect(TUNNEL_URL.format(name), compression=None, max_size=linkmod.TUNNEL_FRAME_MAX, max_queue=8,
                       ping_interval=linkmod.TUNNEL_PING_S, ping_timeout=None,
                       open_timeout=DIAL_S, close_timeout=linkmod.GOODBYE_S)
    f_writer = None
    carrying: asyncio.Task | None = None
    ours = theirs = None
    try:
        ours, theirs = socket.socketpair()
        for s in (ours, theirs):
            s.setblocking(False)
        f_reader, f_writer = await asyncio.open_connection(sock=theirs)

        async def up() -> None:
            while data := await f_reader.read(65536):
                await ws.send(data)

        async def down() -> None:
            async for frame in ws:
                if not isinstance(frame, bytes):
                    return
                f_writer.write(frame)
                await f_writer.drain()

        async def carry() -> None:
            ways = [asyncio.create_task(up()), asyncio.create_task(down())]
            try:
                await asyncio.wait(ways, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for t in ways:
                    t.cancel()
                await asyncio.gather(*ways, return_exceptions=True)
                # What the door has finished sending still has to be read here.
                await linkmod.finish(f_writer, tail=linkmod.PIPE_GOODBYE_S)
                with contextlib.suppress(Exception):
                    await ws.close()
                ws.transport.abort()

        carrying = asyncio.create_task(carry())
        _carriers.add(carrying)
        carrying.add_done_callback(_carriers.discard)
        return await asyncio.open_connection(sock=ours, ssl=ctx, server_hostname="divan-link",
                                             ssl_handshake_timeout=DIAL_S)
    except BaseException:
        if ours is not None:
            ours.close()
        if carrying is not None:
            carrying.cancel()
        else:
            if theirs is not None:
                theirs.close()
            ws.transport.abort()
        if f_writer is not None:
            f_writer.transport.abort()
        raise


#: Tunnel carriers in flight, held so that they are not collected.
_carriers: set[asyncio.Task] = set()


def _drop(task: asyncio.Task) -> None:
    if not task.cancelled() and task.exception() is None:
        task.result()[1].transport.abort()


async def open_door(route: Route, pem: Path | None):
    """A TLS connection to the door, checked against the pin, by whichever way
    answers first. Raises LinkPeerError when none does in time."""
    ctx = _context(pem)

    async def one(wait: float, dial):
        if wait:
            await asyncio.sleep(wait)
        reader, writer = await dial()
        _pinned(writer, route.fp)
        return reader, writer

    def tcp(at: tuple[str, int], name: str):
        return lambda: asyncio.open_connection(*at, ssl=ctx, server_hostname=name, ssl_handshake_timeout=DIAL_S)

    direct = [e for e in map(_endpoint, route.addrs) if e]
    wait = HEAD_START_S if direct and route.fp not in _away else 0
    tries = [one(0, tcp(e, "divan-link")) for e in direct]
    relay = linkmod.parse_relay(route.relay)
    if relay:
        tries.append(one(wait, tcp(relay, linkmod.relay_name(route.fp))))
    if route.tunnel:
        tries.append(one(wait, lambda: _through_tunnel(route.tunnel, ctx)))
    tasks = [asyncio.create_task(t) for t in tries]
    won = None
    try:
        end = asyncio.get_running_loop().time() + DIAL_S
        left = set(tasks)
        while left and won is None:
            done, left = await asyncio.wait(left, timeout=max(0, end - asyncio.get_running_loop().time()),
                                            return_when=asyncio.FIRST_COMPLETED)
            if not done:
                break
            won = next((t for t in done if not t.cancelled() and t.exception() is None), None)
    except BaseException:
        won = None                                # nobody is there to take it
        raise
    finally:
        for t in tasks:
            if t is not won:
                t.cancel()
                # Answered too, and second, or to nobody.
                t.add_done_callback(_drop)
    if won is None:
        raise LinkPeerError("peer_unreachable", f"{route.label} did not answer, or is not the computer that was paired")
    if direct and len(tasks) > len(direct):
        (_away.discard if tasks.index(won) < len(direct) else _away.add)(route.fp)
    return won.result()


async def pair(route: Route, code: str) -> tuple[dict, bytes]:
    """Spend a pairing code. The door's answer (`device_id`, `token`, `name`,
    `port`) and the key and certificate this computer will show from now on."""
    key = ec.generate_private_key(ec.SECP256R1())
    point = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    reader, writer = await open_door(route, None)
    try:
        writer.write(json.dumps({"code": code, "pub": base64.b64encode(point).decode()}).encode() + b"\n")
        await writer.drain()
        answer = json.loads(await asyncio.wait_for(reader.readline(), DIAL_S))
        if not answer.get("ok"):
            code_ = str(answer.get("error") or "")
            raise LinkPeerError("bad_link" if code_ == "bad_code" else "peer_refused",
                                "that pairing code is unknown, spent or expired" if code_ == "bad_code"
                                else "that computer refused the pairing")
        cert = x509.load_der_x509_certificate(base64.b64decode(answer["cert"]))
        if cert.public_key() != key.public_key() or not answer.get("token"):
            raise ValueError("a certificate for another key")
    except LinkPeerError:
        raise
    except (OSError, ValueError, KeyError, TypeError, AttributeError, asyncio.TimeoutError) as exc:
        raise LinkPeerError("peer_unreachable", f"{route.label} closed the connection without answering") from exc
    finally:
        await linkmod.finish(writer)
    return answer, key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                     serialization.NoEncryption()) + cert.public_bytes(serialization.Encoding.PEM)


def keep(fp: str, pem: bytes) -> None:
    """The pair in place of whatever this computer showed that door before."""
    path = pem_path(fp)
    tmp = path.with_suffix(".tmp")
    linkmod._write_private(tmp, pem)
    tmp.replace(path)


# ── the local port ───────────────────────────────────────────────────────────

class Local:
    """One door's port on loopback.

    Any program on this computer can dial it, another user's too, and behind it
    the door takes the bytes for this computer's. So the first thing said has to
    be a request that carries the token this daemon holds for that peer: to
    anybody else the port is shut, as the peer's own would be. And none may
    claim to come through a tunnel: over there it would be believed.
    """

    def __init__(self, route: Route, pem: Path, token: str):
        self.route = route
        self.pem = pem
        self.token = token
        self._server: asyncio.Server | None = None
        self._gate = asyncio.Semaphore(DIALS_AT_ONCE)
        self._open: set[asyncio.Task] = set()
        self._fresh: dict[int, asyncio.BaseTransport] = {}
        self._proved = 0

    def _admitted(self, head: bytes) -> bool:
        lines = head.split(b"\r\n")
        target = lines[0].split(b" ")
        token = self.token.encode()
        ok = False
        if len(target) == 3 and b"?" in target[1]:
            asked = parse_qs(target[1].split(b"?", 1)[1].decode("latin-1")).get("token") or []
            ok = any(secrets.compare_digest(t.encode(), token) for t in asked)
        for line in lines[1:]:
            name, _, value = line.partition(b":")
            name = name.strip().lower()
            if name == b"cf-connecting-ip":
                return False
            if name == b"authorization" and value.strip()[:7].lower() == b"bearer ":
                ok = ok or secrets.compare_digest(value.strip()[7:].strip(), token)
        return ok

    async def start(self, port: int = 0) -> None:
        self._server = await asyncio.start_server(self._serve, "127.0.0.1", port)

    @property
    def port(self) -> int:
        return self._server.sockets[0].getsockname()[1] if self._server and self._server.sockets else 0

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server = None
        for t in list(self._open):
            t.cancel()
        await asyncio.gather(*self._open, return_exceptions=True)

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        while len(self._fresh) >= FRESH_MAX:
            self._fresh.pop(next(iter(self._fresh))).abort()
        self._fresh[id(writer)] = writer.transport
        me = asyncio.current_task()
        self._open.add(me)
        try:
            await self._join(reader, writer)
        except (OSError, LinkPeerError, asyncio.CancelledError, asyncio.TimeoutError):
            pass
        except Exception:
            log.warning("link peer %s: a connection failed", self.route.label, exc_info=True)
        finally:
            self._fresh.pop(id(writer), None)
            self._open.discard(me)
            writer.transport.abort()

    async def _join(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        early = bytearray()
        try:
            async with asyncio.timeout(HEAD_S):
                while b"\r\n\r\n" not in early:
                    data = await reader.read(HEAD_MAX)
                    if not data or len(early) > HEAD_MAX:
                        return
                    early.extend(data)
        except TimeoutError:
            return
        if not self._admitted(bytes(early).split(b"\r\n\r\n", 1)[0]):
            writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            await linkmod.finish(writer)
            return
        self._fresh.pop(id(writer), None)
        if self._proved >= OPEN_MAX:
            return
        self._proved += 1
        try:
            await self._carry(reader, writer, early)
        finally:
            self._proved -= 1

    async def _carry(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, early: bytearray) -> None:
        async def gave_up() -> None:
            """Ends when the caller has. What it says meanwhile is kept."""
            while len(early) < EARLY_MAX:
                data = await reader.read(EARLY_MAX - len(early))
                if not data:
                    return
                early.extend(data)
            await asyncio.Event().wait()

        async def dial():
            async with self._gate:
                return await open_door(self.route, self.pem)

        door, gone = asyncio.create_task(dial()), asyncio.create_task(gave_up())
        try:
            await asyncio.wait({door, gone}, return_when=asyncio.FIRST_COMPLETED)
        except BaseException:
            door.cancel()
            door.add_done_callback(_drop)
            gone.cancel()
            raise
        gone.cancel()
        if not door.done():
            door.cancel()
            door.add_done_callback(_drop)
            return
        try:
            await gone                    # what it read last is in `early`
        except (asyncio.CancelledError, OSError):
            if asyncio.current_task().cancelling():
                door.add_done_callback(_drop)
                raise
        d_reader, d_writer = door.result()
        try:
            d_writer.write(bytes(early))
            await d_writer.drain()
            await linkmod.splice(reader, writer, d_reader, d_writer)
            await linkmod.finish(writer, tail=linkmod.PIPE_GOODBYE_S)
        finally:
            await linkmod.finish(d_writer)


class Forwarder:
    """Keeps a port open for every linked peer in the directory."""

    EVERY_S = 5

    def __init__(self, directory):
        self.directory = directory
        self.locals: dict[str, Local] = {}
        self._told: dict[str, str] = {}
        self._lock = asyncio.Lock()

    def listening(self, peer) -> bool:
        """Whether the peer's port is ours. When it is not, it is somebody
        else's, and nothing of this computer's is said to it."""
        have = self.locals.get(peer.id)
        return have is not None and (have.port, have.token, have.route) == (
            peer.port, peer.token, Route.of(peer.link))

    async def sync(self) -> None:
        async with self._lock:
            want = {}
            for p in self.directory.all():
                route = Route.of(p.link)
                if route is not None:
                    want[p.id] = (p, route)
            for pid in [i for i, have in self.locals.items()
                        if i not in want or not self.listening(want[i][0])]:
                await self.locals.pop(pid).close()
            for pid, (p, route) in want.items():
                if pid in self.locals:
                    continue
                local = Local(route, pem_path(route.fp), p.token)
                try:
                    await local.start(p.port)
                except OSError as exc:
                    if self._told.get(pid) != str(exc):
                        self._told[pid] = str(exc)
                        log.error("peer %s: port %s could not be opened: %s", p.name, p.port, exc)
                    continue
                self._told.pop(pid, None)
                self.locals[pid] = local

    async def run(self) -> None:
        try:
            while True:
                try:
                    await self.sync()
                except Exception:
                    log.warning("linked peers could not be opened", exc_info=True)
                await asyncio.sleep(self.EVERY_S)
        finally:
            for local in self.locals.values():
                await local.close()
            self.locals = {}


def free_port(base: int, taken: set[int]) -> int:
    """A loopback port for a new linked peer: the same one for as long as it is
    a peer, since tools keep it as that computer's address."""
    for port in (base + n for n in PORTS):
        if port in taken or port > 65535:
            continue
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise LinkPeerError("no_port", "no free local port for that computer")


@contextlib.asynccontextmanager
async def reach(host: str, port: int, token: str, link, pem: bytes | None = None):
    """(host, port) to dial a peer at, whether or not this process is the daemon
    that keeps its port open: a linked one gets a port for the while. `pem` is a
    pair not kept yet."""
    route = Route.of(link)
    if route is None:
        yield host, port
        return
    # A computer with no door of its own has no folder for one yet.
    linkmod.link_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=linkmod.link_dir()) as d:
        path = pem_path(route.fp)
        if pem is not None:
            path = Path(d) / "pair.pem"
            linkmod._write_private(path, pem)
        local = Local(route, path, token)
        await local.start()
        try:
            yield "127.0.0.1", local.port
        finally:
            await local.close()
