#!/usr/bin/env python3
"""A blind relay for Divan's link door (docs/LINK.md).

    python divan_relay.py --name relay.example.org:8793 [--allow <fingerprint> ...]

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

- A daemon dials in and says `DIVAN-RELAY/1 HOST <the address it dialled>`.
  It is given a nonce and proves it holds its identity key by signing the
  nonce together with that address; from then on it is known here by its
  certificate's sha256, the same pin its phones hold. The address is in the
  signature so that a proof made for one relay is no use at another: `--name`
  is what this relay answers to, and a proof for any other name is refused.
  The daemon keeps this connection open and nothing private travels on it.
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
import ipaddress
import logging
import re
import secrets
import socket

from cryptography import x509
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
#: A write to somebody who has stopped reading is given this long.
SEND_S = 10
#: What is still on its way to a peer when the other side has finished is
#: given this long to arrive before the connection is closed.
TAIL_S = 120
#: Connections being carried for one daemon, and how many of them one source
#: may hold: a phone opens a socket and a handful of requests at once, and no
#: one address should be able to take every place a daemon has.
PER_HOST_MAX = 128
PER_SOURCE_HOST_MAX = 16
#: Connections of every kind from one source (a v6 source is its /64).
PER_ADDR_MAX = 128
#: Phones waiting for their daemon to send ACCEPT: across the relay, on one
#: daemon, and from one source. When the global table is full, the oldest call
#: of whichever daemon or source holds the most places makes way.
PARKED_MAX = 256
PARKED_PER_HOST = 32
PARKED_PER_SOURCE = 16
#: Connections that have not yet said what they are, at once: from everybody,
#: and from one source. Past either, the one that has been silent longest
#: makes way, so that a crowd of silent sockets cannot keep out a daemon
#: coming to fetch its caller.
FRESH_MAX = 512
FRESH_PER_SOURCE = 16
#: What a relay's own name may look like: `host:port`.
NAME_SHAPE = re.compile(rb"[A-Za-z0-9.\-\[\]:]{3,255}")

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


def source_key(addr: str) -> str:
    """What a source is counted under: a v4 address is itself, a v6 one its
    /64, since that much is one machine's to dial from."""
    try:
        ip = ipaddress.ip_address(addr.split("%")[0])
    except ValueError:
        return addr
    if ip.version == 6:
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return str(ip)


async def send(writer: asyncio.StreamWriter, data: bytes) -> None:
    """Write to a peer that may have stopped reading. A drain with no limit is
    a task held for as long as somebody else likes; and a socket with unsent
    bytes is not closed by closing it, so one that would not drain is cut."""
    writer.write(data)
    try:
        await asyncio.wait_for(writer.drain(), SEND_S)
    except asyncio.TimeoutError:
        writer.transport.abort()
        raise


async def shut(writer: asyncio.StreamWriter) -> None:
    """Close, and mean it.

    What is still waiting to be written gets up to TAIL_S to leave: the end
    of a download on a slow line, which a plain close would throw away the
    moment it gave up. Then the close gets SEND_S, and then the socket is
    cut, because one with unsent bytes outlives `close()` for as long as its
    peer declines to read them. Whatever counted this connection goes on
    counting it until this has returned.
    """
    transport = writer.transport
    try:
        loop = asyncio.get_running_loop()
        end = loop.time() + TAIL_S
        while loop.time() < end and not transport.is_closing() and transport.get_write_buffer_size():
            await asyncio.sleep(0.1)
        writer.close()
        # Shielded: giving up on the wait must not cancel what was waited
        # on, or the next one to wait for this writer is cancelled with it.
        await asyncio.wait_for(asyncio.shield(writer.wait_closed()), SEND_S)
    except Exception:
        pass
    finally:
        transport.abort()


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
    anything for `idle` seconds. Neither: a long download is one direction
    silent for as long as it takes, and that is not idleness."""
    loop = asyncio.get_running_loop()
    last = loop.time()

    async def pump(src: asyncio.StreamReader, dst: asyncio.StreamWriter) -> None:
        nonlocal last
        while True:
            clock = None
            try:
                if idle:
                    async with asyncio.timeout(idle) as clock:
                        data = await src.read(65536)
                else:
                    data = await src.read(65536)
            except TimeoutError:
                # Two things raise this. Our own clock running out, which is
                # idleness only if the other direction has been silent as
                # long. And the kernel giving up on a dead peer (ETIMEDOUT is
                # the same exception), which is the end of this pump: read
                # again and it raises again, at once, for ever.
                if clock is not None and clock.expired() and loop.time() - last < idle:
                    continue
                return
            if not data:
                return
            last = loop.time()
            dst.write(data)
            await dst.drain()
            last = loop.time()

    ways = [asyncio.create_task(pump(a_reader, b_writer)), asyncio.create_task(pump(b_reader, a_writer))]
    async def watch_progress() -> None:
        # A read timeout cannot wake pumps that are both waiting in drain().
        while True:
            remaining = idle - (loop.time() - last)
            if remaining <= 0:
                return
            await asyncio.sleep(remaining)

    if idle:
        ways.append(asyncio.create_task(watch_progress()))
    try:
        await asyncio.wait(ways, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in ways:
            t.cancel()
        await asyncio.gather(*ways, return_exceptions=True)


class _Evicted(Exception):
    pass


class Host:
    def __init__(self, fp: str, writer: asyncio.StreamWriter):
        self.fp = fp
        self.writer = writer
        self.open = 0
        #: How many of those each source holds.
        self.by_source: dict[str, int] = {}


class Relay:
    def __init__(self, allow: set[str] | None = None, idle: float = IDLE_S, name: str | None = None):
        self.allow = allow
        self.idle = idle
        #: The `host:port` daemons are told to dial. A proof names the relay
        #: it was made for, and with this set only one made for this relay is
        #: taken. None takes a proof for any name (a test, or a relay embedded
        #: in something else); the command line always sets it.
        self.name = name
        self.hosts: dict[str, Host] = {}
        #: Phones waiting for their daemon: id -> (future, done event, daemon
        #: fingerprint, caller source), oldest first.
        self.parked: dict[str, tuple[asyncio.Future, asyncio.Event, str, str]] = {}
        self.by_addr: dict[str, int] = {}
        #: Connections that have not said what they are, oldest first.
        self.fresh: dict[int, tuple[str, asyncio.BaseTransport]] = {}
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
        addr = source_key(peer[0]) if peer else "?"
        if self.by_addr.get(addr, 0) >= PER_ADDR_MAX:
            writer.transport.abort()
            return
        mine = [w for w, (k, _) in self.fresh.items() if k == addr]
        if len(mine) >= FRESH_PER_SOURCE:
            self.fresh.pop(mine[0])[1].abort()
        elif len(self.fresh) >= FRESH_MAX:
            self.fresh.pop(next(iter(self.fresh)))[1].abort()
        me = id(writer)
        self.fresh[me] = (addr, writer.transport)
        self.by_addr[addr] = self.by_addr.get(addr, 0) + 1
        # One deadline for saying what it is, however many lines that takes.
        deadline = asyncio.get_running_loop().time() + HELLO_S

        def known() -> None:
            self.fresh.pop(me, None)

        try:
            sock = writer.get_extra_info("socket")
            if sock is not None:
                # A peer that vanished without closing is found by the kernel
                # rather than held here for ever.
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            async with asyncio.timeout_at(deadline):
                head = await reader.readexactly(5)
                line = b""
                if head[0] != 0x16 and head == MAGIC[:5]:
                    line = head + await reader.readline()
            if head[0] == 0x16:
                await self._phone(head, reader, writer, addr, known, deadline)
            elif line.startswith(MAGIC):
                words = line[len(MAGIC):].split()
                if len(words) == 2 and words[0] == b"HOST":
                    await self._host(words[1], reader, writer, addr, known, deadline)
                elif len(words) == 2 and words[0] == b"ACCEPT":
                    await self._accept(words[1].decode("ascii", "replace"), reader, writer, known)
        except (asyncio.TimeoutError, asyncio.IncompleteReadError, ConnectionError, ValueError, OSError):
            pass
        finally:
            known()
            try:
                await shut(writer)
            finally:
                # Whatever became of the close, the count is given back.
                self.by_addr[addr] -= 1
                if not self.by_addr[addr]:
                    del self.by_addr[addr]

    # ── a daemon registering ────────────────────────────────────────────────
    async def _host(self, name: bytes, reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
                    addr: str, known, deadline: float) -> None:
        if not NAME_SHAPE.fullmatch(name):
            return
        if self.name is not None and name.decode().lower() != self.name.lower():
            await send(writer, b"ERR wrong_name\n")
            return
        nonce = secrets.token_hex(32).encode()
        await send(writer, b"NONCE " + nonce + b"\n")
        async with asyncio.timeout_at(deadline):
            words = (await reader.readline()).split()
        if len(words) != 3 or words[0] != b"PROOF":
            return
        try:
            der = base64.b64decode(words[1], validate=True)
            pub = x509.load_der_x509_certificate(der).public_key()
            if not isinstance(pub, ec.EllipticCurvePublicKey):
                return
            pub.verify(base64.b64decode(words[2], validate=True),
                       PROOF_CONTEXT + name.lower() + b":" + nonce, ec.ECDSA(hashes.SHA256()))
        except Exception:
            # Not a certificate, not a curve this library reads, not a
            # signature, not this key's: all the same answer, and none of
            # them a line in the log that a stranger can have at will.
            return
        fp = hashlib.sha256(der).hexdigest()
        if self.allow is not None and fp not in self.allow:
            await send(writer, b"ERR not_allowed\n")
            log.warning("refused daemon %s… from %s: not on the allow list", fp[:8], addr)
            return
        # The same daemon again is the same daemon after its network changed:
        # the new connection is the live one, and the old is let go.
        old = self.hosts.get(fp)
        if old is not None:
            old.writer.close()
        me = Host(fp, writer)
        self.hosts[fp] = me
        try:
            known()
            await send(writer, b"OK\n")
            log.info("daemon %s… registered from %s (%d here)", fp[:8], addr, len(self.hosts))
            while True:
                line = await asyncio.wait_for(reader.readline(), HOST_QUIET_S)
                if not line:
                    return
                if line.strip() == b"PING":
                    # A daemon that pings and never reads the answers is not
                    # one to keep a place for.
                    await send(writer, b"PONG\n")
        finally:
            if self.hosts.get(fp) is me:
                del self.hosts[fp]
                log.info("daemon %s… gone (%d here)", fp[:8], len(self.hosts))

    def _parked_for_host(self, fp: str) -> int:
        return sum(1 for _, _, hfp, _ in self.parked.values() if hfp == fp)

    def _parked_for_source(self, addr: str) -> int:
        return sum(1 for _, _, _, src in self.parked.values() if src == addr)

    def _evict_busiest_parked(self) -> None:
        if not self.parked:
            return
        by_host: dict[str, int] = {}
        by_source: dict[str, int] = {}
        for _, _, hfp, src in self.parked.values():
            by_host[hfp] = by_host.get(hfp, 0) + 1
            by_source[src] = by_source.get(src, 0) + 1
        top_host = max(by_host, key=by_host.__getitem__)
        top_source = max(by_source, key=by_source.__getitem__)
        choose_host = by_host[top_host] >= by_source[top_source]
        for old_cid, (fetched, _, hfp, src) in self.parked.items():
            if (hfp == top_host) if choose_host else (src == top_source):
                self.parked.pop(old_cid, None)
                if not fetched.done():
                    fetched.set_exception(_Evicted())
                return

    # ── a phone calling ─────────────────────────────────────────────────────
    async def _phone(self, head: bytes, reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
                     addr: str, known, deadline: float) -> None:
        size = int.from_bytes(head[3:5], "big")
        if not 4 <= size <= 16384:
            return
        async with asyncio.timeout_at(deadline):
            hello = await reader.readexactly(size)
        host = self.hosts.get(pin_of(server_name(hello)) or "")
        if host is None or host.open >= PER_HOST_MAX \
                or host.by_source.get(addr, 0) >= PER_SOURCE_HOST_MAX \
                or self._parked_for_host(host.fp) >= PARKED_PER_HOST \
                or self._parked_for_source(addr) >= PARKED_PER_SOURCE:
            await send(writer, ALERT_UNKNOWN_NAME)
            return
        while len(self.parked) >= PARKED_MAX:
            self._evict_busiest_parked()
        known()
        cid = secrets.token_hex(16)
        fetched: asyncio.Future = asyncio.get_running_loop().create_future()
        fetched.add_done_callback(lambda f: None if f.cancelled() else f.exception())
        done = asyncio.Event()
        self.parked[cid] = (fetched, done, host.fp, addr)
        host.open += 1
        host.by_source[addr] = host.by_source.get(addr, 0) + 1
        d_writer = None
        try:
            try:
                # The source goes along, so that the door can tell one crowd
                # at the relay from another (it sees them all at loopback).
                await send(host.writer, b"CONN " + cid.encode() + b" " + addr.encode() + b"\n")
            except (asyncio.TimeoutError, ConnectionError, OSError):
                # Its control channel is not being read. That daemon is not
                # here in any sense a phone could use: cut it and forget it
                # now, rather than park more phones on it until it times out.
                host.writer.transport.abort()
                if self.hosts.get(host.fp) is host:
                    del self.hosts[host.fp]
                raise
            d_reader, d_writer = await asyncio.wait_for(fetched, HELLO_S)
            await send(d_writer, head + hello)
            await splice(reader, writer, d_reader, d_writer, self.idle)
        except _Evicted:
            await send(writer, ALERT_UNKNOWN_NAME)
        finally:
            self.parked.pop(cid, None)
            # Whatever happened, the daemon's side is let go of first: it only
            # ever waits on this, and has no reason to wait for the phone's
            # socket to finish closing.
            done.set()
            try:
                # The phone's socket is really gone before its place is given up.
                await shut(writer)
            finally:
                host.open -= 1
                host.by_source[addr] -= 1
                if not host.by_source[addr]:
                    del host.by_source[addr]

    async def _accept(self, cid: str, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, known) -> None:
        parked = self.parked.pop(cid, None)
        if parked is None or parked[0].done():
            return
        known()
        fetched, done, _, _ = parked
        # The phone's side does the carrying; this side only has to keep its
        # socket open until that is over.
        fetched.set_result((reader, writer))
        await done.wait()


async def main() -> None:
    ap = argparse.ArgumentParser(description="A blind relay for Divan's link door.")
    ap.add_argument("--host", default=None, help="address to listen on (default: every interface)")
    ap.add_argument("--port", type=int, default=None, help="default: the port in --name")
    ap.add_argument("--name", required=True, metavar="HOST:PORT",
                    help="the address daemons are told to dial (`link_relay` in their config.toml); "
                         "a daemon's proof names it, and one made for another relay is refused")
    ap.add_argument("--allow", nargs="+", metavar="FINGERPRINT",
                    help="only these daemons may register (the `fp` in `divan pair --link`)")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    if not NAME_SHAPE.fullmatch(args.name.encode()) or not args.name.rpartition(":")[2].isdigit():
        ap.error("--name must be host:port")
    allow = None
    if args.allow is not None:
        allow = {a.lower() for a in args.allow}
        if any(not re.fullmatch(r"[0-9a-f]{64}", a) for a in allow):
            ap.error("--allow takes fingerprints: 64 hex characters each")
    relay = Relay(allow, name=args.name)
    await relay.start(args.host, args.port or int(args.name.rpartition(":")[2]))
    log.info("relay %s on port %d, %s", args.name, relay.port,
             f"{len(allow)} daemon(s) allowed" if allow else "open to any daemon")
    await asyncio.Event().wait()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
