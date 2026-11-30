#!/usr/bin/env python3
"""A phone reaches the link door through a tunnel's carrier, and the tunnel reads nothing.

    python scripts/test_link_tunnel.py

A tunnel carries HTTP, so the phone's TLS to the door goes as the binary frames
of a WebSocket, and `link.Carrier` is where they become a connection to the
door again. What matters is the same as for the relay: the phone's TLS ends at
the door and not before it, everything `test_link.py` holds the door to still
holds, and a crowd arriving through the tunnel is counted as the crowd it is.
A real door, a real carrier, and the phone's side of both; the tunnel itself is
the one thing missing, and it is a pipe.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import shutil
import socket
import ssl
import sys
import tempfile
from pathlib import Path

HOME = tempfile.mkdtemp(prefix="divan-tunnel-")
os.environ["DIVAN_HOME"] = HOME
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "daemon"))

from cryptography import x509                                              # noqa: E402
from cryptography.hazmat.primitives import serialization                   # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec                   # noqa: E402
from websockets.asyncio.client import connect                              # noqa: E402
from websockets.exceptions import ConnectionClosed, InvalidStatus          # noqa: E402

from divan import link                                                     # noqa: E402
from divan.config import Config                                            # noqa: E402

failures: list[str] = []
BIG = 3_000_000


def check(ok: bool, label: str, detail: str = "") -> None:
    print(f"  {'ok  ' if ok else 'FAIL'}  {label}{'' if ok else f'  — {detail}'}")
    if not ok:
        failures.append(label)


class Phone:
    """The phone's end: TLS to the door, written into a WebSocket's frames."""

    def __init__(self, ws, pem: str | None):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE          # the pin is checked by hand, as the app does
        if pem:
            ctx.load_cert_chain(pem)
        self.ws = ws
        self.inc, self.out = ssl.MemoryBIO(), ssl.MemoryBIO()
        self.tls = ctx.wrap_bio(self.inc, self.out)
        self.gone = False
        #: Seconds between frames: a phone on a slow line.
        self.pace = 0.0

    async def _flush(self) -> None:
        if data := self.out.read():
            await self.ws.send(data)

    async def _fill(self, timeout: float) -> None:
        try:
            frame = await asyncio.wait_for(self.ws.recv(), timeout)
        except ConnectionClosed:
            self.inc.write_eof()
            self.gone = True
            return
        self.inc.write(frame)
        if self.pace:
            await asyncio.sleep(self.pace)

    async def handshake(self) -> str:
        while True:
            try:
                self.tls.do_handshake()
                break
            except ssl.SSLWantReadError:
                await self._flush()
                await self._fill(5)
        await self._flush()
        return link.fingerprint(self.tls.getpeercert(binary_form=True))

    async def send(self, data: bytes) -> None:
        self.tls.write(data)
        await self._flush()

    async def recv(self, timeout: float = 5) -> bytes:
        while True:
            try:
                return self.tls.read(65536)
            except ssl.SSLWantReadError:
                if self.gone:
                    return b""
                await self._flush()
                await self._fill(timeout)
            except (ssl.SSLZeroReturnError, ssl.SSLEOFError):
                return b""

    async def line(self, timeout: float = 5) -> bytes:
        got = b""
        while not got.endswith(b"\n"):
            more = await self.recv(timeout)
            if not more:
                break
            got += more
        return got


async def main() -> None:
    seen_by_daemon: list[bytes] = []

    async def daemon(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        line = await r.readline()
        seen_by_daemon.append(line)
        # "big" is a download: a lot at once, and the daemon hangs up at once.
        w.write(b"x" * BIG if line == b"big\n" else b"daemon heard: " + line)
        await w.drain()
        w.close()

    inner = await asyncio.start_server(daemon, "127.0.0.1", 0)
    cfg = Config.load()
    identity = link.Identity.load()
    door = link.Door(cfg, identity, ("127.0.0.1", inner.sockets[0].getsockname()[1]))
    await door.start("127.0.0.1", 0)
    carrier = link.Carrier(cfg, door, door.ports[0])
    await carrier.start(0)
    at = f"ws://127.0.0.1:{carrier.port}/"

    async def dial(pem: str | None = None, source: str | None = None, slow: bool = False):
        """What the tunnel does on this machine: a WebSocket to the carrier,
        naming whoever called it. `slow` is a line that takes little at a time."""
        sock = None
        if slow:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 16384)
            sock.setblocking(False)
            await asyncio.get_running_loop().sock_connect(sock, ("127.0.0.1", carrier.port))
        ws = await connect(at, max_size=None, ping_interval=None, max_queue=1 if slow else 16, sock=sock,
                           additional_headers={link.TUNNEL_SOURCE_HEADER: source} if source else None)
        phone = Phone(ws, pem)
        return phone, await phone.handshake(), ws

    # The whole of pairing and one request, with the carrier in the middle.
    key = ec.generate_private_key(ec.SECP256R1())
    point = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    phone, seen, ws = await dial()
    await phone.send(json.dumps({"code": link.mint_code("Far phone"), "pub": base64.b64encode(point).decode()}).encode() + b"\n")
    answer = json.loads(await phone.line() or b"{}")
    await ws.close()
    check(seen == identity.fp, "through the carrier the phone still sees the daemon's own certificate")
    check(bool(answer.get("ok")), "and pairs with it", str(answer))

    pem = str(Path(HOME) / "phone.pem")
    Path(pem).write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        + x509.load_der_x509_certificate(base64.b64decode(answer["cert"])).public_bytes(serialization.Encoding.PEM))
    phone, _, ws = await dial(pem)
    await phone.send(b"hello from far away\n")
    back = await phone.line()
    await ws.close()
    check(back == b"daemon heard: hello from far away\n", "a paired phone's request reaches the daemon and comes back", repr(back))

    # The daemon hangs up the moment it has written; the phone has not begun
    # to read. What is still in the carrier's hands must not go with the close.
    phone, _, ws = await dial(pem)
    await phone.send(b"big\n")
    await asyncio.sleep(1.5)
    got = 0
    try:
        while chunk := await phone.recv(10):
            got += len(chunk)
    except (asyncio.TimeoutError, OSError, ssl.SSLError):
        pass
    await ws.close()
    check(got == BIG, "a download the daemon has finished writing reaches a slow phone whole", f"{got} of {BIG}")

    # The same on a slow line. The daemon has hung up and the carrier has
    # closed, with the last of the download still its own to send: it must
    # wait for the phone's goodbye rather than cut the socket two seconds on.
    phone, _, ws = await dial(pem, slow=True)
    phone.pace = 0.15
    # How much waits in the carrier rather than in the kernel is the kernel's
    # choice and differs by system. Here all of it does.
    for conn in carrier._server.connections:
        conn.transport.set_write_buffer_limits(high=1 << 24)
    await phone.send(b"big\n")
    got = 0
    try:
        while chunk := await phone.recv(10):
            got += len(chunk)
    except (asyncio.TimeoutError, OSError, ssl.SSLError):
        pass
    await ws.close()
    check(got == BIG, "and on a slow line its tail is not cut off by the close", f"{got} of {BIG}")

    seen_by_daemon.clear()
    try:
        phone, _, ws = await dial()
        await phone.send(b"GET / HTTP/1.1\r\n\r\n")
        back = await phone.line(3)
        await ws.close()
    except (ssl.SSLError, ConnectionError, asyncio.TimeoutError, OSError):
        back = b""
    check(back == b"" and not seen_by_daemon,
          "without a certificate the tunnel's way in is as shut as the door's", f"{back!r} {seen_by_daemon!r}")

    # Every caller a tunnel brings arrives from loopback. Counted there, one
    # crowd behind one address would spend the places of everybody else's
    # phones; the carrier tells the door who the tunnel said it was.
    crowd = [await connect(at, ping_interval=None, additional_headers={link.TUNNEL_SOURCE_HEADER: "203.0.113.9"})
             for _ in range(3)]
    await asyncio.sleep(0.3)
    check(door._strangers == 0, "a WebSocket that has said nothing is not at the door at all",
          str(dict(door._strangers_at)))
    for ws in crowd:
        await ws.send(b"\x16\x03\x01")          # the start of a handshake, and no more
    await asyncio.sleep(0.3)
    counted = dict(door._strangers_at)
    check(counted == {"relay:203.0.113.9": 3},
          "strangers the tunnel names are counted as that source, not as loopback", str(counted))
    for ws in crowd:
        await ws.close()

    async def settled() -> bool:
        for _ in range(60):
            if not carrier._places and not carrier._silent:
                return True
            await asyncio.sleep(0.1)
        return False

    async def opened(source: str | None = None, **kw):
        return await connect(at, ping_interval=None,
                             additional_headers={link.TUNNEL_SOURCE_HEADER: source} if source else None, **kw)

    async def status(source: str | None = None, **kw):
        try:
            extra = await opened(source, **kw)
            await extra.close()
            return "let in"
        except InvalidStatus as exc:
            return exc.response.status_code

    async def gone(ws) -> bool:
        try:
            await asyncio.wait_for(ws.wait_closed(), 2)
            return True
        except asyncio.TimeoutError:
            return False

    check(await settled(), "every connection so far has given its place back",
          f"{len(carrier._places)} {len(carrier._silent)}")

    # Full is said before the handshake, in HTTP; but a socket that has said
    # nothing is not worth a phone's place.
    was, link.TUNNEL_CARRY_MAX = link.TUNNEL_CARRY_MAX, 2
    held = [await opened("203.0.113.1"), await opened("203.0.113.1")]
    await asyncio.sleep(0.1)
    newcomer = await opened("198.51.100.1")
    check(await gone(held[0]) and not await gone(held[1]),
          "full of sockets that said nothing, the oldest makes way")
    for ws in (held[1], newcomer):
        await ws.send(b"\x16\x03\x01")
    await asyncio.sleep(0.2)
    refused = await status("198.51.100.1")
    check(refused == 503, "full of ones that did, the next is told so", str(refused))
    for ws in (held[1], newcomer):
        await ws.close()
    link.TUNNEL_CARRY_MAX = was
    await settled()

    # One source spends its own places and nobody else's.
    was, link.TUNNEL_PER_SOURCE = link.TUNNEL_PER_SOURCE, 2
    held = [await opened("203.0.113.1"), await opened("203.0.113.1")]
    await asyncio.sleep(0.1)
    got = (await status("203.0.113.1"), await status("198.51.100.1"))
    check(got == (503, "let in"), "a source with its share is refused and another is not", str(got))
    for ws in held:
        await ws.close()
    link.TUNNEL_PER_SOURCE = was
    await settled()
    was, link.TUNNEL_SILENT_PER_SOURCE = link.TUNNEL_SILENT_PER_SOURCE, 2
    other = await opened("198.51.100.1")
    held = [await opened("203.0.113.1") for _ in range(3)]
    check(await gone(held[0]) and not await gone(other),
          "a source's silent sockets make way for its own, not for others'")
    for ws in (*held, other):
        await ws.close()
    link.TUNNEL_SILENT_PER_SOURCE = was

    ws = await opened()
    await ws.send("text")
    check(await gone(ws), "a text frame ends the connection")
    was, link.PAIR_WAIT_S = link.PAIR_WAIT_S, 0.5
    ws = await opened()
    check(await gone(ws), "a WebSocket that never says anything is closed")
    link.PAIR_WAIT_S = was
    refused = await status(origin="https://example.org")
    check(refused == 403, "a page in a browser is not a phone", str(refused))
    check(await settled(), "and all of them gave their places back",
          f"{len(carrier._places)} {len(carrier._silent)}")

    # The name goes to the phone as it will dial it, so only a name is one.
    names = {t: link.parse_tunnel(t) for t in (
        "Link.Example.org", "https://link.example.org", "link.example.org:443", "link.example.org/x", "localhost", "")}
    check(names == {"Link.Example.org": "link.example.org", "https://link.example.org": None,
                    "link.example.org:443": None, "link.example.org/x": None, "localhost": None, "": None},
          "link_tunnel is a host name or it is nothing", str(names))
    text = link.pair_link(identity.fp, "c" * 32, ["192.0.2.1:8792"], "desk", tunnel="link.example.org")
    check("&w=link.example.org" in text, "the pairing link tells the phone the tunnel's name", text)

    await carrier.close()
    await door.close()
    inner.close()


asyncio.run(main())
shutil.rmtree(HOME, ignore_errors=True)
if failures:
    print(f"\n{len(failures)} failed")
    sys.exit(1)
print("\nall good")
