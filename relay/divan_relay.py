#!/usr/bin/env python3
"""A blind relay for Divan's link door (docs/LINK.md).

    python divan_relay.py --port 8793 [--allow <fingerprint> ...]

A phone that is not on the same network as its computer cannot dial it: the
computer is behind a router and has no address the phone can reach. Both can
dial out, though. This program is somewhere they can both reach, and all it
does is join the two connections end to end.

It is blind by construction. The phone opens TLS 1.3 *through* it to the
daemon, pinned to the daemon's certificate, and the daemon accepts only a
certificate it signed. The relay holds neither key. It sees which daemon a
phone asked for, the two addresses, and how many bytes went by when; it cannot
read them, and anything it changes breaks the connection rather than the
secret.

How the two sides find each other:

- A daemon dials in and says `DIVAN-RELAY/1 HOST`. It is given a nonce and
  proves it holds its identity key by signing it; from then on it is known here
  by its certificate's sha256, the same pin its phones hold. It keeps this
  connection open and nothing private ever travels on it.
- A phone simply starts TLS, with the pin as the server name. The first record
  of a TLS handshake carries that name in the clear, so the relay reads the
  name without being a party to anything, and tells the daemon it has a caller.
- The daemon dials in a second time, `DIVAN-RELAY/1 ACCEPT <id>`, and the two
  sockets are spliced. The phone's handshake, held back until now, goes through
  as the first bytes.

No accounts and nothing kept on disk. `--allow` limits which daemons may
register here, by fingerprint, which is what a relay you run for yourself
wants: without it, anybody who can reach the port can use it to carry bytes
between two machines of their own.

Needs Python 3.11 and `cryptography`.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import logging
import secrets
import socket

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

log = logging.getLogger("divan.relay")

MAGIC = b"DIVAN-RELAY/1 "
#: What the daemon signs, in front of the nonce. A signature made for this
#: relay is not one that means anything anywhere else the key is used.
PROOF_CONTEXT = b"divan-relay-host-v1:"
#: The name a phone puts in its TLS handshake: the pin in two labels (a DNS
#: label holds 63 characters and the pin is 64), under a suffix that is not a
#: real domain and never resolves.
NAME_SUFFIX = ".divan-link"

#: A connection gets this long to say who it is, and a phone this long for its
#: daemon to come and fetch it.
HELLO_S = 10
#: A daemon that has said nothing for this long is gone; it pings every 25 s.
HOST_QUIET_S = 90
#: A spliced pair with no byte either way for this long is closed. The app
#: pings its socket every 15 s, so only a dead pair is ever this quiet.
IDLE_S = 600
PER_HOST_MAX = 64
PER_ADDR_MAX = 128
PARKED_MAX = 256

# A fatal TLS alert, `unrecognized_name`: what a phone is told when the daemon
# it asked for is not here, so that it reads as "not reachable" rather than as
# a connection that died for no reason.
ALERT_UNKNOWN_NAME = bytes([0x15, 0x03, 0x03, 0x00, 0x02, 0x02, 0x70])


def server_name(hello: bytes) -> str | None:
    """The server name in a TLS ClientHello (one whole handshake record's
    body), or None if it is not one or names nobody."""
    try:
        if hello[0] != 0x01:
            return None
        end = 4 + int.from_bytes(hello[1:4], "big")
        if end > len(hello):
            return None
        i = 4 + 2 + 32                                     # version, random
        i += 1 + hello[i]                                  # session id
        i += 2 + int.from_bytes(hello[i:i + 2], "big")     # cipher suites
        i += 1 + hello[i]                                  # compression
        ext_end = i + 2 + int.from_bytes(hello[i:i + 2], "big")
        i += 2
        if ext_end > end:
            return None
        while i + 4 <= ext_end:
            kind = int.from_bytes(hello[i:i + 2], "big")
            size = int.from_bytes(hello[i + 2:i + 4], "big")
            i += 4
            if kind == 0:
                # list length (2), then entries: type (1), length (2), name
                if hello[i + 2] != 0:
                    return None
                n = int.from_bytes(hello[i + 3:i + 5], "big")
                if i + 5 + n > i + size:
                    return None
                return hello[i + 5:i + 5 + n].decode("ascii")
            i += size
    except (IndexError, UnicodeDecodeError):
        pass
    return None


def pin_of(name: str | None) -> str | None:
    """The fingerprint a server name stands for, or None."""
    if not name or not name.endswith(NAME_SUFFIX):
        return None
    fp = name[:-len(NAME_SUFFIX)].replace(".", "")
    if len(fp) != 64 or any(c not in "0123456789abcdef" for c in fp):
        return None
    return fp


async def splice(a_reader: asyncio.StreamReader, a_writer: asyncio.StreamWriter,
                 b_reader: asyncio.StreamReader, b_writer: asyncio.StreamWriter,
                 idle: float | None = None) -> None:
    """Carry bytes both ways until either side closes, or neither has said
    anything for `idle` seconds."""
    async def pump(src: asyncio.StreamReader, dst: asyncio.StreamWriter) -> None:
        while True:
            data = await (asyncio.wait_for(src.read(65536), idle) if idle else src.read(65536))
            if not data:
                return
            dst.write(data)
            await dst.drain()

    ways = [asyncio.create_task(pump(a_reader, b_writer)), asyncio.create_task(pump(b_reader, a_writer))]
    try:
        _, pending = await asyncio.wait(ways, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in ways:
            t.cancel()
        await asyncio.gather(*ways, return_exceptions=True)


class Host:
    def __init__(self, fp: str, writer: asyncio.StreamWriter):
        self.fp = fp
        self.writer = writer
        self.open = 0


class Relay:
    def __init__(self, allow: set[str] | None = None, idle: float = IDLE_S):
        self.allow = allow
        self.idle = idle
        self.hosts: dict[str, Host] = {}
        #: Phones waiting for their daemon: id -> a future the daemon's second
        #: connection is handed over through.
        self.parked: dict[str, asyncio.Future] = {}
        self.by_addr: dict[str, int] = {}
        self._server: asyncio.Server | None = None

    async def start(self, host: str | None, port: int) -> None:
        self._server = await asyncio.start_server(self._serve, host, port, limit=4096)

    @property
    def port(self) -> int:
        return self._server.sockets[0].getsockname()[1]

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
        for h in list(self.hosts.values()):
            h.writer.close()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        peer = writer.get_extra_info("peername")
        addr = peer[0] if peer else "?"
        if self.by_addr.get(addr, 0) >= PER_ADDR_MAX:
            writer.close()
            return
        self.by_addr[addr] = self.by_addr.get(addr, 0) + 1
        sock = writer.get_extra_info("socket")
        if sock is not None:
            # A peer that vanished without closing is found by the kernel
            # rather than held here for ever.
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        try:
            head = await asyncio.wait_for(reader.readexactly(5), HELLO_S)
            if head[0] == 0x16:
                await self._phone(head, reader, writer)
            elif head == MAGIC[:5]:
                line = head + await asyncio.wait_for(reader.readline(), HELLO_S)
                words = line[len(MAGIC):].split()
                if line.startswith(MAGIC) and words == [b"HOST"]:
                    await self._host(reader, writer, addr)
                elif line.startswith(MAGIC) and len(words) == 2 and words[0] == b"ACCEPT":
                    await self._accept(words[1].decode("ascii", "replace"), reader, writer)
        except (asyncio.TimeoutError, asyncio.IncompleteReadError, ConnectionError, ValueError, OSError):
            pass
        finally:
            writer.close()
            self.by_addr[addr] -= 1
            if not self.by_addr[addr]:
                del self.by_addr[addr]

    # ── a daemon registering ────────────────────────────────────────────────
    async def _host(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, addr: str) -> None:
        nonce = secrets.token_hex(32).encode()
        writer.write(b"NONCE " + nonce + b"\n")
        await writer.drain()
        words = (await asyncio.wait_for(reader.readline(), HELLO_S)).split()
        if len(words) != 3 or words[0] != b"PROOF":
            return
        try:
            der = base64.b64decode(words[1], validate=True)
            pub = x509.load_der_x509_certificate(der).public_key()
            if not isinstance(pub, ec.EllipticCurvePublicKey):
                return
            pub.verify(base64.b64decode(words[2], validate=True), PROOF_CONTEXT + nonce, ec.ECDSA(hashes.SHA256()))
        except (ValueError, InvalidSignature):
            return
        fp = hashlib.sha256(der).hexdigest()
        if self.allow is not None and fp not in self.allow:
            writer.write(b"ERR not_allowed\n")
            await writer.drain()
            log.warning("refused daemon %s… from %s: not on the allow list", fp[:8], addr)
            return
        # The same daemon again is the same daemon after its network changed:
        # the new connection is the live one, and the old is let go.
        old = self.hosts.get(fp)
        if old is not None:
            old.writer.close()
        me = Host(fp, writer)
        self.hosts[fp] = me
        writer.write(b"OK\n")
        await writer.drain()
        log.info("daemon %s… registered from %s (%d here)", fp[:8], addr, len(self.hosts))
        try:
            while True:
                line = await asyncio.wait_for(reader.readline(), HOST_QUIET_S)
                if not line:
                    return
                if line.strip() == b"PING":
                    writer.write(b"PONG\n")
                    await writer.drain()
        finally:
            if self.hosts.get(fp) is me:
                del self.hosts[fp]
                log.info("daemon %s… gone (%d here)", fp[:8], len(self.hosts))

    # ── a phone calling ─────────────────────────────────────────────────────
    async def _phone(self, head: bytes, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        size = int.from_bytes(head[3:5], "big")
        if not 4 <= size <= 16384:
            return
        hello = await asyncio.wait_for(reader.readexactly(size), HELLO_S)
        host = self.hosts.get(pin_of(server_name(hello)) or "")
        if host is None or host.open >= PER_HOST_MAX or len(self.parked) >= PARKED_MAX:
            writer.write(ALERT_UNKNOWN_NAME)
            await writer.drain()
            return
        cid = secrets.token_hex(16)
        fetched: asyncio.Future = asyncio.get_running_loop().create_future()
        self.parked[cid] = fetched
        host.open += 1
        done = asyncio.Event()
        try:
            host.writer.write(b"CONN " + cid.encode() + b"\n")
            await host.writer.drain()
            d_reader, d_writer, d_done = await asyncio.wait_for(fetched, HELLO_S)
            done = d_done
            d_writer.write(head + hello)
            await d_writer.drain()
            await splice(reader, writer, d_reader, d_writer, self.idle)
        finally:
            self.parked.pop(cid, None)
            host.open -= 1
            done.set()

    async def _accept(self, cid: str, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        fetched = self.parked.pop(cid, None)
        if fetched is None or fetched.done():
            return
        # The phone's side does the carrying; this side only has to keep its
        # socket open until that is over.
        done = asyncio.Event()
        fetched.set_result((reader, writer, done))
        await done.wait()


async def main() -> None:
    ap = argparse.ArgumentParser(description="A blind relay for Divan's link door.")
    ap.add_argument("--host", default=None, help="address to listen on (default: every interface)")
    ap.add_argument("--port", type=int, default=8793)
    ap.add_argument("--allow", nargs="*", metavar="FINGERPRINT",
                    help="only these daemons may register (the `fp` in `divan pair --link`)")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    allow = {a.lower() for a in args.allow} if args.allow else None
    relay = Relay(allow)
    await relay.start(args.host, args.port)
    log.info("relay on port %d, %s", relay.port,
             f"{len(allow)} daemon(s) allowed" if allow else "open to any daemon")
    await asyncio.Event().wait()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
