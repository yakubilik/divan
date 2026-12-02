#!/usr/bin/env python3
"""A peer reached through its link door, by this daemon's end of it (link_peer.py).

    python scripts/test_link_peer.py

A real door and carrier in front of a stand-in daemon; `fleet.register` spends a
real code, the directory keeps it, and the forwarder's port is dialled the way
the panel's gateway dials any peer.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import socket
import sys
import tempfile
from pathlib import Path

HOME = tempfile.mkdtemp(prefix="divan-linkpeer-")
os.environ["DIVAN_HOME"] = HOME
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import uvicorn                                                             # noqa: E402

from divan import fleet, link, link_peer                                   # noqa: E402
from divan.config import Config                                            # noqa: E402

failures: list[str] = []
BIG = 3_000_000


def check(ok: bool, label: str, detail: object = "") -> None:
    print(f"  {'ok  ' if ok else 'FAIL'}  {label}{'' if ok else f'  — {detail}'}")
    if not ok:
        failures.append(label)


async def main() -> None:
    cfg = Config.load()
    revoked: list[str] = []

    async def daemon(scope, receive, send) -> None:
        """Enough of a daemon for `fleet`: a token on the socket, host.status
        first, device.revoke_self; and a download over HTTP."""
        if scope["type"] == "lifespan":
            while True:
                m = await receive()
                await send({"type": m["type"] + ".complete"})
                if m["type"].endswith("shutdown"):
                    return
        auth = dict(scope["headers"]).get(b"authorization", b"").decode().removeprefix("Bearer ")
        dev = cfg.find_device_by_token(auth)
        if scope["type"] == "http":
            await receive()
            await send({"type": "http.response.start", "status": 200 if dev else 401,
                        "headers": [(b"content-length", str(BIG).encode())] if dev else []})
            await send({"type": "http.response.body", "body": b"x" * BIG if dev else b""})
            return
        await receive()
        await send({"type": "websocket.accept"})
        if dev is None:
            await send({"type": "websocket.close", "code": 4401})
            return
        await send({"type": "websocket.send", "text": json.dumps({"event": "host.status", "data": {"name": "desk", "started_at": 1}})})
        while True:
            m = await receive()
            if m["type"] == "websocket.disconnect":
                return
            req = json.loads(m["text"])
            if req["type"] == "device.revoke_self":
                revoked.append(dev.id)
                cfg.revoke(dev.id)
            await send({"type": "websocket.send", "text": json.dumps({"id": req["id"], "type": "ok", "data": req})})

    server = uvicorn.Server(uvicorn.Config(daemon, host="127.0.0.1", port=0, log_level="error"))
    serving = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.02)
    identity = link.Identity.load()
    door = link.Door(cfg, identity, ("127.0.0.1", server.servers[0].sockets[0].getsockname()[1]))
    await door.start("127.0.0.1", 0)
    carrier = link.Carrier(cfg, door, door.ports[0])
    await carrier.start(0)
    link_peer.TUNNEL_URL = f"ws://127.0.0.1:{carrier.port}/{{}}"
    direct = [f"127.0.0.1:{door.ports[0]}"]

    def code(addrs=direct, tunnel="", fp=identity.fp) -> str:
        return link.pair_link(fp, link.mint_code("Panel"), addrs, "Desk & co", tunnel=tunnel)

    peers = fleet.Directory(Path(HOME) / "peers.json")
    forwarder = link_peer.Forwarder(peers)

    async def ask(peer) -> dict:
        ws, first = await fleet.dial(peer.host, peer.port, peer.token)
        await ws.send(json.dumps({"id": 7, "type": "hi", "data": {}}))
        got = json.loads(await asyncio.wait_for(ws.recv(), 5))
        await ws.close()
        return got

    async def download(peer) -> int:
        import httpx
        async with httpx.AsyncClient(trust_env=False) as c:
            return len((await c.get(f"{fleet.http_base(peer)}/files", headers=fleet.auth_headers(peer.token))).content)

    # Pairing, by each way round.
    fields = await fleet.register(code())
    peer, replaced = peers.put(fields, fields["info"]["name"], None)
    await forwarder.sync()
    check(replaced is None and peer.name == "desk" and peer.addr == f"door-{identity.fp[:12]}:443" and peer.host == "127.0.0.1",
          "a link-door code registers a peer", peer)
    check((await ask(peer)).get("id") == 7, "and the gateway's own dial reaches it through the local port")
    check(await download(peer) == BIG, "a download arrives whole, the daemon hanging up behind it")
    pem = link_peer.pem_path(identity.fp)
    check(pem.stat().st_mode & 0o77 == 0 and (Path(HOME) / "peers.json").stat().st_mode & 0o77 == 0
          and "link" not in peer.public() and peer.token not in str(peer.public()), "its key is this user's, and no client is told it")

    old_pem, first = pem.read_bytes(), peer
    fields = await fleet.register(code(addrs=[], tunnel="desk.example.org"))
    peer, replaced = peers.put(fields, "desk", None)
    await forwarder.sync()
    check(peer.id == first.id and peer.port == first.port and replaced == first and peer.addr == "desk.example.org:443",
          "pairing it again by another way keeps its row and its port", peer)
    check((await ask(peer)).get("id") == 7 and carrier._server is not None, "through a tunnel it is reached the same")
    check(await download(peer) == BIG, "and a download through the tunnel arrives whole")
    many = await asyncio.gather(*(ask(peer) for _ in range(16)), return_exceptions=True)
    check(all(isinstance(m, dict) for m in many), "16 sockets at once all get their answer", many)
    await fleet.retire(first, old_pem, peers)
    check(revoked == [first.device_id], "the credential it replaced is given back", revoked)
    check((await ask(peer)).get("id") == 7, "the one in use is not touched")

    # Both ways at once: the direct one wins, and nothing is left of the other.
    both = link_peer.Route(identity.fp, direct, "", "desk.example.org")
    won = await asyncio.gather(*(link_peer.open_door(both, pem) for _ in range(6)))
    for _, w in won:
        w.transport.abort()
    slow = link_peer.Route(identity.fp, ["192.0.2.1:9"], "", "desk.example.org")

    async def dial_s(route) -> float:
        began = asyncio.get_running_loop().time()
        _, w = await asyncio.wait_for(link_peer.open_door(route, pem), 3)
        w.transport.abort()
        return asyncio.get_running_loop().time() - began
    first_s, again_s = await dial_s(slow), await dial_s(slow)
    await dial_s(both)
    home_s = await dial_s(slow)
    check(first_s >= link_peer.HEAD_START_S > again_s and home_s >= link_peer.HEAD_START_S,
          "a door last reached the long way is not waited for at its own address, until it answers there again",
          (first_s, again_s, home_s))
    for _ in range(40):
        if not link_peer._carriers and not carrier._places:
            break
        await asyncio.sleep(0.1)
    check(not link_peer._carriers and not carrier._places, "a dead address does not hold a dial up, and no carrier is left behind",
          (link_peer._carriers, carrier._places))

    # The port itself: this daemon's token, and no word about a tunnel.
    async def answer(head: bytes) -> bytes:
        r, w = await asyncio.open_connection(peer.host, peer.port)
        w.write(head)
        got = await asyncio.wait_for(r.read(64), 12)
        w.close()
        return got[:12]
    bearer = b"Authorization: Bearer " + peer.token.encode() + b"\r\n"
    get = b"GET /x HTTP/1.1\r\nHost: x\r\n"
    heads = {"a stranger's request": get + b"\r\n", "another token": get + b"Authorization: Bearer nope\r\n\r\n",
             "a claim to come through a tunnel": get + bearer + b"CF-Connecting-IP: 203.0.113.9\r\n\r\n"}
    for label, head in heads.items():
        check(await answer(head) == b"HTTP/1.1 403", f"the local port refuses {label}")
    check(await answer(get + bearer + b"\r\n") == b"HTTP/1.1 200" and
          await answer(b"GET /x?token=" + peer.token.encode() + b" HTTP/1.1\r\nHost: x\r\n\r\n") == b"HTTP/1.1 401",
          "and takes this daemon's token, in a header or the query")

    # What must not work.
    text = code()
    try:
        await fleet.register(text, identity.fp)
        said = "paired"
    except fleet.PeerError as exc:
        said = exc.code
    check(said == "peer_is_self", "this computer's own code is refused", said)
    await fleet.give_back(await fleet.register(text))
    check(len(revoked) == 2, "unspent, it still pairs; and what a failed registration made over there goes", revoked)
    try:
        await fleet.register(text)
        said = "paired"
    except fleet.PeerError as exc:
        said = exc.code
    check(said == "bad_link", "a spent code is refused, and says so", said)
    check((await ask(peer)).get("id") == 7, "and costs the pairing that works nothing")
    before = len(cfg.devices)
    for way in ({"addrs": direct}, {"addrs": [], "tunnel": "desk.example.org"}):
        bad = link.pair_link("0" * 64, link.mint_code("x"), way["addrs"], "x", tunnel=way.get("tunnel", ""))
        try:
            await fleet.register(bad)
            said = "paired"
        except fleet.PeerError as exc:
            said = exc.code
        check(said == "peer_unreachable" and len(cfg.devices) == before, "another computer's certificate is refused before a word is said", said)
    good = code()
    broken = [good.replace("v=2", "v=1"), good.replace(identity.fp, "abc"), good.replace("divan://link", "divan://pair"),
              link.pair_link(identity.fp, "c" * 32, [], "x"), "", "https://example.org/?v=2"]
    check(not any(link_peer.parse(t) for t in broken), "half a code is no code", [bool(link_peer.parse(t)) for t in broken])

    # A crowd that says nothing spends its own places.
    crowd = [await asyncio.open_connection(peer.host, peer.port) for _ in range(60)]
    check((await ask(peer)).get("id") == 7 and len(forwarder.locals[peer.id]._fresh) <= link_peer.FRESH_MAX,
          "60 silent callers do not keep this daemon out")
    for _, w in crowd:
        w.close()

    # A disk that is full: what there was still works.
    fields = await fleet.register(code())
    save, peers.save = peers.save, lambda: (_ for _ in ()).throw(OSError("disk full"))
    try:
        peers.put(fields, "desk", None)
        said = "put"
    except OSError:
        said = "refused"
    peers.save = save
    await fleet.give_back(fields)
    check(said == "refused" and (await ask(peers.get(peer.id))).get("id") == 7, "a registration that could not be written costs nothing", said)

    # Another row: one computer is one row, whichever way it was reached.
    tail = fleet.Peer(id="tail", name="desk", host="100.64.0.9", port=8790, token="old")
    peers.peers["tail"] = tail
    peers.save()
    fields = await fleet.register(code())
    try:
        peers.put(fields, "desk", None, replace="tail")
        said = "put"
    except link_peer.LinkPeerError as exc:
        said = exc.code
    check(said == "already_peer" and pem.exists(), "a second row for a computer already here is refused", said)
    await fleet.give_back(fields)
    gone = peers.remove(peer.id)
    await forwarder.sync()
    await fleet.retire(gone, None, peers)
    check(not pem.exists(), "a removed peer's key goes with it")
    fields = await fleet.register(code())
    peer, replaced = peers.put(fields, "desk", None, replace="tail")
    await forwarder.sync()
    check(peer.id == "tail" and replaced == tail and (await ask(peer)).get("id") == 7,
          "a computer on the tailnet becomes a linked one in its own row", (peer, replaced))

    # The port, and who holds it.
    check(forwarder.listening(peer), "the peer's port is ours")
    import dataclasses
    check(not forwarder.listening(dataclasses.replace(peer, token="new"))
          and not forwarder.listening(dataclasses.replace(peer, link={**peer.link, "fp": "0" * 64})),
          "but not for a credential or a door it does not serve yet")
    await forwarder.locals.pop(peer.id).close()
    with socket.socket() as squat:
        squat.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        squat.bind(("127.0.0.1", peer.port))
        squat.listen()
        await forwarder.sync()
        check(not forwarder.listening(peer), "and when somebody else holds it, we know")
    await forwarder.sync()
    check(forwarder.listening(peer) and (await ask(peer)).get("id") == 7, "it is taken back when it is free")

    # A door that answers nothing, and callers who do not wait for it.
    await door.close()
    await carrier.close()
    hole = await asyncio.start_server(lambda r, w: asyncio.sleep(60), "127.0.0.1", door.ports[0] if door.ports else 0)
    at = hole.sockets[0].getsockname()[1]
    forwarder.locals[peer.id].route = link_peer.Route(identity.fp, [f"127.0.0.1:{at}"])
    for _ in range(12):
        r, w = await asyncio.open_connection(peer.host, peer.port)
        w.write(get + b"Authorization: Bearer " + peer.token.encode() + b"\r\n\r\n")
        await w.drain()
        await asyncio.sleep(0.02)
        w.close()
    await asyncio.sleep(0.5)
    check(not forwarder.locals[peer.id]._open, "callers who gave up leave nothing behind", forwarder.locals[peer.id]._open)
    hole.close()
    forwarder.locals[peer.id].route = link_peer.Route(identity.fp, ["127.0.0.1:1"])
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    try:
        await fleet.dial(peer.host, peer.port, peer.token)
        said = "reached"
    except fleet.PeerError as exc:
        said = exc.code
    check(said == "peer_unreachable" and loop.time() - t0 < 2, "a peer whose door is gone is unreachable, and says so at once", (said, loop.time() - t0))

    peers.remove(peer.id)
    await forwarder.sync()
    check(not forwarder.locals, "a peer that is removed takes its port with it")
    server.should_exit = True
    await serving


asyncio.run(main())
shutil.rmtree(HOME, ignore_errors=True)
if failures:
    print(f"\n{len(failures)} failed")
    sys.exit(1)
print("\nall good")
