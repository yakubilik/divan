#!/usr/bin/env python3
"""A phone reaches the link door through the relay, and the relay reads nothing.

    python scripts/test_link_relay.py

`relay/divan_relay.py` joins a phone that cannot dial its computer to a daemon
that dialled out. What matters is that it joins the right two, only for a
daemon that proved its key, and that everything `test_link.py` holds the door
to still holds when the bytes took the long way round: the phone's TLS ends at
the door, not at the relay. A real relay, a real door, a real registration.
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
from pathlib import Path

HOME = tempfile.mkdtemp(prefix="divan-relay-")
os.environ["DIVAN_HOME"] = HOME
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "daemon"))
sys.path.insert(0, str(ROOT / "relay"))

from cryptography import x509                                              # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization           # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec                   # noqa: E402

import divan_relay                                                         # noqa: E402
from divan import link                                                     # noqa: E402
from divan.config import Config                                            # noqa: E402

failures: list[str] = []
BIG = 3_000_000


def check(ok: bool, label: str, detail: str = "") -> None:
    print(f"  {'ok  ' if ok else 'FAIL'}  {label}{'' if ok else f'  — {detail}'}")
    if not ok:
        failures.append(label)


def client(pem: str | None = None) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    if pem:
        ctx.load_cert_chain(pem)
    return ctx


async def dial(port: int, fp: str, pem: str | None = None):
    """TLS to the relay's port, naming the daemon the way the app does."""
    return await asyncio.wait_for(asyncio.open_connection(
        "127.0.0.1", port, ssl=client(pem), server_hostname=link.relay_name(fp)), 5)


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

    relay = divan_relay.Relay()
    await relay.start("127.0.0.1", 0)
    relay.name = f"127.0.0.1:{relay.port}"
    registration = link.RelayClient(identity, ("127.0.0.1", relay.port), door.ports[0], door=door)
    running = asyncio.create_task(registration.run())
    await asyncio.wait_for(registration.registered.wait(), 5)
    check(list(relay.hosts) == [identity.fp], "a daemon that signs the relay's nonce is registered under its pin")

    # The whole of pairing and one request, with the relay in the middle.
    key = ec.generate_private_key(ec.SECP256R1())
    point = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    r, w = await dial(relay.port, identity.fp)
    seen = link.fingerprint(w.get_extra_info("ssl_object").getpeercert(binary_form=True))
    w.write(json.dumps({"code": link.mint_code("Far phone"), "pub": base64.b64encode(point).decode()}).encode() + b"\n")
    await w.drain()
    answer = json.loads(await asyncio.wait_for(r.readline(), 5))
    w.close()
    check(seen == identity.fp, "through the relay the phone still sees the daemon's own certificate")
    check(bool(answer.get("ok")), "and pairs with it", str(answer))

    pem = str(Path(HOME) / "phone.pem")
    Path(pem).write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        + x509.load_der_x509_certificate(base64.b64decode(answer["cert"])).public_bytes(serialization.Encoding.PEM))
    r, w = await dial(relay.port, identity.fp, pem)
    w.write(b"hello from far away\n")
    await w.drain()
    back = await asyncio.wait_for(r.readline(), 5)
    w.close()
    check(back == b"daemon heard: hello from far away\n", "a paired phone's request reaches the daemon and comes back", repr(back))

    # The long way round has three places a download's tail can be dropped
    # when the daemon hangs up first: the door, the daemon's leg to the relay,
    # and the relay's leg to the phone.
    r, w = await dial(relay.port, identity.fp, pem)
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
    check(got == BIG, "a download the daemon has finished writing reaches a slow phone whole", f"{got} of {BIG}")

    seen_by_daemon.clear()
    try:
        r, w = await dial(relay.port, identity.fp)
        w.write(b"GET / HTTP/1.1\r\n\r\n")
        await w.drain()
        back = await asyncio.wait_for(r.readline(), 3)
        w.close()
    except (ssl.SSLError, ConnectionError, asyncio.TimeoutError, OSError):
        back = b""
    check(back == b"" and not seen_by_daemon,
          "without a certificate the relay's way in is as shut as the door's", f"{back!r} {seen_by_daemon!r}")

    try:
        await dial(relay.port, "0" * 64)
        refused = False
    except (ssl.SSLError, ConnectionError, OSError):
        refused = True
    check(refused, "a phone asking for a daemon that is not here is turned away")

    # Who may register.
    async def register(sign_with, relay_port: int, name: bytes | None = None,
                       signed_for: bytes | None = None) -> bytes:
        name = name or f"127.0.0.1:{relay_port}".encode()
        r, w = await asyncio.open_connection("127.0.0.1", relay_port)
        w.write(b"DIVAN-RELAY/1 HOST " + name + b"\n")
        first = await r.readline()
        if not first.startswith(b"NONCE"):
            w.close()
            return first
        nonce = first.split()[1]
        sig = sign_with.sign(link.RELAY_PROOF_CONTEXT + (signed_for or name) + b":" + nonce,
                             ec.ECDSA(hashes.SHA256()))
        w.write(b"PROOF " + base64.b64encode(identity.der) + b" " + base64.b64encode(sig) + b"\n")
        await w.drain()
        said = await asyncio.wait_for(r.read(64), 3)
        w.close()
        return said

    held = relay.hosts[identity.fp]
    said = await register(ec.generate_private_key(ec.SECP256R1()), relay.port)
    check(said == b"" and relay.hosts.get(identity.fp) is held,
          "somebody showing the daemon's certificate without its key does not take its place", repr(said))

    said = await register(identity.key, relay.port, name=b"another.relay:8793")
    check(said.strip() == b"ERR wrong_name" and relay.hosts.get(identity.fp) is held,
          "a proof made for another relay is not taken here", repr(said))

    said = await register(identity.key, relay.port, signed_for=b"another.relay:8793")
    check(said == b"" and relay.hosts.get(identity.fp) is held,
          "nor is a proof signed for another relay and presented under this one's name", repr(said))

    # One source may not take every place a daemon has at the relay. Paired
    # connections, held open: those are the ones that stay.
    crowd = []
    turned = 0
    for _ in range(divan_relay.PER_SOURCE_HOST_MAX + 4):
        try:
            crowd.append(await dial(relay.port, identity.fp, pem))
        except (ssl.SSLError, ConnectionError, OSError, asyncio.TimeoutError):
            turned += 1
    check(turned == 4, "one source holds a bounded share of a daemon's places", f"{turned} turned away")
    for _r, w in crowd:
        w.close()
    await asyncio.sleep(0.5)

    # A crowd of strangers through the relay is counted at the door as the
    # source the relay saw, six places, and a paired phone still gets through.
    silent = []
    for _ in range(link.STRANGERS_PER_ADDR + 4):
        try:
            silent.append(await dial(relay.port, identity.fp))
        except (ssl.SSLError, ConnectionError, OSError, asyncio.TimeoutError):
            pass
    await asyncio.sleep(0.3)
    counted = dict(door._strangers_at)
    r, w = await dial(relay.port, identity.fp, pem)
    w.write(b"still here\n")
    await w.drain()
    back = await asyncio.wait_for(r.readline(), 5)
    w.close()
    check(list(counted.values()) == [link.STRANGERS_PER_ADDR] and next(iter(counted)).startswith("relay:")
          and back == b"daemon heard: still here\n",
          "strangers brought by the relay are counted by where they came from, and a paired phone gets past them",
          f"{counted} {back!r}")
    for _r, w in silent:
        w.close()
    await asyncio.sleep(0.5)

    closed = divan_relay.Relay(allow={"f" * 64})
    await closed.start("127.0.0.1", 0)
    said = await register(identity.key, closed.port)
    check(said.strip() == b"ERR not_allowed" and not closed.hosts,
          "a relay with an allow list refuses a daemon that is not on it", repr(said))
    await closed.close()

    running.cancel()
    await relay.close()
    await door.close()
    inner.close()


asyncio.run(main())
shutil.rmtree(HOME, ignore_errors=True)
if failures:
    print(f"\n{len(failures)} failed")
    sys.exit(1)
print("\nall good")
