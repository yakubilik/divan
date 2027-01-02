#!/usr/bin/env python3
"""The link door lets in a phone it paired, and nobody else. No model turns.

    python scripts/test_link.py

The door (`divan/link.py`) is the one listener here that the tailnet does not
guard, so what it refuses matters more than what it serves. A real door on a
real socket, a stand-in for the daemon behind it that answers with what it was
sent, and clients built the way a phone is: a key of their own, a pin on the
door's certificate, a certificate the door signed.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import shutil
import ssl
import sys
import tempfile
import time
from pathlib import Path

HOME = tempfile.mkdtemp(prefix="divan-link-")
os.environ["DIVAN_HOME"] = HOME
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cryptography import x509                                              # noqa: E402
from cryptography.hazmat.primitives import serialization                   # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec                   # noqa: E402

from divan import link                                                     # noqa: E402
from divan.config import Config                                            # noqa: E402

failures: list[str] = []
BIG = 3_000_000


def check(ok: bool, label: str, detail: str = "") -> None:
    print(f"  {'ok  ' if ok else 'FAIL'}  {label}{'' if ok else f'  — {detail}'}")
    if not ok:
        failures.append(label)


class Phone:
    """A key that stays here, and whatever the door hands back for it."""

    def __init__(self) -> None:
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.point = self.key.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        self.cert_der: bytes | None = None

    def context(self, with_cert: bool) -> ssl.SSLContext:
        # No authority and no name: the pin is checked by hand after the
        # handshake, exactly as the app does it.
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        if with_cert:
            pem = Path(HOME) / f"phone-{id(self)}.pem"
            pem.write_bytes(
                self.key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption())
                + x509.load_der_x509_certificate(self.cert_der).public_bytes(serialization.Encoding.PEM))
            ctx.load_cert_chain(str(pem))
        return ctx

    async def pair(self, port: int, code: str, point: bytes | None = None) -> tuple[dict, str]:
        """One pairing line. The answer, and the pin of whoever answered."""
        r, w = await asyncio.open_connection("127.0.0.1", port, ssl=self.context(False))
        seen = link.fingerprint(w.get_extra_info("ssl_object").getpeercert(binary_form=True))
        w.write(json.dumps({"code": code, "pub": base64.b64encode(point or self.point).decode()}).encode() + b"\n")
        await w.drain()
        line = await asyncio.wait_for(r.readline(), 5)
        w.close()
        answer = json.loads(line) if line else {}
        if answer.get("ok"):
            self.cert_der = base64.b64decode(answer["cert"])
        return answer, seen

    async def echo(self, port: int, with_cert: bool, said: bytes = b"hello daemon\n") -> bytes:
        """What comes back through the door for `said`; empty if nothing does."""
        try:
            r, w = await asyncio.open_connection("127.0.0.1", port, ssl=self.context(with_cert))
            w.write(said)
            await w.drain()
            back = await asyncio.wait_for(r.readline(), 3)
            w.close()
            return back
        except (ssl.SSLError, ConnectionError, asyncio.TimeoutError, asyncio.IncompleteReadError, OSError):
            return b""


async def main() -> None:
    reached: list[bytes] = []

    async def daemon(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        line = await r.readline()
        reached.append(line)
        # "big" is a download: a lot at once, and the daemon hangs up at once.
        w.write(b"x" * BIG if line == b"big\n" else b"daemon heard: " + line)
        await w.drain()
        w.close()

    inner = await asyncio.start_server(daemon, "127.0.0.1", 0)
    cfg = Config.load()
    told: list[str] = []
    identity = link.Identity.load()
    door = link.Door(cfg, identity, ("127.0.0.1", inner.sockets[0].getsockname()[1]),
                     on_paired=lambda d: told.append(d.id))
    await door.start("127.0.0.1", 0)
    port = door.ports[0]

    check(link.Identity.load().fp == identity.fp, "the identity is made once and read back the same")
    mode = (link.link_dir() / "identity.pem").stat().st_mode & 0o777
    check(os.name == "nt" or mode == 0o600, "the identity's key is readable by its owner only", oct(mode))

    # Pairing: the code is spent for a certificate and a token.
    phone = Phone()
    code = link.mint_code("Test phone")
    answer, seen = await phone.pair(port, code)
    dev = cfg.devices.get(answer.get("device_id", ""))
    check(seen == identity.fp, "the door presents the certificate the pairing link names")
    check(bool(answer.get("ok")) and dev is not None and dev.name == "Test phone",
          "a good code pairs the phone under the name it was minted for", str(answer))
    check(dev is not None and cfg.find_device_by_token(answer.get("token", "")) is dev
          and dev.link_fp == link.fingerprint(phone.cert_der or b""),
          "the answer carries that device's token and the certificate the door will look for")
    check(told == [answer.get("device_id")], "the phones already paired are told", str(told))

    # Adding a device writes only that device onto the file as it is now; the
    # daemon keeps it in memory, and its own next save keeps it on disk.
    token = answer.get("token", "")
    on_disk = Config.load().devices.get(answer.get("device_id", ""))
    check(dev is not None and on_disk is not None and on_disk.link_fp == dev.link_fp,
          "the paired device is on disk, with the certificate the door will look for")
    cfg.save()
    check(dev is not None and dev.id in Config.load().devices and cfg.find_device_by_token(token) is dev,
          "and the daemon's next save keeps it, its token still good")

    # A pairing that fails once its device is written leaves no device behind,
    # in memory or on disk, and the daemon's next save does not bring it back.
    def unsigned(*_args):
        raise RuntimeError("no certificate today")
    identity.sign_device = unsigned
    try:
        failed, _ = await Phone().pair(port, link.mint_code("Broken phone"))
    finally:
        del identity.sign_device
    cfg.save()
    left = [d.id for d in (*cfg.devices.values(), *Config.load().devices.values()) if d.name == "Broken phone"]
    check(failed == {"ok": False, "error": "failed"} and not left,
          "a pairing that fails after its device was written leaves none behind", f"{failed} {left}")

    again, _ = await Phone().pair(port, code)
    check(again == {"ok": False, "error": "bad_code"}, "the same code a second time is refused", str(again))

    old = link.mint_code("Late phone", ttl=-1)
    late, _ = await Phone().pair(port, old)
    check(late.get("error") == "bad_code", "a code past its ten minutes is refused", str(late))

    odd = link.mint_code("Odd key")
    bad, _ = await Phone().pair(port, odd, point=b"\x04" + b"\x01" * 64)
    kept, _ = await Phone().pair(port, odd)
    check(bad.get("error") == "bad_key" and bool(kept.get("ok")),
          "a key that is not on the curve is refused without spending the code", f"{bad} {kept}")

    # The door itself: through with the certificate, and only with it.
    reached.clear()
    back = await phone.echo(port, with_cert=True)
    check(back == b"daemon heard: hello daemon\n", "a paired phone's bytes reach the daemon and its answer comes back", repr(back))

    # The daemon is done the moment it has written; the phone is not. What is
    # still on its way when the daemon hangs up has to arrive all the same.
    r, w = await asyncio.open_connection("127.0.0.1", port, ssl=phone.context(True))
    w.write(b"big\n")
    await w.drain()
    await asyncio.sleep(1.5)                  # a phone slow to start reading
    got = 0
    try:
        while chunk := await asyncio.wait_for(r.read(65536), 10):
            got += len(chunk)
    except (asyncio.TimeoutError, OSError, ssl.SSLError):
        pass
    w.close()
    check(got == BIG, "a download the daemon has finished writing still reaches a slow phone whole", f"{got} of {BIG}")

    reached.clear()
    back = await phone.echo(port, with_cert=False, said=b"GET / HTTP/1.1\r\n\r\n")
    check(back == b"" and not reached, "without a certificate nothing reaches the daemon", f"{back!r} {reached!r}")

    stranger = Phone()
    other = ec.generate_private_key(ec.SECP256R1())
    forged = link.Identity(other, identity.cert, identity.path)
    forged.cert = x509.load_der_x509_certificate(identity.der)
    stranger.cert_der = forged.sign_device(stranger.key.public_key(), "aaaaaaaaaaaa")
    reached.clear()
    back = await stranger.echo(port, with_cert=True)
    check(back == b"" and not reached, "a certificate somebody else signed fails the handshake", f"{back!r} {reached!r}")

    minted_by_phone = link.mint_code("Second phone", by=answer["device_id"])
    open_r, open_w = await asyncio.open_connection("127.0.0.1", port, ssl=phone.context(True))
    await asyncio.sleep(0.1)
    cfg.revoke(answer["device_id"])
    cut = door.close_revoked()
    try:
        leftover = await asyncio.wait_for(open_r.read(16), 2)
    except (ssl.SSLError, ConnectionError, OSError):
        leftover = b""
    open_w.close()
    check(cut >= 1 and leftover == b"", "revoking a device cuts its open door connections at once",
          f"cut={cut} leftover={leftover!r}")
    after_revoke, _ = await Phone().pair(port, minted_by_phone)
    check(after_revoke == {"ok": False, "error": "bad_code"},
          "revoking a device invalidates unused pairing codes it minted", str(after_revoke))
    reached.clear()
    back = await phone.echo(port, with_cert=True)
    check(back == b"" and not reached, "a removed device's certificate no longer opens the door", f"{back!r} {reached!r}")

    # Strangers who say nothing. Each accepted socket is one of the daemon's
    # file descriptors, so the door holds a bounded number and shuts the rest
    # at once, and gives the places back when they leave.
    spare = Phone()
    ok, _ = await spare.pair(port, link.mint_code("Spare phone"))
    # Everything here dials from loopback, which has a limit of its own (a
    # relay's callers arrive there); lifted for this part to meet the door's.
    local_limit, link.STRANGERS_LOCAL = link.STRANGERS_LOCAL, 10_000
    silent = [await asyncio.open_connection("127.0.0.1", port) for _ in range(link.STRANGERS_MAX + 30)]
    await asyncio.sleep(0.5)
    held = 0
    for r, _w in silent:
        try:
            await asyncio.wait_for(r.read(1), 0.01)
        except asyncio.TimeoutError:
            held += 1
        except OSError:
            pass
    check(held == link.STRANGERS_MAX, "the door holds a fixed number of silent connections, whoever keeps dialling",
          f"{held} held of {len(silent)}, limit {link.STRANGERS_MAX}")
    for _r, w in silent:
        w.close()
    await asyncio.sleep(0.5)
    back = await spare.echo(port, with_cert=True)
    check(bool(ok.get("ok")) and back == b"daemon heard: hello daemon\n",
          "and once they leave, a paired phone gets in again", repr(back))

    # While the room is full a paired phone still gets in: the stranger who
    # has been silent longest makes way.
    silent = [await asyncio.open_connection("127.0.0.1", port) for _ in range(link.STRANGERS_MAX)]
    await asyncio.sleep(0.3)
    back = await spare.echo(port, with_cert=True)
    check(back == b"daemon heard: hello daemon\n", "with every place taken, a paired phone is still let in", repr(back))
    for _r, w in silent:
        w.close()
    await asyncio.sleep(0.5)
    link.STRANGERS_LOCAL = local_limit

    # Loopback's own share: a crowd brought by a relay fills that and no more,
    # and a paired phone coming the same way still gets through it.
    silent = [await asyncio.open_connection("127.0.0.1", port) for _ in range(link.STRANGERS_LOCAL + 10)]
    await asyncio.sleep(0.5)
    held = 0
    for r, _w in silent:
        try:
            await asyncio.wait_for(r.read(1), 0.01)
        except asyncio.TimeoutError:
            held += 1
        except OSError:
            pass
    back = await spare.echo(port, with_cert=True)
    check(held == link.STRANGERS_LOCAL and back == b"daemon heard: hello daemon\n",
          "loopback holds its own share of the places, and a paired phone still gets through it",
          f"{held} held, limit {link.STRANGERS_LOCAL}; phone got {back!r}")
    for _r, w in silent:
        w.close()
    await asyncio.sleep(0.5)

    # A stranger who finishes the handshake, says nothing useful and never
    # answers the door's TLS goodbye is not left holding a socket. A plain
    # blocking socket, because asyncio's own client says goodbye back by itself.
    def rude() -> bool:
        import socket as socketmod
        raw = socketmod.create_connection(("127.0.0.1", port), timeout=5)
        watch = raw.dup()                         # wrapping takes `raw` away; this still sees the socket
        tls = Phone().context(False).wrap_socket(raw)
        tls.sendall(b"\n")
        time.sleep(link.GOODBYE_S + 1.5)          # no read: no goodbye answered
        watch.settimeout(2)
        try:
            while watch.recv(65536):              # whatever the door said, then the end
                pass
            shut = True
        except ConnectionError:
            shut = True                           # cut rather than closed: gone all the same
        except OSError:
            shut = False                          # still open and silent
        watch.close()
        tls.close()
        return shut

    shut = await asyncio.to_thread(rude)
    check(shut and door._strangers == 0 and not door._waiting,
          "a stranger who never answers the TLS goodbye is shut and uncounted within seconds",
          f"shut={shut}, {door._strangers} still counted")

    # From one address, six. Loopback is exempt in life, so the exemption is
    # lifted here to meet the limit at all.
    door.trust_loopback = False
    some = [await asyncio.open_connection("127.0.0.1", port) for _ in range(link.STRANGERS_PER_ADDR + 5)]
    await asyncio.sleep(0.5)
    held = 0
    for r, _w in some:
        try:
            await asyncio.wait_for(r.read(1), 0.01)
        except asyncio.TimeoutError:
            held += 1
        except OSError:
            pass
    check(held == link.STRANGERS_PER_ADDR, "one address holds six places and no more", f"{held} held")
    for _r, w in some:
        w.close()
    door.trust_loopback = True
    await asyncio.sleep(0.5)
    check(door._strangers == 0 and not door._strangers_at and not door._waiting and not door._open,
          "when everybody has left, nobody is still counted",
          f"{door._strangers} {door._strangers_at} {len(door._waiting)} {door._open}")

    # A code that is not a code is refused without a traceback.
    odd, _ = await Phone().pair(port, "\ud800" * 20)
    check(odd.get("error") == "bad_code", "a code that is not text a code could be is refused quietly", str(odd))

    # The switch itself: only a literal true.
    from divan import config as config_mod
    config_mod.CONFIG_PATH.write_text('link = "false"\n')
    quoted = Config.load().link
    config_mod.CONFIG_PATH.write_text("link = true\n")
    check(quoted is False and Config.load().link is True,
          'link = "false" in quotes does not open the door; link = true does')

    await door.close()
    inner.close()


asyncio.run(main())
shutil.rmtree(HOME, ignore_errors=True)
if failures:
    print(f"\n{len(failures)} failed")
    sys.exit(1)
print("\nall good")
