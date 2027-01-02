"""The machines this daemon speaks for: a shared directory and a gateway.

A browser on the panel's HTTPS address can only open secure sockets to that
same address. Every other computer on the tailnet answers plain `ws://` on a
`100.x` address, which such a page is not allowed to dial — so the panel
behind the tunnel could only ever see the computer that served it, and each
browser kept its own list of computers besides.

So the computer that serves the panel keeps the list, and reaches the others on
the browser's behalf. A peer is registered once, explicitly, with a pairing
link its own `divan pair` printed; the link's token becomes this daemon's
credential on that computer and never leaves this file again. A browser asks
`fleet.list` for the names and addresses, and opens `/peer/<id>/ws` on the
page's own origin with its own token. That token is checked here exactly as a
token on `/ws` is — the same doors, the same tunnel lock, the same Access
sign-in — and the socket is relayed to the peer with the peer's credential.

What a peer is not: any computer that happens to be on the tailnet. Nothing
here discovers anything. A computer is a Divan machine because somebody pasted
its pairing link.

Credentials live in `peers.json` next to config.toml, readable by this user
only. No answer to a client carries one: `public()` is the only shape a peer is
ever sent in.
"""
from __future__ import annotations

import asyncio
import inspect
import ipaddress
import json
import logging
import os
import re
import secrets
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import websockets

from . import link_peer, utf8

log = logging.getLogger("rac.fleet")

#: How long dialling a peer may take before it counts as unreachable. A peer
#: that is asleep should not hold a browser's socket open for a minute.
CONNECT_TIMEOUT_S = 6.0
#: How long a peer has to answer the one request a registration makes.
ANSWER_TIMEOUT_S = 15.0
#: Messages from a daemon can be a whole chat's history; the websockets
#: library's default of 1 MiB would cut a long one off.
MAX_MESSAGE = 64 * 1024 * 1024

#: Requests a browser may not send a peer through the gateway. The credential
#: is this daemon's, shared by every browser that may use it: one tab revoking
#: it would take the computer away from all of them, and is what
#: `fleet.remove` is for.
BLOCKED = {
    "device.revoke_self": "unpair this computer from the machine list instead",
    # A sign-in is a bearer credential, moved from the phone over the tailnet
    # (move-signin). The panel never asks for one, and a browser holding the
    # gateway is no reason for a peer's login to leave that computer.
    "account.export": "a sign-in is moved from the phone, not through the gateway",
    "account.import": "a sign-in is moved from the phone, not through the gateway",
    "account.transfer_cleanup": "a sign-in is moved from the phone, not through the gateway",
}
# Keyed the way the peer finds a handler (`Server._dispatch`: "h_" + the type
# with every "." made "_"), so that `account_export` is the request
# `account.export` is: matched by its spelling, it went through.
_BLOCKED_HANDLERS = {k.replace(".", "_"): v for k, v in BLOCKED.items()}


class PeerError(Exception):
    """A peer that could not be registered or reached, with a stable code."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass
class Peer:
    id: str
    name: str
    host: str
    port: int
    token: str
    # The device id the peer gave this credential, so `fleet.remove` and its
    # own `devices` list can be matched up.
    device_id: str | None = None
    # Whose credential this is: the person whose device registered it. Only
    # that person's devices may see or use it. None on a computer with nobody
    # listed in `people`, where everybody is the one person.
    owner: str | None = None
    created_at: float = field(default_factory=time.time)
    # Set for a computer reached through its link door (link_peer.py): the pin
    # of its certificate and where the door is. `host` and `port` are then a
    # port on loopback, which this daemon keeps open and the door is behind.
    link: dict | None = None

    @property
    def addr(self) -> str:
        route = link_peer.Route.of(self.link)
        return route.label if route else f"{self.host}:{self.port}"

    def public(self) -> dict:
        """What a client is told about this peer. Never the token."""
        return {"id": self.id, "name": self.name, "host": self.host, "port": self.port,
                "addr": self.addr, "owner": self.owner}


def clean_name(raw: object, fallback: str = "") -> str:
    """A computer's name as printable UTF-8 text of at most 80 characters."""
    for candidate in (raw, fallback):
        cleaned = "".join(c for c in utf8.text(str(candidate or "")) if c.isprintable())
        cleaned = " ".join(cleaned.split())[:80]
        if cleaned:
            return cleaned
    return "Computer"


def parse_link(link: str) -> dict:
    """The fields of a pairing link, its QR JSON, or a panel `#t=` link.

    Raises PeerError("bad_link") for anything else. Validates the address
    shape too, so nothing below has to: an IP or a hostname, and a port.
    """
    text = (link or "").strip()
    if not text:
        raise PeerError("bad_link", "that is not a pairing link")
    fields: dict = {}
    try:
        j = json.loads(text)
        if isinstance(j, dict):
            fields = {k: j.get(k) for k in ("host", "port", "token", "name", "device_id")}
    except ValueError:
        parts = urlsplit(text)
        q = {k: v[0] for k, v in parse_qs(parts.query).items() if v}
        if parts.fragment and "t=" in parts.fragment:
            f = {k: v[0] for k, v in parse_qs(parts.fragment).items() if v}
            q = {"token": f.get("t"), "host": f.get("h"), "port": f.get("p"),
                 "name": f.get("n"), "device_id": f.get("d")}
            # `web` prints only the token and the device: the rest is the URL's own.
            if parts.scheme in ("http", "https"):
                try:
                    own = parts.port or {"https": 443, "http": 80}[parts.scheme]
                except ValueError:
                    raise PeerError("bad_link", "that is not a pairing link") from None
                q["host"], q["port"] = q["host"] or parts.hostname, q["port"] or own
        fields = {k: q.get(k) for k in ("host", "port", "token", "name", "device_id")}
    host = str(fields.get("host") or "").strip()
    token = str(fields.get("token") or "").strip()
    try:
        port = int(fields.get("port") or 8790)
    except (TypeError, ValueError):
        port = 0
    if not host or not token or not (0 < port < 65536):
        raise PeerError("bad_link", "that is not a pairing link")
    if not _host_ok(host):
        raise PeerError("bad_link", "the address in that link is not one a computer answers on")
    return {"host": host, "port": port, "token": token,
            "name": clean_name(fields.get("name"), host),
            "device_id": (str(fields["device_id"])[:40] if fields.get("device_id") else None)}


def _host_ok(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    labels = host.split(".")
    return len(host) <= 253 and all(
        0 < len(x) <= 63 and x.replace("-", "").isalnum() and not x.startswith("-")
        for x in labels)


def _base(host: str, port: int, secure: str, plain: str) -> str:
    """A peer on 443 is behind a Cloudflare tunnel of its own (a computer that
    cannot join the tailnet, 25 Nov 2026), and the tunnel speaks only TLS."""
    authority = f"[{host}]" if ":" in host else host
    return f"{secure}://{authority}" if port == 443 else f"{plain}://{authority}:{port}"


def upstream_url(peer: Peer) -> str:
    return _base(peer.host, peer.port, "wss", "ws") + "/ws"


def http_base(peer: Peer) -> str:
    return _base(peer.host, peer.port, "https", "http")


def auth_headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


#: websockets 15 looks for a proxy by itself; before that there is none to refuse.
_PROXY_ARG = "proxy" in inspect.signature(websockets.connect).parameters


async def dial(host: str, port: int, token: str, once: bool = False):
    """An open, authenticated socket to a peer, or PeerError.

    The token goes in a header rather than the query string, so it is not in
    any access log on the way. A peer that refuses it closes with 4401 straight
    after accepting; that is waited for here, so a socket handed back is one
    that was let in. `once` says it is a socket for one request (the server's
    `ws_endpoint`), so the peer does not write it down as a device coming and
    going.
    """
    uri = _base(host, port, "wss", "ws") + "/ws" + ("?once=1" if once else "")
    # A linked peer's port is on this machine, and so is never a proxy's to dial.
    direct = {"proxy": None} if _loopback(host) and _PROXY_ARG else {}
    try:
        ws = await asyncio.wait_for(
            websockets.connect(uri, additional_headers=auth_headers(token),
                               max_size=MAX_MESSAGE, open_timeout=CONNECT_TIMEOUT_S, **direct),
            CONNECT_TIMEOUT_S + 1)
    except Exception as exc:
        raise PeerError("peer_unreachable", f"{host}:{port} did not answer") from exc
    # Every accepted connection opens with `host.status`; a refused one closes.
    try:
        first = await asyncio.wait_for(ws.recv(), ANSWER_TIMEOUT_S)
    except Exception as exc:
        code = getattr(getattr(exc, "rcvd", None), "code", None)
        await _close(ws)
        if code in (4401, 1008):
            raise PeerError("peer_refused", f"{host}:{port} refused the credential") from exc
        raise PeerError("peer_unreachable", f"{host}:{port} did not answer") from exc
    return ws, first


async def dial_talk(peer: Peer):
    """An open socket to a peer's `/talk` (docs/PROTOCOL.md), or PeerError. The
    peer says nothing on it before its `hello`, so a credential it refuses is
    a socket that closes, not an error here."""
    uri = _base(peer.host, peer.port, "wss", "ws") + "/talk"
    direct = {"proxy": None} if _loopback(peer.host) and _PROXY_ARG else {}
    try:
        return await asyncio.wait_for(
            # Audio a frame at a time: compressing it costs more than it saves.
            websockets.connect(uri, additional_headers=auth_headers(peer.token), compression=None,
                               max_size=1 << 20, open_timeout=CONNECT_TIMEOUT_S, **direct),
            CONNECT_TIMEOUT_S + 1)
    except Exception as exc:
        raise PeerError("peer_unreachable", f"{peer.host}:{peer.port} did not answer") from exc


class Backoff:
    """When each peer may be dialled again, after the dials it did not answer.

    Every browser socket to a peer used to be a dial of its own, and the
    browser's retry ladder ends at one every fifteen seconds, per tab: a
    computer that was asleep all day was dialled thousands of times, each one
    waiting out CONNECT_TIMEOUT_S and writing a line (795 lines a day for one
    Windows peer, 5 Dec 2026). Now a peer that did not answer is not dialled
    again for FIRST_S, then twice that after every further miss, up to CAP_S;
    a socket asked for meanwhile is declined at once, as the dial would have
    been. One answer starts it from nothing again.

    `failed` and `answered` say whether the peer's state changed, so the
    caller writes one line when a peer goes and one when it comes back, not
    one per attempt.
    """

    FIRST_S = 2.0
    CAP_S = 120.0

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.clock = clock
        #: peer id -> (dials missed in a row, the last one's code, not before)
        self._down: dict[str, tuple[int, str, float]] = {}

    def wait(self, pid: str) -> float:
        """Seconds until the peer may be dialled; 0 when it may be now."""
        down = self._down.get(pid)
        return max(0.0, down[2] - self.clock()) if down else 0.0

    def delay(self, pid: str) -> float:
        """How long the peer is left alone after its latest miss."""
        down = self._down.get(pid)
        return min(self.CAP_S, self.FIRST_S * 2 ** (down[0] - 1)) if down else 0.0

    def failed(self, pid: str, code: str) -> bool:
        """A dial was not answered. True when that is news: the peer was
        answering, or is now failing in another way."""
        misses, was, _ = self._down.get(pid, (0, "", 0.0))
        misses += 1
        self._down[pid] = (misses, code, self.clock() + min(self.CAP_S, self.FIRST_S * 2 ** (misses - 1)))
        return misses == 1 or code != was

    def answered(self, pid: str) -> int:
        """A dial was answered. How many had not been before it: 0 when the
        peer was answering already, and there is nothing to say."""
        down = self._down.pop(pid, None)
        return down[0] if down else 0

    def misses(self, pid: str) -> int:
        down = self._down.get(pid)
        return down[0] if down else 0


class Spares:
    """Sockets to peers whose browser left, kept a moment for its next one.

    The gateway opens a socket to the peer for every socket a browser opens,
    and closed it the moment the browser's went. A browser that comes straight
    back (a reload, a second mount, a retry) made the peer see a device that
    connected and left within a second, never having sent a ping: 98 such
    sessions in a day on one computer (5 Dec 2026). Worse, the panel gives up
    on a handshake after five seconds and the gateway's dial may take longer:
    the socket it then opened had nobody to hand it to, was dropped at once,
    and the browser's next try dialled again.

    So a socket whose browser left while the peer was still there is held for
    KEEP_S, under the browser device and the credential it was opened with,
    and that device's next socket to the same peer takes it instead of
    dialling. Only a socket the peer itself is still holding open is handed
    out; one that has closed meanwhile is dropped, and a new dial made.
    """

    KEEP_S = 30.0
    #: Held per browser device and peer: a few tabs reloading at once.
    PER_KEY = 4

    def __init__(self):
        #: key -> [(socket, its first message, the timer that closes it, its loop)]
        self._held: dict[tuple, list[tuple]] = {}
        #: Closes in flight, held so that they are not collected.
        self._closing: set[asyncio.Task] = set()

    @staticmethod
    def key(peer: "Peer", device_id: str) -> tuple:
        return (peer.id, peer.host, peer.port, peer.token, device_id)

    def _drop(self, ws) -> None:
        task = asyncio.ensure_future(_close(ws))
        self._closing.add(task)
        task.add_done_callback(self._closing.discard)

    def put(self, key: tuple, ws, first) -> None:
        if not _open(ws):
            self._drop(ws)
            return
        held = self._held.setdefault(key, [])
        while len(held) >= self.PER_KEY:
            old, _, timer, _ = held.pop(0)
            timer.cancel()
            self._drop(old)
        loop = asyncio.get_running_loop()
        held.append((ws, first, loop.call_later(self.KEEP_S, self._expire, key, ws), loop))

    def take(self, key: tuple):
        """(socket, its first message) held for this key, or None."""
        held = self._held.pop(key, [])
        loop = asyncio.get_running_loop()
        while held:
            ws, first, timer, owner = held.pop()
            # A socket belongs to the loop that opened it; a test client runs
            # each connection on a loop of its own, gone by the next one.
            if owner is not loop:
                continue
            timer.cancel()
            if _open(ws):
                if held:
                    self._held[key] = held
                return ws, first
            self._drop(ws)
        return None

    def _expire(self, key: tuple, ws) -> None:
        held = [h for h in self._held.get(key, []) if h[0] is not ws]
        if held:
            self._held[key] = held
        else:
            self._held.pop(key, None)
        self._drop(ws)

    def __len__(self) -> int:
        return sum(len(v) for v in self._held.values())


#: Requests that tie something on the peer to the socket that asked: a
#: terminal, a sign-in, an install in progress, a mouse button held on its
#: screen (released when that socket closes). A socket that carried one is
#: not handed to another browser.
_BOUND = ("term.", "term_", "account.login", "account_login", "tool.install", "tool_install",
          "screen.input", "screen_input")
#: An answer, as a daemon writes it (`Server._dispatch`): its id comes first.
_ANSWER = re.compile(r'\{"id": (-?\d{1,18}|"[^"\\]{0,80}")[,}]')


def request_id(raw: str) -> str | None:
    """The id of a request on its way to a peer, as an answer will spell it;
    None for one that is not an object with an id."""
    try:
        req = json.loads(raw)
    except ValueError:
        return None
    rid = req.get("id") if isinstance(req, dict) else None
    if not isinstance(rid, (int, str)) or isinstance(rid, bool):
        return None
    return json.dumps(rid, ensure_ascii=False)


def answer_id(raw: str) -> str | None:
    """The id of an answer from a peer, read off its start: an event, or a
    message of any other shape, has none. Not parsed whole: a chat's history
    is megabytes."""
    m = _ANSWER.match(raw[:128])
    return m[1] if m else None


def binds(raw: str) -> bool:
    """Whether a request ties something on the peer to its socket."""
    try:
        typ = json.loads(raw).get("type")
    except (ValueError, AttributeError):
        return False
    return isinstance(typ, str) and typ.startswith(_BOUND)


def _open(ws) -> bool:
    """Whether a socket to a peer is still open both ways."""
    return getattr(ws, "close_code", 0) is None


async def register(text: str, self_fp: str = "") -> dict:
    """What a pairing link leads to: the fields `Directory.put` takes, with
    `info`, the computer's own word about itself. Nothing is written yet.

    For a link-door code (`divan pair --link`) the code is spent here, and
    `pem` is the key and certificate to keep once the peer is registered.
    `self_fp` is this computer's own pin, so that its own code is not spent.
    """
    linked = link_peer.parse(text)
    if linked is None:
        fields = parse_link(text)
        return {**fields, "info": await probe(fields["host"], fields["port"], fields["token"])}
    route, code, name = linked
    if self_fp and route.fp == self_fp:
        raise PeerError("peer_is_self", "that link is for this computer")
    try:
        answer, pem = await link_peer.pair(route, code)
    except link_peer.LinkPeerError as exc:
        raise PeerError(exc.code, str(exc)) from exc
    fields = {"host": "127.0.0.1", "port": 0, "token": str(answer["token"]), "name": name or route.label,
              "device_id": str(answer.get("device_id") or "")[:40] or None,
              "link": route.as_dict(), "pem": pem}
    try:
        async with link_peer.reach("", 0, fields["token"], fields["link"], pem) as (host, port):
            fields["info"] = await probe(host, port, fields["token"])
    except BaseException:
        await give_back(fields)
        raise
    return fields


def pin_of(text: str) -> str:
    """The pin in a link-door code, before it is spent. Empty for other links."""
    linked = link_peer.parse(text)
    return linked[0].fp if linked else ""


async def give_back(fields: dict) -> None:
    """A code was spent and nothing came of it: the device it made over there
    goes. Nothing to do for an ordinary link, whose credential was not made here."""
    if fields.get("pem"):
        await revoke(Peer(id="", name="", host=fields["host"], port=fields["port"], token=fields["token"],
                          link=fields["link"]), fields["pem"])


async def retire(old: Peer, pem: bytes | None, directory: "Directory") -> None:
    """A credential that was replaced or removed: revoked, and then the key it
    was shown with, unless a row still uses that."""
    await revoke(old, pem)
    fp = (old.link or {}).get("fp")
    if fp and not any((p.link or {}).get("fp") == fp for p in directory.all()):
        link_peer.forget(fp)


async def probe(host: str, port: int, token: str) -> dict:
    """Prove a credential works, and learn the computer's own name."""
    ws, first = await dial(host, port, token)
    try:
        try:
            msg = json.loads(first)
        except ValueError:
            msg = {}
        if msg.get("event") != "host.status":
            raise PeerError("peer_unreachable", f"{host}:{port} is not a Divan computer")
        return msg.get("data") or {}
    finally:
        await _close(ws)


async def revoke(peer: Peer, pem: bytes | None = None) -> bool:
    """Tell the peer to forget this daemon's credential. Best effort. `pem` is
    the pair it was reached with, when that has been replaced since."""
    try:
        async with link_peer.reach(peer.host, peer.port, peer.token, peer.link, pem) as (host, port):
            ws, _ = await dial(host, port, peer.token)
            try:
                await ws.send(json.dumps({"id": 1, "type": "device.revoke_self", "data": {}}))
                while True:
                    msg = json.loads(await asyncio.wait_for(ws.recv(), ANSWER_TIMEOUT_S))
                    if msg.get("id") == 1:
                        return msg.get("type") == "ok"
            finally:
                await _close(ws)
    except Exception:
        return False


async def _close(ws) -> None:
    try:
        await ws.close()
    except Exception:
        pass


def filter_request(raw: str) -> tuple[str | None, dict | None]:
    """A browser's message on its way to a peer.

    Returns what to forward (or None) and, for a request that is answered here
    instead, the answer. `hello` loses its `device_name`: the peer's device is
    this daemon's credential, and every tab renaming it after itself would make
    the peer's device list say whichever tab spoke last.
    """
    try:
        req = json.loads(raw)
    except ValueError:
        return raw, None
    if not isinstance(req, dict):
        return raw, None
    typ = req.get("type", "")
    if not isinstance(typ, str):
        return None, {"id": req.get("id"), "type": "error", "data": {
            "code": "bad_request", "message": "a request is an object with a string type"}}
    blocked = _BLOCKED_HANDLERS.get(typ.replace(".", "_"))
    if blocked is not None:
        return None, {"id": req.get("id"), "type": "error",
                      "data": {"code": "forbidden", "message": blocked}}
    if typ == "hello" and isinstance(req.get("data"), dict) and "device_name" in req["data"]:
        req = {**req, "data": {k: v for k, v in req["data"].items() if k != "device_name"}}
        return json.dumps(req), None
    return raw, None


class Directory:
    """`peers.json`: the registered peers, with their credentials.

    Re-read when the file changes under the daemon, so `divan peer add` from a
    shell takes effect without a restart, the way `divan pair` does.
    """

    def __init__(self, path: Path):
        self.path = Path(path)
        self.peers: dict[str, Peer] = {}
        self._mtime: int | None = None
        self.reload()

    def _stat(self) -> int | None:
        try:
            return self.path.stat().st_mtime_ns
        except OSError:
            return None

    def reload(self) -> None:
        mtime = self._stat()
        if mtime == self._mtime:
            return
        self._mtime = mtime
        if mtime is None:
            self.peers = {}
            return
        try:
            raw = json.loads(self.path.read_text())
        except (OSError, ValueError):
            log.warning("peers.json could not be read; keeping the peers already known")
            return
        known = Peer.__dataclass_fields__
        peers = {}
        for pid, p in (raw.get("peers") or {}).items():
            if isinstance(p, dict):
                try:
                    item = {k: v for k, v in p.items() if k in known and k != "id"}
                    if "name" in item:
                        item["name"] = clean_name(item["name"], str(item.get("host") or ""))
                    peers[pid] = Peer(id=pid, **item)
                except TypeError:
                    continue
        self.peers = peers

    def save(self) -> None:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        data = {"peers": {p.id: {k: v for k, v in asdict(p).items() if k != "id"}
                          for p in self.peers.values()}}
        tmp = self.path.with_suffix(".tmp")
        # Created private rather than chmod'ed after: there is no moment the
        # credentials sit in a file somebody else could read.
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=1)
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        tmp.replace(self.path)
        self._mtime = self._stat()

    def all(self) -> list[Peer]:
        self.reload()
        return sorted(self.peers.values(), key=lambda p: p.created_at)

    def get(self, pid: str) -> Peer | None:
        self.reload()
        return self.peers.get(pid)

    def match(self, fields: dict) -> Peer | None:
        """The row these fields are for: by the pin for a linked computer, whose
        address says nothing, and by the address for any other."""
        route = link_peer.Route.of(fields.get("link"))
        for p in self.all():
            if route is not None:
                if (p.link or {}).get("fp") == route.fp:
                    return p
            elif not p.link and (p.host, p.port) == (fields["host"], fields["port"]):
                return p
        return None

    def put(self, fields: dict, name: str, owner: str | None, base: int = 8790,
            replace: str | None = None) -> tuple[Peer, Peer | None]:
        """Register a peer, or replace the credential of the one that is it.

        One computer is one row: pairing it again swaps the credential and
        keeps the id, so a browser already showing it keeps showing one row.
        `replace` names the row when nothing else would: a computer that was
        reached one way and is now reached another. Returns the peer and the
        one it replaced, whose credential the caller should revoke.
        """
        same = self.match(fields)
        old = self.get(replace) if replace else same
        if replace and same is not None and same.id != replace:
            raise link_peer.LinkPeerError("already_peer", f"that computer is already here, as {same.name} ({same.id})")
        port = fields["port"]
        if fields.get("link"):
            port = old.port if old and old.link else link_peer.free_port(
                base, {p.port for p in self.peers.values() if p.link})
        name = clean_name(name, fields.get("name") or f"{fields['host']}:{fields['port']}")
        peer = Peer(id=old.id if old else secrets.token_hex(6), name=name,
                    host=fields["host"], port=port, token=fields["token"],
                    device_id=fields.get("device_id"), owner=owner if not old else old.owner,
                    created_at=old.created_at if old else time.time(), link=fields.get("link"))
        was = None
        if fields.get("pem"):
            path = link_peer.pem_path(fields["link"]["fp"])
            was = path.read_bytes() if path.exists() else None
            link_peer.keep(fields["link"]["fp"], fields["pem"])
        self.peers[peer.id] = peer
        try:
            self.save()
        except OSError:
            # Not written down, so not so: the row and the key there were.
            self.peers.pop(peer.id)
            if old is not None:
                self.peers[old.id] = old
            if was is not None:
                link_peer.keep(fields["link"]["fp"], was)
            elif fields.get("pem"):
                link_peer.forget(fields["link"]["fp"])
            raise
        return peer, (old if old and old.token != peer.token else None)

    def remove(self, pid: str) -> Peer | None:
        self.reload()
        gone = self.peers.pop(pid, None)
        if gone is not None:
            self.save()
        return gone
