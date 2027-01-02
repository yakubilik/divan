"""The link door: a way in that does not need a tailnet.

Everything else this daemon serves is plain `ws://` and `http://`, and leans on
the tailnet twice: WireGuard keeps the hop secret, and only a tailnet member can
reach the port at all. A phone on the same Wi-Fi without Tailscale gets neither,
and a phone anywhere else gets nothing.

This door leans on nobody. It is TLS 1.3 with both ends checking the other
against what they exchanged when they paired:

- The daemon holds one identity, a key and a self-signed certificate. The
  certificate's sha256 is in the pairing link, so the phone knows exactly which
  certificate to expect and refuses any other. No name, no authority, no date
  is consulted: the pin is the whole check, and it was carried by a QR code
  somebody held a phone up to.
- The phone makes a key of its own (one that never leaves the phone) and sends
  the public half when it pairs. The daemon signs a certificate for it with its
  identity, and from then on only a connection presenting a certificate this
  identity signed, for a device that is still on the list, is let through.

Behind the door is the daemon itself, on loopback: the bytes of a connection
that passed are handed to the ordinary port unread, so the WebSocket, uploads
and files all work as they do on a tailnet, and the device token is still asked
for by every one of them. A connection that did not pass never reaches that
port. What a stranger can touch is the TLS handshake and one bounded line.

Pairing through this door does not put a lasting secret in the QR code. The
link carries a code that works once and for ten minutes; the device token is
made when the code is spent and travels back inside the pinned connection.

Off unless `link = true` in config.toml.
"""
from __future__ import annotations

import asyncio
import base64
import datetime
import hashlib
import json
import logging
import os
import re
import secrets
import socket
import ssl
import sys
import time
from pathlib import Path
from urllib.parse import urlencode

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from . import config as config_mod
from .config import Config, Device
from .errors import Err
from .security import Told

log = logging.getLogger("rac.link")

#: How long a pairing code is good for. Long enough to walk to the phone and
#: scan; short enough that a photograph of the screen is worth nothing by the
#: time anybody looks at it.
PAIR_TTL_S = 600
#: A pairing request is one line of JSON: a code and a 65-byte key, base64.
#: Anything longer is not a pairing request.
PAIR_LINE_MAX = 4096
#: How long a connection that has shown no certificate gets to say its line.
PAIR_WAIT_S = 10
#: Connections that have proved nothing yet, at once: accepted, and either
#: still in the TLS handshake or at the pairing line. Counted from the accept,
#: before any handshake, because each one is a file descriptor of the daemon's:
#: a stranger who opens sockets and says nothing must run out of these, not of
#: those.
STRANGERS_MAX = 48
#: ...and from one address.
STRANGERS_PER_ADDR = 6
#: ...and from loopback, which is where every caller a relay brings arrives
#: from. More than one address gets, because it is many phones; fewer than
#: all, so that a crowd at the relay cannot take the places of a phone that
#: dialled this computer directly.
STRANGERS_LOCAL = 24
#: How long a connection that ends without having proved anything is given to
#: close politely. A TLS close waits for the other side's goodbye, thirty
#: seconds by default, and a stranger who never says it would hold a socket
#: that nothing here was counting any more.
GOODBYE_S = 2
#: ...and the most a paired phone's connection is given to take what is still
#: on its way once the daemon has finished: the tail of a download on a slow
#: line. It stays counted as that device's for as long. Waited for before the
#: close is begun, because asyncio's TLS close throws away whatever has not
#: left thirty seconds after it starts.
PIPE_GOODBYE_S = 120
#: What a pairing code looks like. Anything else is not looked up.
CODE_SHAPE = re.compile(r"[A-Za-z0-9_-]{16,128}")
#: Open connections for one device. A phone holds one socket and a handful of
#: requests; this is room for that many times over and a wall for a loop.
PER_DEVICE_MAX = 64

_YEARS = datetime.timedelta(days=365 * 30)


def link_dir() -> Path:
    # Read at call time: the tests point DIVAN_HOME somewhere else before the
    # import, and a second daemon on one machine has a home of its own.
    return config_mod.CONFIG_DIR / "link"


def fingerprint(der: bytes) -> str:
    return hashlib.sha256(der).hexdigest()


def read_point(point: bytes) -> ec.EllipticCurvePublicKey:
    """A phone's public key as its keychain hands it over: the uncompressed
    P-256 point, 65 bytes. Anything else raises ValueError — the identity
    vouches for one curve, and a key it cannot read is not one it signs."""
    if len(point) != 65 or point[0] != 4:
        raise ValueError("not an uncompressed P-256 point")
    return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), point)


def _write_private(path: Path, data: bytes) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)


class Identity:
    """This daemon's key and certificate: what a phone pins, and what signs a
    phone's certificate in turn."""

    def __init__(self, key: ec.EllipticCurvePrivateKey, cert: x509.Certificate, path: Path):
        self.key = key
        self.cert = cert
        self.path = path
        self.der = cert.public_bytes(serialization.Encoding.DER)
        self.fp = fingerprint(self.der)

    @classmethod
    def load(cls) -> "Identity":
        """The identity on disk, made on first use.

        `divan pair --link` and the daemon can both be the first to ask, in two
        processes, and two identities would mean a QR code that pins one while
        the door presents the other. So the file is put in place with a link,
        which fails if somebody was faster, and whoever lost reads the winner's.
        """
        path = link_dir() / "identity.pem"
        if not path.exists():
            key = ec.generate_private_key(ec.SECP256R1())
            name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "divan")])
            now = datetime.datetime.now(datetime.timezone.utc)
            cert = (
                x509.CertificateBuilder()
                .subject_name(name).issuer_name(name)
                .public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - datetime.timedelta(days=1))
                .not_valid_after(now + _YEARS)
                .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
                .add_extension(x509.KeyUsage(
                    digital_signature=True, key_cert_sign=True, content_commitment=False,
                    key_encipherment=False, data_encipherment=False, key_agreement=False,
                    crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
                .sign(key, hashes.SHA256())
            )
            pem = key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption()) + cert.public_bytes(serialization.Encoding.PEM)
            tmp = path.with_name(f"identity.{os.getpid()}.{secrets.token_hex(4)}.tmp")
            _write_private(tmp, pem)
            try:
                os.link(tmp, path)
            except FileExistsError:
                pass
            finally:
                tmp.unlink(missing_ok=True)
        pem = path.read_bytes()
        key = serialization.load_pem_private_key(pem, password=None)
        cert = x509.load_pem_x509_certificate(pem)
        if not isinstance(key, ec.EllipticCurvePrivateKey):
            raise ValueError(f"{path} does not hold an EC key")
        return cls(key, cert, path)

    def sign_device(self, pub: ec.EllipticCurvePublicKey, device_id: str) -> bytes:
        """A certificate for a phone's public key (see `read_point`), as DER."""
        now = datetime.datetime.now(datetime.timezone.utc)
        cert = (
            x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, device_id)]))
            .issuer_name(self.cert.subject)
            .public_key(pub)
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + _YEARS)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(
                digital_signature=True, key_cert_sign=False, content_commitment=False,
                key_encipherment=False, data_encipherment=False, key_agreement=False,
                crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False)
            .sign(self.key, hashes.SHA256())
        )
        return cert.public_bytes(serialization.Encoding.DER)

    def server_context(self) -> ssl.SSLContext:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_3
        ctx.load_cert_chain(str(self.path))
        ctx.load_verify_locations(cadata=self.cert.public_bytes(serialization.Encoding.PEM).decode())
        # Optional, not required: a phone that is pairing has no certificate
        # yet. One that shows none is offered the pairing line and nothing
        # else; one that shows a certificate this identity did not sign fails
        # the handshake here, before any of our code runs.
        ctx.verify_mode = ssl.CERT_OPTIONAL
        # No resumption. A resumed session would carry the certificate of the
        # handshake it resumes, and a device removed since must not ride it.
        ctx.num_tickets = 0
        return ctx


# ── pairing codes ────────────────────────────────────────────────────────────
# Minted by `divan pair --link` in one process and spent by the door in another,
# so they live on disk: one file per code, named by the code's hash. Only the
# hash is kept; a code read off this disk is no more use than a token's hash.
#
# One file each, rather than one list, because spending has to happen exactly
# once and the two processes share no lock. Removing a file does: of any number
# of callers, the filesystem lets one succeed. A list rewritten by both lost
# codes that had just been minted and, worse, brought back ones just spent.

def _pending_dir() -> Path:
    return link_dir() / "pending"


def mint_code(name: str, ttl: float = PAIR_TTL_S, *, by: str | None = None) -> str:
    """A pairing code for a device to be called `name`: good once, for `ttl`."""
    code = secrets.token_urlsafe(24)
    folder = _pending_dir()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    now = time.time()
    for old in folder.glob("*.json"):
        # Codes nobody came for. Swept here, where a person is waiting anyway.
        try:
            if json.loads(old.read_text()).get("exp", 0) <= now:
                old.unlink(missing_ok=True)
        except (OSError, ValueError, AttributeError):
            old.unlink(missing_ok=True)
    path = folder / f"{hashlib.sha256(code.encode()).hexdigest()}.json"
    # Whole or not there: another `pair --link` sweeping at this moment must
    # not find the file empty and take it for rubbish.
    tmp = folder / f"{path.stem}.{os.getpid()}.tmp"
    payload = {"name": name, "exp": now + ttl, **({"by": by} if by else {})}
    _write_private(tmp, json.dumps(payload).encode())
    tmp.replace(path)
    return code


def drop_codes(*, by: str | None = None) -> int:
    """Remove unused pairing codes: all of them, or those minted by `by`."""
    folder = _pending_dir()
    if not folder.is_dir():
        return 0
    now = time.time()
    gone = 0
    for old in folder.glob("*.json"):
        drop = by is None
        if not drop:
            try:
                entry = json.loads(old.read_text())
                drop = not isinstance(entry, dict) or entry.get("exp", 0) <= now or entry.get("by") == by
            except (OSError, ValueError):
                drop = True
        if drop:
            try:
                old.unlink()
                gone += 1
            except FileNotFoundError:
                pass
            except OSError:
                pass
    return gone


def take_code(code: str, *, active_devices=None) -> str | None:
    """Spend a code. The device's name if it was good, and it is gone either
    way: a second phone with the same photograph gets None."""
    path = _pending_dir() / f"{hashlib.sha256(code.encode()).hexdigest()}.json"
    try:
        entry = json.loads(path.read_text())
    except (OSError, ValueError):
        entry = None
    try:
        path.unlink()
    except OSError:
        # Never there, or somebody spent it between the read and here.
        return None
    if not isinstance(entry, dict) or not isinstance(entry.get("exp"), (int, float)) \
            or entry["exp"] <= time.time():
        return None
    by = entry.get("by")
    if by and active_devices is not None and str(by) not in active_devices:
        return None
    return str(entry.get("name") or "iPhone")


def pair_link(fp: str, code: str, addrs: list[str], name: str, relay: str = "", tunnel: str = "") -> str:
    """What `divan pair --link` prints and the QR code holds.

    Its own path, `link`, so that an app from before this door says it does
    not recognise the code instead of pairing with half of one. `relay` and
    `tunnel` are where the phone finds this computer when none of `addrs`
    answers: a relay of your own, or the name a tunnel gave it.
    """
    q = [("v", "2"), ("fp", fp), ("code", code), ("name", name), *(("a", a) for a in addrs)]
    if relay:
        q.append(("r", relay))
    if tunnel:
        q.append(("w", tunnel))
    return "divan://link?" + urlencode(q)


def pairing_route(cfg: Config, tunnel_up: bool = True) -> tuple[list[str], str, str]:
    """Where a phone would find this door: its addresses, the relay and the
    tunnel the link names. Err `link_off` when the door is off, and
    `link_unreachable` when none of the three is there (no network yet, and
    neither a relay nor a tunnel), since a code with no way to it pairs nobody.
    Not `tunnel_up` is a tunnel whose carrier did not open: a name that leads
    nowhere is left out, and does not count as a way."""
    if not cfg.link:
        raise Err("link_off", "The link door is off. Set `link = true` in "
                  f"{config_mod.CONFIG_PATH} and restart the daemon, then pair again.")
    port = cfg.resolve_link_port()
    addrs = [f"{ip}:{port}" for ip in dict.fromkeys([config_mod.lan_ip(), config_mod.tailscale_ip()]) if ip]
    relay = cfg.link_relay if parse_relay(cfg.link_relay) else ""
    tunnel = (parse_tunnel(cfg.link_tunnel) or "") if tunnel_up else ""
    if not addrs and not relay and not tunnel:
        raise Err("link_unreachable", "No address a phone could reach this computer on (no network?).")
    return addrs, relay, tunnel


def phone_pairing(cfg: Config, name: str, tunnel_up: bool = True,
                  *, by: str | None = None) -> tuple[str, list[str]]:
    """A new pairing link for a device to be called `name`, and the addresses
    in it: what `divan pair --link` prints and the panel's QR code holds
    (`pair.phone`). Every call mints a code of its own, good once for
    PAIR_TTL_S; `mint_code` sweeps the expired ones, so a panel asking again
    every few minutes keeps a handful of files, not a pile."""
    addrs, relay, tunnel = pairing_route(cfg, tunnel_up)
    return pair_link(Identity.load().fp, mint_code(name, by=by), addrs, cfg.host_name, relay, tunnel), addrs


def qr_svg(text: str) -> str:
    """`text` as a QR code in SVG, dark on its own white ground: a camera
    reads dark on light, whichever theme the page around it is in."""
    import qrcode
    import qrcode.image.svg
    img = qrcode.make(text, image_factory=qrcode.image.svg.SvgPathFillImage, border=2)
    return img.to_string(encoding="unicode")


async def splice(a_reader: asyncio.StreamReader, a_writer: asyncio.StreamWriter,
                 b_reader: asyncio.StreamReader, b_writer: asyncio.StreamWriter,
                 idle: float | None = None) -> None:
    """Carry bytes both ways until either side closes, or neither has said
    anything for `idle` seconds. Either side closing ends both: a half-open
    pipe would hold a socket on the daemon for a phone that has already gone.
    Neither, for idleness: a long download is one direction silent for as
    long as it takes."""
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
    try:
        await asyncio.wait(ways, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in ways:
            t.cancel()
        await asyncio.gather(*ways, return_exceptions=True)


async def finish(writer: asyncio.StreamWriter, raw: asyncio.BaseTransport | None = None,
                 tail: float = 0, goodbye: float = GOODBYE_S) -> None:
    """End a connection that has done its work, and be sure it has ended.

    What is still waiting to be written is given up to `tail` seconds to
    leave: the end of a download on a slow line. Then the close, which for TLS
    waits on the other side's goodbye, gets `goodbye` seconds, and then the
    socket is cut whether or not anybody answered. Cut, too, if the task doing
    this is cancelled. `raw` is the socket under a TLS writer; closing is not
    done until that is gone.
    """
    transports = [t for t in (writer.transport, raw) if t is not None]
    try:
        if tail:
            loop = asyncio.get_running_loop()
            end = loop.time() + tail
            while loop.time() < end and not any(t.is_closing() for t in transports) \
                    and any(t.get_write_buffer_size() for t in transports):
                await asyncio.sleep(0.1)
        writer.close()
        # Shielded: giving up on the wait must not cancel what was waited on.
        await asyncio.wait_for(asyncio.shield(writer.wait_closed()), goodbye)
    except Exception:
        pass
    finally:
        for t in transports:
            t.abort()


# ── the door ─────────────────────────────────────────────────────────────────

class Door:
    """The listener. `upstream` is the daemon's own port on loopback."""

    def __init__(self, cfg: Config, identity: Identity, upstream: tuple[str, int],
                 on_paired=None):
        self.cfg = cfg
        self.identity = identity
        self.upstream = upstream
        #: Called with the new Device once a phone has paired here, so that the
        #: phones already paired can be told. Whether that was them is theirs
        #: to judge; that it happened is not something to learn later.
        self.on_paired = on_paired
        self._servers: list[asyncio.Server] = []
        self._context = identity.server_context()
        self._strangers = 0
        self._strangers_at: dict[str, int] = {}
        #: The strangers themselves, oldest first, so that the one who has
        #: been silent longest can be shown out when the room is full.
        self._waiting: dict[int, tuple[str, bool, asyncio.BaseTransport]] = {}
        #: Loopback gets the wider limit, STRANGERS_LOCAL: a relay's callers
        #: all arrive from there. A test turns this off to meet the narrow one.
        self.trust_loopback = True
        self._open: dict[str, int] = {}
        self._pipes: dict[str, dict[int, list]] = {}
        self._watch_task: asyncio.Task | None = None
        self._told = Told()
        #: Callers a relay client is bringing in: the local port its connection
        #: will arrive from -> the source the relay saw. They all come from
        #: loopback, and without this one crowd at the relay could spend every
        #: place loopback has.
        self._claims: dict[int, str] = {}

    def claim(self, port: int, source: str) -> None:
        """The next connection from this loopback port is `source`'s, as far
        as counting strangers goes."""
        if len(self._claims) > 4096:
            self._claims.clear()
        self._claims[port] = source[:64]

    async def start(self, host: str | None, port: int) -> None:
        # Plain TCP, and TLS begun by hand in `_serve`: asyncio's own TLS
        # server holds every half-open handshake itself, uncounted, until its
        # timeout, and a few hundred silent sockets were enough to leave the
        # whole daemon without a file descriptor to open its database with.
        self._servers.append(await asyncio.start_server(self._serve, host, port))
        if self._watch_task is None:
            self._watch_task = asyncio.create_task(self._revocation_watch())

    @property
    def ports(self) -> list[int]:
        return sorted({s.getsockname()[1] for srv in self._servers for s in srv.sockets})

    async def close(self) -> None:
        if self._watch_task is not None:
            self._watch_task.cancel()
            self._watch_task = None
        for srv in self._servers:
            srv.close()
        self._servers = []

    def close_revoked(self) -> int:
        """Cut open pipes belonging to devices that are no longer paired."""
        if not self._pipes:
            return 0
        self.cfg.reload_devices()
        gone = 0
        for did in list(self._pipes):
            if did in self.cfg.devices:
                continue
            for pipe in list(self._pipes.pop(did, {}).values()):
                writer, raw, up_writer, _ = pipe
                pipe[3] = True
                if up_writer is not None:
                    up_writer.close()
                writer.close()
                raw.abort()
                gone += 1
        return gone

    async def _revocation_watch(self) -> None:
        while True:
            await asyncio.sleep(1.0)
            try:
                self.close_revoked()
            except Exception:
                pass

    def _device_for(self, der: bytes) -> Device | None:
        fp = fingerprint(der)

        def find() -> Device | None:
            for d in self.cfg.devices.values():
                if d.link_fp and secrets.compare_digest(d.link_fp, fp):
                    return d
            return None

        # The certificate is good for thirty years; the device list is what
        # says whether it is good today. Re-read on a miss, like a token: a
        # `revoke` from the CLI is in the file before it is in this process.
        self.cfg.reload_devices()
        return find()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        peer = writer.get_extra_info("peername")
        addr = peer[0] if peer else "?"
        local = self.trust_loopback and (addr.startswith("127.") or addr == "::1")
        claimed = self._claims.pop(peer[1], None) if local and peer else None
        if claimed is not None:
            # Brought by the relay: counted as the source the relay saw.
            key, limit = f"relay:{claimed}", STRANGERS_PER_ADDR
        elif local:
            key, limit = "local", STRANGERS_LOCAL
        else:
            # One household, one count: a v6 host has a /64 of addresses to dial from.
            key, limit = self.cfg.tunnel_key(addr), STRANGERS_PER_ADDR
        from_local = sum(1 for _, g, _ in self._waiting.values() if g) if local else 0

        def show_out(which) -> bool:
            oldest = next((w for w, (k, g, _) in self._waiting.items() if which(k, g)), None)
            if oldest is None:
                return False
            self._waiting.pop(oldest)[2].abort()
            return True

        # Full: for this source, for loopback as a whole, or for everybody. The
        # newcomer may be a paired phone, which is a stranger too until its
        # handshake ends, so it is let in and whoever has proved nothing for
        # longest is shown out, from the same crowd that is full, so that a
        # crowd spends only its own places.
        if self._strangers_at.get(key, 0) >= limit:
            if not show_out(lambda k, g: k == key):
                writer.transport.abort()
                return
        elif local and from_local >= STRANGERS_LOCAL:
            show_out(lambda k, g: g)
        elif self._strangers >= STRANGERS_MAX:
            show_out(lambda k, g: True)
        me = id(writer)
        # The socket itself. Kept because it is what has to be shut in the end,
        # whatever became of the TLS on top of it.
        raw = writer.transport
        self._waiting[me] = (key, local, raw)
        self._strangers += 1
        self._strangers_at[key] = self._strangers_at.get(key, 0) + 1
        counted = True
        tls_up = False

        def uncount() -> None:
            nonlocal counted
            if not counted:
                return
            counted = False
            self._waiting.pop(me, None)
            self._strangers -= 1
            self._strangers_at[key] -= 1
            if not self._strangers_at[key]:
                del self._strangers_at[key]

        try:
            sock = writer.get_extra_info("socket")
            if sock is not None:
                # A phone that drove out of range mid-upload says nothing, ever.
                # The kernel asks after it, so its place does not stay taken.
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            try:
                # No `ssl_shutdown_timeout` here: Python 3.11 does not have it,
                # and on a paired phone's pipe it would cut a slow download
                # short. A stranger's goodbye is bounded in the `finally`.
                await writer.start_tls(self._context, ssl_handshake_timeout=PAIR_WAIT_S)
            except AttributeError:
                # Gone in the instant the handshake ended. asyncio then has no
                # TLS transport to hand back, stores None in the writer and
                # trips over it, here and again in the writer's destructor.
                # Give the writer its dead socket back to look at.
                if writer.transport is not None:
                    raise
                writer._transport = raw
                return
            tls_up = True
            tls = writer.get_extra_info("ssl_object")
            der = tls.getpeercert(binary_form=True) if tls is not None else None
            if der is None:
                await self._pair(reader, writer, addr, key)
                return
            dev = self._device_for(der)
            if dev is None:
                self._told(f"unpaired:{key}", "link: %s showed the certificate of a device that is not paired", addr)
                return
            uncount()
            await self._pipe(reader, writer, dev, raw)
        except (ConnectionError, ssl.SSLError, asyncio.IncompleteReadError, asyncio.TimeoutError, OSError):
            pass
        except Exception:
            # Nothing a stranger sends may end up as a traceback asyncio prints
            # for a callback nobody was watching, or as a line per connection.
            self._told(f"error:{key}", "link: connection from %s failed: %r", addr, sys.exc_info()[1])
        finally:
            if counted:
                # Still a stranger: it stays counted until its socket is
                # really gone. One that got as far as TLS may have an answer
                # on its way and is given a moment for it to leave; one that
                # never finished the handshake has nothing coming.
                try:
                    if tls_up:
                        await finish(writer, raw, tail=GOODBYE_S)
                finally:
                    raw.abort()
                    uncount()
            else:
                # Already ended by `_pipe`, unless it turned the device away
                # for having too many open: then this is where it ends.
                await finish(writer, raw)

    async def _pair(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
                    addr: str, key: str) -> None:
        try:
            line = await asyncio.wait_for(reader.readline(), PAIR_WAIT_S)
            if len(line) > PAIR_LINE_MAX:
                return
            ask = json.loads(line)
            code, point = str(ask["code"]), base64.b64decode(str(ask["pub"]), validate=True)
        except (asyncio.TimeoutError, ValueError, KeyError, TypeError):
            # Too slow, too long, or not the one line this side of the door
            # understands. Nothing is said back: there is nobody to tell.
            return
        try:
            pub = read_point(point)
        except ValueError:
            # Before the code is looked at: a key this identity cannot sign
            # should not cost the person their one code.
            await self._say(writer, {"ok": False, "error": "bad_key"})
            return
        if reader.at_eof():
            # Said its line and left. Nobody is there to take a token, so the
            # code is not spent on them.
            return
        self.cfg.reload_devices()
        name = take_code(code, active_devices=self.cfg.devices) if CODE_SHAPE.fullmatch(code) else None
        if name is None:
            self._told(f"code:{key}", "link: %s tried a pairing code that is unknown, spent or expired", addr)
            await self._say(writer, {"ok": False, "error": "bad_code"})
            return
        had = set(self.cfg.devices)
        dev = None
        try:
            dev, token = self.cfg.add_device(name)
            cert = self.identity.sign_device(pub, dev.id)
            dev.link_fp = fingerprint(cert)
            self.cfg.save()
            await self._say(writer, {
                "ok": True, "device_id": dev.id, "token": token,
                "cert": base64.b64encode(cert).decode(),
                "name": self.cfg.host_name, "port": self.cfg.port})
            if writer.transport is None or writer.transport.is_closing():
                raise ConnectionError("gone before the answer")
        except Exception as exc:
            # The phone never got its token, or the device could not be written
            # down: either way this device is nobody's. The code is spent;
            # pairing again takes a new one.
            # Only what this pairing made. The save below folds in whatever
            # `divan pair` wrote meanwhile: those devices are somebody else's
            # and stay. `add_device` wrote its device to the file and holds it
            # as one on disk, so dropping it here takes it off the file too.
            # When `add_device` itself failed there is no `dev` to name, so it
            # is any that is neither from before nor on disk (there should be
            # none: it holds its device only once the file has it).
            mine = [dev.id] if dev is not None else [
                d for d in self.cfg.devices
                if d not in had and d not in getattr(self.cfg, "_disk_ids", ())]
            for made in mine:
                self.cfg.devices.pop(made, None)
            try:
                self.cfg.save()
            except OSError:
                pass
            log.warning("link: pairing from %s was not completed (%r); nothing was paired", addr, exc)
            try:
                # If it is still there to hear it: the code is gone, and why.
                await self._say(writer, {"ok": False, "error": "failed"})
            except Exception:
                pass
            return
        log.warning("link: paired device %s (%s) from %s", dev.name, dev.id, addr)
        if self.on_paired is not None:
            self.on_paired(dev)

    @staticmethod
    async def _say(writer: asyncio.StreamWriter, answer: dict) -> None:
        writer.write(json.dumps(answer, separators=(",", ":")).encode() + b"\n")
        await writer.drain()

    async def _pipe(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, dev: Device,
                    raw: asyncio.BaseTransport) -> None:
        if self._open.get(dev.id, 0) >= PER_DEVICE_MAX:
            log.warning("link: device %s (%s) has %d connections open; refusing another",
                        dev.name, dev.id, PER_DEVICE_MAX)
            return
        self._open[dev.id] = self._open.get(dev.id, 0) + 1
        up_writer = None
        pipe = [writer, raw, None, False]
        key = id(pipe)
        active = self._pipes.setdefault(dev.id, {})
        active[key] = pipe
        try:
            up_reader, up_writer = await asyncio.open_connection(*self.upstream)
            pipe[2] = up_writer
            self.cfg.reload_devices()
            if dev.id not in self.cfg.devices:
                pipe[3] = True
                raw.abort()
                return
            await splice(reader, writer, up_reader, up_writer)
        except asyncio.CancelledError:
            # The daemon is stopping. A phone that is slow to take the rest
            # must not hold its exit for two minutes: cut, and the ending
            # below finds nothing left to wait for.
            raw.abort()
            raise
        finally:
            held = self._pipes.get(dev.id)
            if held is not None:
                held.pop(key, None)
                if not held:
                    self._pipes.pop(dev.id, None)
            if up_writer is not None:
                up_writer.close()
            # Ended here, while it still counts as this device's: a device
            # that never takes its bytes or never says goodbye must not be
            # able to pile such sockets up beyond its limit.
            try:
                await finish(writer, raw, tail=0 if pipe[3] else PIPE_GOODBYE_S)
            finally:
                self._open[dev.id] -= 1
                if not self._open[dev.id]:
                    del self._open[dev.id]


# ── the relay (relay/divan_relay.py) ─────────────────────────────────────────
# The door only helps a phone that can dial this computer. Away from home it
# cannot: the computer is behind a router. A relay is a program somewhere both
# can dial out to, which joins the two connections and nothing more. The phone
# still opens TLS to *this door*, through it, pinned exactly as before; the
# relay holds no key and carries bytes it cannot read.

RELAY_MAGIC = b"DIVAN-RELAY/1 "
RELAY_PROOF_CONTEXT = b"divan-relay-host-v1:"
#: How often the registration says it is still here, and how long it waits to
#: hear anything back before it decides the relay is gone and dials again.
RELAY_PING_S = 25
RELAY_QUIET_S = 60
#: Phones being carried at once; the door has its own, smaller, per device.
RELAY_CARRY_MAX = 128
#: A carried connection with no byte either way for this long is let go. The
#: relay drops it at the same age; this is for a relay that died without a word.
RELAY_IDLE_S = 600


def relay_name(fp: str) -> str:
    """The server name a phone puts in its TLS handshake to be routed here:
    the pin, in two labels because one holds 63 characters and it is 64."""
    return f"{fp[:32]}.{fp[32:]}.divan-link"


def parse_relay(text: str) -> tuple[str, int] | None:
    """`host:port` from config.toml, or None for anything else."""
    if not isinstance(text, str):
        return None
    host, _, port = text.strip().rpartition(":")
    if not host or not port.isdigit() or not 0 < int(port) < 65536:
        return None
    return host.strip("[]"), int(port)


class RelayClient:
    """Keeps this daemon registered at a relay, and fetches each phone that
    calls there into the door."""

    def __init__(self, identity: Identity, relay: tuple[str, int], door_port: int, name: str = "",
                 door: "Door | None" = None):
        self.identity = identity
        self.relay = relay
        self.door_port = door_port
        #: The door on this machine, to be told whose caller is coming.
        self.door = door
        self._since = 0.0
        #: The relay as config.toml names it. It goes into what is signed, so
        #: that this daemon's proof is good at the relay it dialled and at no
        #: other: a relay could otherwise pass a second relay's nonce along and
        #: register there in this daemon's place.
        self.name = (name or f"{relay[0]}:{relay[1]}").strip().lower().encode()
        self.registered = asyncio.Event()
        self._carrying: set[asyncio.Task] = set()

    async def run(self) -> None:
        wait = 1.0
        while True:
            try:
                await self._session()
            except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError, ValueError) as exc:
                log.warning("link: relay %s:%d: %s", *self.relay, str(exc) or type(exc).__name__)
            finally:
                # A registration that held for a minute was a working relay:
                # the next dial is prompt again. One that was dropped at once
                # (another machine with the same identity, a relay that says
                # yes and hangs up) is not hammered every second for it.
                if self.registered.is_set() and time.monotonic() - self._since >= 60:
                    wait = 1.0
                self.registered.clear()
            # A relay that is down is asked again, a little later each time and
            # never less often than every half minute.
            await asyncio.sleep(wait)
            wait = min(wait * 2, 30.0)

    async def _session(self) -> None:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(*self.relay), 10)
        try:
            writer.write(RELAY_MAGIC + b"HOST " + self.name + b"\n")
            await writer.drain()
            words = (await asyncio.wait_for(reader.readline(), 10)).split()
            # Signed only if it is what a nonce looks like: this key also signs
            # certificates, and it does not sign whatever a relay hands it.
            if len(words) != 2 or words[0] != b"NONCE" or len(words[1]) != 64 \
                    or any(c not in b"0123456789abcdef" for c in words[1]):
                raise ValueError("not a relay")
            sig = self.identity.key.sign(RELAY_PROOF_CONTEXT + self.name + b":" + words[1],
                                         ec.ECDSA(hashes.SHA256()))
            writer.write(b"PROOF " + base64.b64encode(self.identity.der) + b" " + base64.b64encode(sig) + b"\n")
            await writer.drain()
            answer = (await asyncio.wait_for(reader.readline(), 10)).strip()
            if answer != b"OK":
                raise ValueError(f"refused: {answer.decode('ascii', 'replace') or 'closed'}")
            log.info("link: registered at relay %s:%d", *self.relay)
            self._since = time.monotonic()
            self.registered.set()
            pinger = asyncio.create_task(self._ping(writer))
            try:
                while True:
                    line = await asyncio.wait_for(reader.readline(), RELAY_QUIET_S)
                    if not line:
                        raise ConnectionError("relay closed the connection")
                    words = line.split()
                    if len(words) in (2, 3) and words[0] == b"CONN" and len(self._carrying) < RELAY_CARRY_MAX:
                        source = words[2].decode("ascii", "replace") if len(words) == 3 else ""
                        task = asyncio.create_task(self._carry(words[1], source))
                        self._carrying.add(task)
                        task.add_done_callback(self._carrying.discard)
            finally:
                pinger.cancel()
        finally:
            writer.close()

    @staticmethod
    async def _ping(writer: asyncio.StreamWriter) -> None:
        while True:
            await asyncio.sleep(RELAY_PING_S)
            writer.write(b"PING\n")
            await writer.drain()

    async def _carry(self, cid: bytes, source: str = "") -> None:
        """One phone: a second connection to the relay, joined to the door.

        To the door on loopback, not into the daemon: the phone's TLS ends at
        the door wherever it came from, so a caller through the relay is held
        to the same certificate as one on the same Wi-Fi.
        """
        writers: list[asyncio.StreamWriter] = []
        try:
            r_reader, r_writer = await asyncio.wait_for(asyncio.open_connection(*self.relay), 10)
            writers.append(r_writer)
            sock = r_writer.get_extra_info("socket")
            if sock is not None:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            r_writer.write(RELAY_MAGIC + b"ACCEPT " + cid + b"\n")
            await r_writer.drain()
            # The door is told whose caller this is before the connection
            # exists, so the port is taken first and dialled from second.
            way = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            way.setblocking(False)
            try:
                way.bind(("127.0.0.1", 0))
                if self.door is not None and source:
                    self.door.claim(way.getsockname()[1], source)
                await asyncio.get_running_loop().sock_connect(way, ("127.0.0.1", self.door_port))
                d_reader, d_writer = await asyncio.open_connection(sock=way)
            except BaseException:
                way.close()
                raise
            writers.append(d_writer)
            await splice(r_reader, r_writer, d_reader, d_writer, RELAY_IDLE_S)
        except (OSError, asyncio.TimeoutError):
            pass
        except asyncio.CancelledError:
            # The daemon is stopping. Nothing here is worth holding its exit
            # for: both sockets are cut now.
            for w in writers:
                w.transport.abort()
            raise
        finally:
            # A relay that stopped reading must not be able to keep a socket
            # of this daemon's, so each is ended and then cut. The relay's
            # side with patience: the tail of a download may still be on its
            # way out through it. The door's side has nothing left to send.
            try:
                for n, w in enumerate(writers):
                    await finish(w, tail=PIPE_GOODBYE_S if n == 0 else 0)
            finally:
                for w in writers:
                    w.transport.abort()


# ── the tunnel ───────────────────────────────────────────────────────────────
# A relay somebody else runs. A tunnel (`cloudflared`, on this machine, dialling
# out) gives the computer a public name with no server of your own and no port
# opened on the router. What a tunnel carries is HTTP, so the phone's TLS to
# the door travels as the binary frames of a WebSocket: the phone opens
# `wss://<name>/`, the tunnel hands that to the carrier below on loopback, and
# the carrier hands the bytes to the door. The TLS the tunnel's operator can
# read is the outer one, to their edge. Inside it is the same connection a
# phone on the same Wi-Fi makes, pinned at both ends, and it ends at the door.

#: How often the carrier pings a phone. A tunnel's edge lets go of a WebSocket
#: that has been silent for 100 seconds, and a chat left open is silent for
#: longer than that. Nothing hangs on the answer: a ping waits behind whatever
#: is already on its way, and a download on a slow line keeps it waiting long
#: past any limit worth setting. A phone that is gone is the edge's to notice.
TUNNEL_PING_S = 25
#: Phones being carried at once, as through a relay, and how many of those
#: one source may hold: a household's phones, and not every place there is.
TUNNEL_CARRY_MAX = 128
TUNNEL_PER_SOURCE = 48
#: Those among them that have opened a WebSocket and said nothing yet: in all,
#: and from one source. They are not at the door, so its limits do not see
#: them. Past either, the one silent longest makes way.
TUNNEL_SILENT_MAX = 64
TUNNEL_SILENT_PER_SOURCE = 16
#: One frame. A TLS record is 16 KiB and a phone sends what it read in one go,
#: 64 KiB at most; anything near this is not a phone.
TUNNEL_FRAME_MAX = 1 << 20
#: What only a paired phone's connection has brought back through the door: a
#: stranger gets a handshake and one line. Past this much the phone is given a
#: paired phone's patience to take the rest before the socket is cut.
TUNNEL_PAIRED_BYTES = 1 << 16
#: The header a Cloudflare tunnel names the caller in. Believed because only
#: loopback can reach the carrier, and it is used for nothing but counting.
TUNNEL_SOURCE_HEADER = "CF-Connecting-IP"

_TUNNEL_NAME = re.compile(r"(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")


def parse_tunnel(text: str) -> str | None:
    """The name from config.toml, lower-cased, or None for anything that is
    not a plain host name: the phone dials `wss://<name>/` on 443, and a
    scheme, a port or a path here would be dialled as part of the name."""
    if not isinstance(text, str):
        return None
    name = text.strip().lower()
    return name if _TUNNEL_NAME.fullmatch(name) else None


class Carrier:
    """The tunnel's end on this machine: a WebSocket on loopback whose frames
    are the bytes of one connection to the door."""

    def __init__(self, cfg: Config, door: Door, door_port: int):
        self.cfg = cfg
        self.door = door
        self.door_port = door_port
        self._server = None
        #: Who is being carried -> the source it came from.
        self._places: dict[int, str] = {}
        #: WebSockets that have said nothing yet, oldest first.
        self._silent: dict[int, tuple[str, asyncio.BaseTransport]] = {}
        # What a stranger sends must not become a traceback per connection:
        # the library logs every handshake that was not one.
        self._quiet = logging.getLogger("rac.link.tunnel")
        self._quiet.setLevel(logging.CRITICAL)

    async def start(self, port: int) -> None:
        from websockets.asyncio.server import serve
        # Loopback, always: the tunnel runs on this machine. On any other
        # address this would be the door's bytes without the door's port.
        self._server = await serve(
            self._carry, "127.0.0.1", port, process_request=self._admit,
            # A page in a browser names itself in Origin; a phone has none.
            origins=[None],
            max_size=TUNNEL_FRAME_MAX, max_queue=8, compression=None,
            ping_interval=TUNNEL_PING_S, ping_timeout=None,
            open_timeout=PAIR_WAIT_S, close_timeout=GOODBYE_S,
            server_header=None, logger=self._quiet)

    @property
    def port(self) -> int:
        return self._server.sockets[0].getsockname()[1] if self._server and self._server.sockets else 0

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server = None

    def _admit(self, connection, request):
        """Before the handshake is answered: full is said in HTTP, where a
        tunnel's edge and a person reading a log both understand it."""
        if not self._room(self._source_of(request)):
            return connection.respond(503, "busy\n")
        return None

    def _room(self, source: str) -> bool:
        """Whether one more from this source can be carried. A caller the
        tunnel did not name shares nobody's limit but everybody's."""
        if source and sum(1 for s in self._places.values() if s == source) >= TUNNEL_PER_SOURCE:
            return False
        # Full: somebody who opened a socket and said nothing makes way.
        return len(self._places) < TUNNEL_CARRY_MAX or bool(self._silent)

    def _show_out(self, which) -> None:
        oldest = next((w for w, (k, _) in self._silent.items() if which(k)), None)
        if oldest is not None:
            # Its place is free now, not when its task has noticed.
            self._places.pop(oldest, None)
            self._silent.pop(oldest)[1].abort()

    def _source_of(self, request) -> str:
        """Who the tunnel says is calling, as the door counts sources. Empty
        when it does not say: then the caller is one of loopback's."""
        try:
            said = (request.headers.get(TUNNEL_SOURCE_HEADER) or "").strip()
        except Exception:
            return ""
        key = self.cfg.tunnel_key(said) if said else ""
        return key if key and re.fullmatch(r"[0-9A-Fa-f:./]{2,64}", key) else ""

    async def _carry(self, ws) -> None:
        """One phone: its WebSocket, joined to a connection to the door.

        To the door on loopback, not into the daemon, for the reason a relay's
        caller goes there: the phone's TLS ends at the door wherever it came
        from, and is held to the same certificate.
        """
        from websockets.exceptions import ConnectionClosed
        loop = asyncio.get_running_loop()
        d_writer: asyncio.StreamWriter | None = None
        brought = 0
        source = self._source_of(ws.request)
        # Again, now that it counts: a burst is admitted before any of it is
        # carried.
        if not self._room(source):
            ws.transport.abort()
            return
        if source and sum(1 for k, _ in self._silent.values() if k == source) >= TUNNEL_SILENT_PER_SOURCE:
            self._show_out(lambda k: k == source)
        elif len(self._silent) >= TUNNEL_SILENT_MAX or len(self._places) >= TUNNEL_CARRY_MAX:
            self._show_out(lambda k: True)
        self._places[id(ws)] = source
        self._silent[id(ws)] = (source, ws.transport)
        try:
            # Nothing is dialled until the phone has said something. A phone's
            # system opens a second WebSocket when the first is slow to come
            # up and drops whichever loses; dialled at once, each of those
            # would stand at the door as a stranger from this phone's address
            # and push the phone's own handshakes out of its six places.
            first = await asyncio.wait_for(ws.recv(), PAIR_WAIT_S)
            self._silent.pop(id(ws), None)
            if not isinstance(first, bytes):
                return
            # The door is told whose caller this is before the connection
            # exists, so the port is taken first and dialled from second.
            way = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            way.setblocking(False)
            try:
                way.bind(("127.0.0.1", 0))
                if source:
                    self.door.claim(way.getsockname()[1], source)
                await loop.sock_connect(way, ("127.0.0.1", self.door_port))
                d_reader, d_writer = await asyncio.open_connection(sock=way)
            except BaseException:
                way.close()
                raise
            d_writer.write(first)
            await d_writer.drain()
            last = loop.time()

            async def up() -> None:
                nonlocal last
                async for frame in ws:
                    if not isinstance(frame, bytes):
                        return                   # text is nothing of the door's
                    last = loop.time()
                    d_writer.write(frame)
                    await d_writer.drain()
                    last = loop.time()

            async def down() -> None:
                nonlocal last, brought
                while data := await d_reader.read(65536):
                    last = loop.time()
                    brought += len(data)
                    await ws.send(data)
                    last = loop.time()

            async def idle() -> None:
                # Pings keep the socket; this is for one that carries nothing.
                while (quiet := loop.time() - last) < RELAY_IDLE_S:
                    await asyncio.sleep(min(30.0, RELAY_IDLE_S - quiet))

            ways = [asyncio.create_task(w()) for w in (up, down, idle)]
            try:
                await asyncio.wait(ways, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for t in ways:
                    t.cancel()
                await asyncio.gather(*ways, return_exceptions=True)
        except (OSError, asyncio.TimeoutError, ConnectionClosed):
            pass
        except asyncio.CancelledError:
            # The daemon is stopping, or the tunnel hung up mid-frame. Nothing
            # here is worth holding either for: both sockets are cut now.
            if d_writer is not None:
                d_writer.transport.abort()
            ws.transport.abort()
            raise
        finally:
            try:
                # The door's side has nothing left to send. The phone's may:
                # the tail of a download is still on its way through the
                # tunnel, and a close that gives up after two seconds cuts the
                # socket under it. So a connection that carried what only a
                # paired phone's does waits for that phone's goodbye as long
                # as the door would; a stranger's gets the stranger's two.
                if d_writer is not None:
                    await finish(d_writer)
                ws.close_timeout = PIPE_GOODBYE_S if brought > TUNNEL_PAIRED_BYTES else GOODBYE_S
                await asyncio.wait_for(ws.close(), ws.close_timeout + 1)
            except Exception:
                pass
            finally:
                self._silent.pop(id(ws), None)
                self._places.pop(id(ws), None)
                ws.transport.abort()
                if d_writer is not None:
                    d_writer.transport.abort()
