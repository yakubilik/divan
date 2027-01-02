"""A dev server on this computer's loopback, shown through the daemon's own door.

An agent prototyping a change runs `vite` or `next dev` on 127.0.0.1, and the
person it works for is not at this computer: "localhost" means nothing on their
phone. So the daemon answers `/preview/<port>/<path>` by passing the request on
to `http://127.0.0.1:<port>/<path>` and the answer back, streamed both ways,
WebSockets included (hot reload). See docs/PREVIEW.md.

Three things keep this from being a proxy to anything:

* only 127.0.0.1, and only a port in `preview_ports` (this macOS user's own
  hundred ports on a shared Mac, see `default_ports`);
* a browser cannot put a device token on the requests a page makes by itself,
  so access is a cookie: `divan preview PORT` or `preview.open` mints a ticket
  for one device, good once and for ten minutes, and opening the link trades it
  for an HttpOnly cookie scoped to `/preview/<port>/`. The device is looked up
  on every request, so revoking it ends its previews at once, and the device's
  door is the one the request must come in by: a tunnel device's cookie is good
  only through the tunnel, any other only off it, exactly as for its token;
* the daemon's own credentials never reach the dev server: a device token, the
  preview cookie, Cloudflare Access's cookie and header are taken off first;
* a preview is served on a hostname of its own, `preview_host`, never on the
  panel's (`HostGate`). The panel keeps device tokens in the browser's storage
  for its origin, and a previewed page runs any script its dependencies bring:
  on the panel's origin that script could read them and drive the person's
  agents. So the preview host answers nothing but `/preview/`, every other
  host refuses `/preview/`, and with no `preview_host` there are no previews.

The ticket and the cookie are signed with a key of their own beside the config
(`preview.key`), so the CLI can mint a ticket the running daemon accepts without
asking it. A ticket names when it was minted, and one minted before the daemon
started is refused: the list of tickets already used lives in memory, and a
restart must not make a used one good again.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
import secrets
import socket
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

from .security import Told

log = logging.getLogger("divan.preview")

#: How long a link is good for before it is opened, and how long the cookie
#: it is traded for lasts.
TICKET_TTL_S = 600
COOKIE_TTL_S = 12 * 3600
COOKIE = "divan_preview"
#: The query parameter a link carries its ticket in.
TICKET_PARAM = "divan_ticket"

#: RFC 7230 6.1, plus the two a proxy must never pass on either way.
HOP_BY_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
              "proxy-connection", "te", "trailer", "trailers", "transfer-encoding", "upgrade"}
#: Request headers the proxy writes itself, so a client's own are dropped.
OWN = {"host", "x-forwarded-prefix", "x-forwarded-proto", "x-forwarded-host", "x-forwarded-for"}


# ── which ports ───────────────────────────────────────────────────────────
def default_ports(uid: int | None = None) -> tuple[int, int] | None:
    """This macOS user's own hundred ports on a shared Mac: 20000 for uid 500,
    and a hundred more for every uid after it (the same rule the shared
    browser and the packet filter use). None where the rule gives no valid
    port, or there is no uid at all (Windows): set `preview_ports` by hand."""
    if uid is None:
        getuid = getattr(os, "getuid", None)
        if getuid is None:
            return None
        uid = getuid()
    lo = 20000 + (uid - 500) * 100
    hi = lo + 99
    if lo < 1024 or hi > 65535:
        return None
    return lo, hi


def parse_ports(text: str) -> tuple[int, int] | None:
    """`"LO-HI"` as a pair, or None for anything else. A typo closes the door
    rather than opening another one."""
    lo, sep, hi = str(text).strip().partition("-")
    if not sep or not lo.strip().isdigit() or not hi.strip().isdigit():
        return None
    a, b = int(lo), int(hi)
    if not 1 <= a <= b <= 65535:
        return None
    return a, b


def allowed_range(setting: str) -> tuple[int, int] | None:
    """The configured range, the default formula when nothing is configured."""
    if str(setting or "").strip():
        return parse_ports(setting)
    return default_ports()


def port_of(text: str, setting: str) -> int | None:
    """The port in a `/preview/<port>/` path, if it is one this daemon may reach."""
    # Only the plain spelling: `05173` would be a second prefix, and a second
    # cookie path, for the same port.
    if not text.isdigit() or len(text) > 5 or str(int(text)) != text:
        return None
    rng = allowed_range(setting)
    port = int(text)
    if rng is None or not rng[0] <= port <= rng[1]:
        return None
    return port


def listening(port: int, timeout: float = 0.5) -> bool:
    """Whether something answers on 127.0.0.1:<port> right now."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


def prefix(port: int) -> str:
    """The path a dev server on this port is served under, without the slash."""
    return f"/preview/{port}"


# ── tickets and cookies ───────────────────────────────────────────────────
def key_path(config_dir: Path) -> Path:
    return config_dir / "preview.key"


def load_key(path: Path) -> bytes:
    """The signing key, made once and kept 0600 beside the config. Created
    exclusively, so a CLI and a daemon starting together end up with one key."""
    for _ in range(3):
        try:
            key = path.read_bytes()
            if len(key) >= 32:
                return key
        except OSError:
            pass
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            # Another process is writing it; or it is short and broken.
            time.sleep(0.05)
            try:
                if len(path.read_bytes()) < 32:
                    path.unlink()
            except OSError:
                pass
            continue
        key = secrets.token_bytes(32)
        with os.fdopen(fd, "wb") as f:
            f.write(key)
        return key
    raise OSError(f"cannot make the preview key at {path}")


def _sign(key: bytes, kind: str, body: str) -> str:
    return hmac.new(key, f"{kind}:{body}".encode(), hashlib.sha256).hexdigest()


def _mode(keep: bool) -> str:
    return "k" if keep else "s"


def mint_ticket(key: bytes, port: int, device: str, now: float | None = None,
                keep: bool = False) -> str:
    """`<minted>.<port>.<mode>.<device, hex>.<nonce>.<signature>`. The mode is
    whether the dev server is asked for the path with `/preview/<port>` kept
    (`k`) or taken off (`s`): see `target`."""
    minted = int(now if now is not None else time.time())
    body = f"{minted}.{port}.{_mode(keep)}.{device.encode().hex()}.{secrets.token_hex(12)}"
    return f"{body}.{_sign(key, 'preview-ticket', body)}"


class Ticket(tuple):
    """(minted, port, keep, device id, nonce)."""

    minted = property(lambda self: self[0])
    port = property(lambda self: self[1])
    keep = property(lambda self: self[2])
    device = property(lambda self: self[3])
    nonce = property(lambda self: self[4])


def read_ticket(key: bytes, value: str, now: float | None = None) -> Ticket | None:
    """A ticket still within its ten minutes, or None for anything else.
    Whether it was used already is the caller's to know."""
    parts = value.split(".")
    if len(parts) != 6:
        return None
    minted, port, mode, dev, nonce, sig = parts
    if not hmac.compare_digest(_sign(key, "preview-ticket", ".".join(parts[:5])), sig):
        return None
    if not minted.isdigit() or not port.isdigit() or mode not in ("k", "s"):
        return None
    t = now if now is not None else time.time()
    if not int(minted) - 60 <= t < int(minted) + TICKET_TTL_S:
        return None
    try:
        return Ticket((int(minted), int(port), mode == "k", bytes.fromhex(dev).decode(), nonce))
    except ValueError:
        return None


def mint_cookie(key: bytes, port: int, device: str, now: float | None = None,
                keep: bool = False) -> str:
    """`<expiry>.<port>.<mode>.<device, hex>.<signature>`."""
    exp = int((now if now is not None else time.time()) + COOKIE_TTL_S)
    body = f"{exp}.{port}.{_mode(keep)}.{device.encode().hex()}"
    return f"{body}.{_sign(key, 'preview-cookie', body)}"


def read_cookie(key: bytes, value: str, port: int, now: float | None = None) -> tuple[str, bool] | None:
    """(device id, keep) of a cookie made for this port, or None."""
    parts = value.split(".")
    if len(parts) != 5:
        return None
    exp, p, mode, dev, sig = parts
    if not hmac.compare_digest(_sign(key, "preview-cookie", ".".join(parts[:4])), sig):
        return None
    if not exp.isdigit() or p != str(port) or mode not in ("k", "s"):
        return None
    if int(exp) <= (now if now is not None else time.time()):
        return None
    try:
        return bytes.fromhex(dev).decode(), mode == "k"
    except ValueError:
        return None


def target(scope, port_text: str, keep: bool) -> bytes:
    """The path and query the dev server is asked for, byte for byte as the
    browser sent them: with `/preview/<port>` taken off, or with it kept for a
    dev server that was started with it as its base path (Vite `--base`, Next
    `basePath`), which expects it on every request."""
    raw = scope.get("raw_path") or scope["path"].encode()
    qs = scope.get("query_string") or b""
    head = f"/preview/{port_text}".encode()
    if keep:
        path = raw
    else:
        path = raw[len(head):] if raw.startswith(head + b"/") else b"/"
    return path + (b"?" + qs if qs else b"")


class Used:
    """Ticket nonces already traded for a cookie, until their ticket would have
    expired anyway."""

    def __init__(self) -> None:
        self._until: dict[str, float] = {}

    def spend(self, nonce: str, minted: int, now: float) -> bool:
        """True the first time a nonce is spent, False every time after."""
        for n in [n for n, u in self._until.items() if u <= now]:
            del self._until[n]
        if nonce in self._until:
            return False
        self._until[nonce] = minted + TICKET_TTL_S + 60
        return True


# ── what crosses ──────────────────────────────────────────────────────────
def is_daemon_cookie(name: str) -> bool:
    """The preview cookie and Cloudflare Access's own (CF_Authorization,
    CF_AppSession, CF_Binding): none of them is the dev server's business."""
    return name == COOKIE or name.startswith("CF_")


def strip_cookie_header(value: str) -> str:
    kept = []
    for part in value.split(";"):
        name = part.split("=", 1)[0].strip()
        if name and not is_daemon_cookie(name):
            kept.append(part.strip())
    return "; ".join(kept)


def upstream_headers(items: list[tuple[str, str]], port: int, *, proto: str, host: str,
                     client: str | None, is_device_token,
                     preview_host: str = "") -> list[tuple[str, str]]:
    """The request's headers as the dev server gets them.

    Hop-by-hop headers go, and so does anything the daemon itself is let in
    by: a bearer that is a device token (`is_device_token`), the preview and
    Access cookies, Access's assertion header. `Host` becomes the dev server's
    own, because Vite and Next refuse a host they do not know; the browser's is
    in `X-Forwarded-Host`, with the prefix and the scheme beside it. An
    `Origin` that is the preview's own page is turned into the dev server's
    origin for the same reason, so a same-origin request still looks like one.
    The page is known by `host` or, behind a door that replaces `Host` with
    loopback (the shared Mac's), by an `Origin` on `preview_host`.
    """
    named = set()
    for k, v in items:
        if k.lower() == "connection":
            named |= {t.strip().lower() for t in v.split(",") if t.strip()}
    own_origin = f"{proto}://{host}"
    out: list[tuple[str, str]] = []
    for k, v in items:
        low = k.lower()
        if low in HOP_BY_HOP or low in named or low in OWN or low.startswith("cf-access-"):
            continue
        if low == "authorization":
            scheme, _, cred = v.partition(" ")
            if scheme.lower() == "bearer" and is_device_token(cred.strip()):
                continue
        if low == "cookie":
            v = strip_cookie_header(v)
            if not v:
                continue
        if low == "origin" and (v.rstrip("/") == own_origin
                                or (preview_host and is_host(origin_host(v), preview_host))):
            v = f"http://127.0.0.1:{port}"
        out.append((k, v))
    out += [("host", f"127.0.0.1:{port}"), ("x-forwarded-prefix", prefix(port)),
            ("x-forwarded-proto", proto), ("x-forwarded-host", host)]
    if client:
        out.append(("x-forwarded-for", client))
    return out


def rewrite_location(value: str, port: int) -> str:
    """A redirect the dev server sends, kept under its prefix.

    One to the dev server's own origin (`http://localhost:5173/login`) or to an
    absolute path (`/login`) is moved under `/preview/<port>`; a relative one is
    already under it, and one to anywhere else is left alone."""
    pre = prefix(port)
    parts = urlsplit(value)
    if parts.scheme in ("http", "https", "ws", "wss") and parts.netloc:
        if (parts.hostname or "") not in ("127.0.0.1", "localhost", "::1", "0.0.0.0") \
                or parts.port != port:
            return value
        path = parts.path or "/"
        rest = path + (f"?{parts.query}" if parts.query else "") + (f"#{parts.fragment}" if parts.fragment else "")
        return rest if path == pre or path.startswith(pre + "/") else pre + rest
    if value.startswith("/") and not value.startswith("//"):
        if value == pre or value.startswith(pre + "/") or value.startswith(pre + "?"):
            return value
        return pre + value
    return value


def rewrite_set_cookie(value: str, port: int) -> str | None:
    """A cookie the dev server sets, kept to its own prefix; None for one that
    would stand in for the daemon's own (the preview cookie, Access's)."""
    pre = prefix(port)
    head, *attrs = value.split(";")
    name = head.split("=", 1)[0].strip()
    if is_daemon_cookie(name):
        return None
    out = [head]
    for a in attrs:
        k, eq, v = a.strip().partition("=")
        if k.lower() == "path" and eq:
            p = v.strip()
            if p.startswith("/") and not (p == pre or p.startswith(pre + "/")):
                a = f" Path={pre}{p}"
        out.append(a)
    return ";".join(out)


def downstream_headers(items: list[tuple[str, str]], port: int) -> list[tuple[bytes, bytes]]:
    """The dev server's answer headers as the browser gets them."""
    named = set()
    for k, v in items:
        if k.lower() == "connection":
            named |= {t.strip().lower() for t in v.split(",") if t.strip()}
    out: list[tuple[bytes, bytes]] = []
    for k, v in items:
        low = k.lower()
        if low in HOP_BY_HOP or low in named:
            continue
        if low == "location":
            v = rewrite_location(v, port)
        elif low == "set-cookie":
            got = rewrite_set_cookie(v, port)
            if got is None:
                continue
            v = got
        out.append((low.encode("latin-1"), v.encode("latin-1")))
    return out


def clean_query(query: str) -> str:
    """The query without the ticket, for the address a redeemed link lands on."""
    pairs = [(k, v) for k, v in parse_qsl(query, keep_blank_values=True) if k != TICKET_PARAM]
    return urlencode(pairs)


#: How often a proxied WebSocket asks whether its device is still paired.
RECHECK_S = 2.0

#: Close codes a peer reports but no endpoint may send.
_UNSENDABLE = {1005, 1006, 1015}


async def pump_ws(client, upstream, still_paired) -> None:
    """Both directions of a proxied WebSocket until either end closes, or the
    device it was opened for is revoked (`still_paired`, asked every few
    seconds: a hot-reload socket stays open all day).

    `client` is Starlette's socket, `upstream` a `websockets` connection."""
    from starlette.websockets import WebSocketDisconnect
    import websockets

    async def up() -> None:
        try:
            while True:
                msg = await client.receive()
                if msg["type"] == "websocket.disconnect":
                    code = msg.get("code") or 1000
                    await upstream.close(code=1000 if code in _UNSENDABLE else code)
                    return
                if msg.get("text") is not None:
                    await upstream.send(msg["text"])
                elif msg.get("bytes") is not None:
                    await upstream.send(msg["bytes"])
        except (WebSocketDisconnect, websockets.ConnectionClosed):
            return

    async def down() -> None:
        try:
            async for data in upstream:
                if isinstance(data, str):
                    await client.send_text(data)
                else:
                    await client.send_bytes(data)
        except websockets.ConnectionClosed:
            pass

    async def paired() -> None:
        while still_paired():
            await asyncio.sleep(RECHECK_S)

    tasks = [asyncio.create_task(up()), asyncio.create_task(down()), asyncio.create_task(paired())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await upstream.close()
        code = upstream.close_code if tasks[1].done() and upstream.close_code else 1000
        try:
            await client.close(code=1000 if code in _UNSENDABLE else code)
        except Exception:  # noqa: BLE001 - the browser already went
            pass


# ── whose origin ──────────────────────────────────────────────────────────
def _host_port(value: str) -> tuple[str, int | None]:
    """`name`, `name:port`, `[v6]:port` as (lowercase name, port or None)."""
    v = str(value or "").strip().lower()
    port: int | None = None
    if v.startswith("["):
        name, _, rest = v[1:].partition("]")
        if rest.startswith(":") and rest[1:].isdigit():
            port = int(rest[1:])
    elif v.count(":") == 1:
        name, _, p = v.partition(":")
        if p.isdigit():
            port = int(p)
    else:
        name = v
    return name.rstrip("."), port


def is_host(value: str | None, setting: str) -> bool:
    """Whether a `Host` value names the preview host. A setting without a port
    matches the name on any port; one with a port, only that port."""
    want, want_port = _host_port(setting)
    if not want or not value:
        return False
    name, port = _host_port(value)
    return name == want and (want_port is None or port == want_port)


def origin_host(origin: str | None) -> str | None:
    """The `host[:port]` of an `Origin` header, or None."""
    if not origin or origin == "null":
        return None
    try:
        parts = urlsplit(origin)
    except ValueError:
        return None
    return parts.netloc or None


def is_preview_path(path: str) -> bool:
    return path == "/preview" or path.startswith("/preview/")


def origin_for(setting: str, tunnel: bool, daemon_port: int) -> str | None:
    """Where a link to a preview opens: `https://<preview_host>` through the
    tunnel, `http://<preview_host>:<daemon port>` off it (unless the setting
    names its own port). None while `preview_host` is empty."""
    raw = str(setting or "").strip().rstrip("/")
    if not raw:
        return None
    name, port = _host_port(raw)
    if not name:
        return None
    host = f"[{name}]" if ":" in name else name
    if tunnel:
        return f"https://{host}" + (f":{port}" if port else "")
    return f"http://{host}:{port or daemon_port}"


class HostGate:
    """Keep previews and the panel on two origins (docs/PREVIEW.md).

    A request is the preview host's when its `Host` is `preview_host`, or when
    it carries an `Origin` on that host: a page under preview names itself in
    every WebSocket handshake and every cross-origin call it makes, and a
    proxy in front (the tunnel's door on a shared Mac) may rewrite `Host` on a
    WebSocket but not the browser's `Origin`. Such a request gets nothing but
    `/preview/`: not the panel, its assets, `/ws`, `/files`, `/upload`,
    `/screen.jpg`, nor anything else. Every other request gets everything but
    `/preview/`, which is refused there, and refused everywhere while
    `preview_host` is empty.

    Pure ASGI like `TunnelGate`, so a WebSocket is held to it too.
    """

    def __init__(self, app, cfg) -> None:
        self.app = app
        self.cfg = cfg
        self._told = Told()

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        self.cfg.refresh_preview_host()
        setting = self.cfg.preview_host
        host = origin = None
        for name, value in scope.get("headers") or []:
            low = name.lower()
            if low == b"host":
                host = value.decode("latin-1")
            elif low == b"origin":
                origin = value.decode("latin-1")
        by_host = is_host(host, setting)
        by_origin = is_host(origin_host(origin), setting)
        wanted = is_preview_path(scope.get("path") or "")
        if wanted and (by_host or (by_origin and scope["type"] == "websocket")):
            await self.app(scope, receive, send)
            return
        if not wanted and not by_host and not by_origin:
            await self.app(scope, receive, send)
            return
        if wanted:
            why = ("previews are off: set preview_host in config.toml (docs/PREVIEW.md)"
                   if not str(setting or "").strip() else "previews are served on their own host only")
        else:
            why = "this host serves previews only"
            self._told(f"{host}", "request for %s on the preview host refused", scope.get("path"))
        await refuse(scope, send, 403, why)


async def refuse(scope, send, status: int, text: str) -> None:
    """A plain one-line refusal, or a WebSocket closed before its handshake."""
    if scope["type"] == "websocket":
        await send({"type": "websocket.close", "code": 1008})
        return
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"text/plain; charset=utf-8"),
                            (b"cache-control", b"no-store")]})
    await send({"type": "http.response.body", "body": (text + "\n").encode()})
