"""A peer's board on the gateway's separate Plane origin.

Only registered peers can be selected. A signed pass binds the selection to a
paired device; the peer authenticates the gateway's own credential on every
request and applies its usual Plane session and work-item rules.
"""
import asyncio
from collections import OrderedDict
import hmac
import json
import re
import time
from http.cookiejar import DefaultCookiePolicy
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit

import httpx
from starlette.exceptions import HTTPException
from starlette.responses import Response

from . import fleet, plane_gateway as gw
from .security import TunnelGate, forged_peer

COOKIE = "divan_peer_plane"
TICKET_COOKIE_PREFIX = "divan_peer_ticket_"
PASS_COOKIE_PREFIX = "divan_peer_pass_"
PARAM = "divan_peer_pass"
CONTEXT = "divan_peer_context"

_PEER_CACHE_SKIP = {
    b"cache-control", b"expires", b"cdn-cache-control",
    b"cloudflare-cdn-cache-control", b"surrogate-control",
    b"service-worker-allowed", b"clear-site-data",
}
_REDIRECT_STATUSES = {301, 302, 303, 307, 308}
_CODE_STYLE_EXTS = (".js", ".mjs", ".cjs", ".css")
_SUBRESOURCE_EXTS = (
    ".js", ".mjs", ".cjs", ".css", ".map", ".wasm",
    ".woff2", ".woff", ".ttf", ".otf", ".eot",
    ".svg", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif", ".ico", ".cur",
    ".mp4", ".webm", ".ogg", ".mp3", ".wav",
)
_NON_SUBRESOURCE_DESTS = {"document", "iframe", "frame", "object", "embed"}
_HTML_ASSET_RE = re.compile(
    r"""(?:src|href)\s*=\s*["'](/[^"'?#\s]+\.(?:js|mjs|cjs|css))(?:\?[^"']*)?["']""",
    re.IGNORECASE,
)


def _pin_location(location: str, public_origin: str, ctx: str) -> str:
    """Carry the board selector across same-origin redirects from Plane."""
    if not location or not ctx or location.startswith(("\\\\", "/\\")):
        return location
    loc = urlsplit(location)
    pub = urlsplit(public_origin)
    if loc.scheme:
        if (loc.scheme.lower(), loc.netloc.lower()) != (pub.scheme.lower(), pub.netloc.lower()):
            return location
        prefix = f"{loc.scheme}://{loc.netloc}"
        path = loc.path or "/"
    elif loc.netloc:
        if loc.netloc.lower() != pub.netloc.lower():
            return location
        prefix = f"//{loc.netloc}"
        path = loc.path or "/"
    else:
        prefix = ""
        path = loc.path
    q = [(k, v) for k, v in parse_qsl(loc.query, keep_blank_values=True) if k != CONTEXT]
    q.append((CONTEXT, ctx))
    frag = f"#{loc.fragment}" if loc.fragment else ""
    return f"{prefix}{path}?{urlencode(q)}{frag}"


def ticket_cookie(peer_id: str) -> str:
    return TICKET_COOKIE_PREFIX + peer_id


def pass_cookie(peer_id: str) -> str:
    return PASS_COOKIE_PREFIX + peer_id


def context_for(key: bytes, target: str, pass_value: str) -> str:
    """A non-bearer document selector bound to an HttpOnly pass cookie."""
    return f"{target}.{gw._sign(key, f'board-context:{target}:{pass_value}')[:32]}"


def pin_page(page, value):
    # Each document retains its own target when another tab opens a different
    # board at the shared gateway origin. Only a non-bearer selector is placed
    # in the document; the pass itself stays in an HttpOnly cookie.
    script = r"""<script data-divan-peer>
(() => {
  const pass = PASS_VALUE, param = 'divan_peer_context';
  function url(value) {
    const u = new URL(value, location.href);
    if (u.host === location.host && ['http:', 'https:', 'ws:', 'wss:'].includes(u.protocol)) u.searchParams.set(param, pass);
    return u.href;
  }
  const fetch = window.fetch;
  window.fetch = function(input, options) {
    const at = new URL(input instanceof Request ? input.url : input, location.href);
    if (at.origin !== location.origin) return fetch.call(this, input, options);
    const req = new Request(input, options), headers = new Headers(req.headers);
    headers.set('x-divan-board-pass', pass);
    return fetch.call(this, new Request(req, { headers }));
  };
  const open = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function(method, at, ...args) { return open.call(this, method, url(at), ...args); };
  const Socket = window.WebSocket;
  window.WebSocket = class extends Socket { constructor(at, ...args) { super(url(at), ...args); } };
  for (const name of ['pushState', 'replaceState']) {
    const original = history[name];
    history[name] = function(state, title, at) { return original.call(this, state, title, at == null ? at : url(at)); };
  }
  history.replaceState(history.state, '', url(location.href));
  document.addEventListener('click', e => {
    const a = e.target.closest?.('a[href]');
    if (a) a.href = url(a.href);
  }, true);
  document.addEventListener('submit', e => { e.target.action = url(e.target.action || location.href); }, true);
})();
</script>""".replace("PASS_VALUE", json.dumps(value))
    return page.replace("<head>", "<head>" + script, 1) if "<head>" in page else script + page


def ticket(server, peer_id, device_id, *, email: str | None = None, nonce: str = ""):
    return gw._mint(server.plane_key, "peer-ticket", peer_id, device_id, gw.TICKET_TTL_S, None,
                    email=email, nonce=nonce)


def _has_dot_segment(raw_path: bytes, decoded_path: str) -> bool:
    if b"\\" in raw_path or "\\" in decoded_path or b"\x00" in raw_path or "\x00" in decoded_path:
        return True
    if any(seg in (b".", b"..") for seg in raw_path.split(b"/")):
        return True
    if any(seg in (".", "..") for seg in decoded_path.split("/")):
        return True
    once = unquote(raw_path.decode("latin-1"))
    twice = unquote(once)
    for text in (once, twice):
        if "\\" in text or "\x00" in text or any(seg in (".", "..") for seg in text.split("/")):
            return True
    return False


def _forward_url(base_url: httpx.URL, scope) -> tuple[httpx.URL, bytes] | None:
    raw_path = scope.get("raw_path") or scope["path"].encode("latin-1")
    if _has_dot_segment(raw_path, scope.get("path", "")):
        return None
    clean_path = b"/plane/forward/" + raw_path.lstrip(b"/")
    qs = scope.get("query_string") or b""
    try:
        url = base_url.copy_with(raw_path=clean_path + (b"?" + qs if qs else b""))
    except httpx.InvalidURL:
        return None
    if (url.scheme, url.host, url.port, url.userinfo) != (
        base_url.scheme, base_url.host, base_url.port, b""
    ):
        return None
    only_path = url.raw_path.split(b"?", 1)[0]
    if not only_path.startswith(b"/plane/forward/"):
        return None
    return url, only_path


class LocalBoard(gw.PlaneGateway):
    """The local board keeps its own target and never receives peer sessions."""
    def _upstream_headers(self, h, skip):
        cookies = gw._cookies(h.get("cookie", ""))
        clean = {k: v for k, v in h.items() if k != "x-divan-board-pass"}
        clean["cookie"] = "; ".join(
            k + "=" + v for k, v in cookies.items()
            if not k.startswith(("peer_", TICKET_COOKIE_PREFIX, PASS_COOKIE_PREFIX)) and k != COOKIE
        )
        return super()._upstream_headers(clean, skip)

    async def _http(self, scope, receive, send, h, session=None, handed=False):
        pin = scope.get("divan_board_context")
        if not pin:
            local_pass = gw._cookies(h.get("cookie", "")).get(gw.PASS_COOKIE, "")
            pin = context_for(self.key, "local", local_pass) if local_pass else "local"
        subresource_only = bool(scope.get("divan_subresource_only"))
        note_asset = scope.get("divan_note_asset")
        note_html = scope.get("divan_note_html")
        public = self._origin(scope, h)
        secure = "; Secure" if public.startswith("https://") else ""
        start = None
        blocked_html = False
        chunks = []

        async def pinned(message):
            nonlocal start, blocked_html
            if message["type"] == "http.response.start":
                hdrs = list(message["headers"])
                ct = next((v.lower() for k, v in hdrs if k == b"content-type"), b"")
                is_html = ct.startswith(b"text/html")
                if subresource_only and is_html:
                    blocked_html = True
                    await send({
                        "type": "http.response.start",
                        "status": 404,
                        "headers": [
                            (b"content-type", b"text/plain; charset=utf-8"),
                            (b"cache-control", b"no-store"),
                        ],
                    })
                    await send({"type": "http.response.body", "body": b"Not found."})
                    return
                if not subresource_only and message["status"] in _REDIRECT_STATUSES:
                    rewrote = False
                    updated = []
                    for k, v in hdrs:
                        if k == b"location":
                            new_loc = _pin_location(v.decode("latin-1"), public, pin)
                            if new_loc != v.decode("latin-1"):
                                rewrote = True
                                v = new_loc.encode("latin-1")
                        updated.append((k, v))
                    if rewrote:
                        updated = [(k, v) for k, v in updated if k not in (b"cache-control", b"expires")]
                        updated.append((b"cache-control", b"no-store"))
                    hdrs = updated
                hdrs = [(k, v) for k, v in hdrs if k != b"referrer-policy"]
                hdrs.append((b"referrer-policy", b"same-origin"))
                if message["status"] == 200 and note_asset and (
                    b"javascript" in ct or ct.startswith(b"text/css")
                    or scope.get("path", "").lower().endswith(_CODE_STYLE_EXTS)
                ):
                    note_asset(scope.get("path", "/"))
                message = {**message, "headers": hdrs}
                if message["status"] == 200 and is_html:
                    start = message
                    return
                await send(message)
                return
            if blocked_html and message["type"] == "http.response.body":
                return
            if start is not None and message["type"] == "http.response.body":
                chunks.append(message.get("body", b""))
                if not message.get("more_body"):
                    html_text = b"".join(chunks).decode("utf-8", "replace")
                    if note_html:
                        note_html(html_text)
                    body = pin_page(html_text, pin).encode()
                    hdrs = [(k, v) for k, v in start["headers"] if k != b"content-length"]
                    hdrs.append((b"content-length", str(len(body)).encode()))
                    if "." in pin:
                        hdrs.append((
                            b"set-cookie",
                            f"{COOKIE}={pin}; Max-Age={gw.PASS_TTL_S}; Path=/; HttpOnly; SameSite=Lax{secure}".encode("latin-1"),
                        ))
                    await send({**start, "headers": hdrs})
                    await send({"type": "http.response.body", "body": body})
                return
            await send(message)
        await super()._http(scope, receive, pinned, h, session, handed)


class Boards:
    def __init__(self, server, local, ancestors):
        self.server, self.local, self.ancestors = server, local, ancestors
        self._clients: dict[tuple[str, str, bool], tuple[asyncio.AbstractEventLoop, httpx.AsyncClient]] = {}
        self._spent: dict[str, float] = {}
        self._asset_contexts: OrderedDict[tuple[str, str], str] = OrderedDict()

    def _cookie_devices(self, cookies: dict[str, str]) -> tuple[str, ...]:
        devs: set[str] = set()
        local_val = cookies.get(gw.PASS_COOKIE)
        if local_val:
            claims = gw.pass_claims(self.server.plane_key, local_val, kind="pass")
            if claims is not None:
                devs.add(claims[1])
        for k, v in cookies.items():
            if k.startswith(PASS_COOKIE_PREFIX):
                claims = gw.pass_claims(self.server.plane_key, v, kind="peer-pass")
                if claims is not None:
                    devs.add(claims[1])
        return tuple(sorted(devs))

    def _valid_selector(self, selector: str, cookies: dict[str, str],
                        h: dict[str, str]) -> tuple[str, str] | None:
        if not selector or "." not in selector:
            return None
        target, _, _ = selector.partition(".")
        if target == "local":
            if not self.local:
                return None
            local_pass = cookies.get(gw.PASS_COOKIE, "")
            if not local_pass or not hmac.compare_digest(
                selector, context_for(self.server.plane_key, "local", local_pass)
            ):
                return None
            if self.local._admitted(local_pass, kind="pass", h=h) is None:
                return None
            if self.local.door_of is None and self.local.holder_of is None:
                claims = gw.pass_claims(self.server.plane_key, local_pass, kind="pass")
                still_paired = getattr(self.server, "_still_paired", None)
                if claims and claims[1] and still_paired is not None and not still_paired(claims[1]):
                    return None
            return "local", local_pass
        pass_value = cookies.get(pass_cookie(target), "")
        if not pass_value or not hmac.compare_digest(
            selector, context_for(self.server.plane_key, target, pass_value)
        ):
            return None
        peer = self.peer_for(pass_value, h=h)
        if peer is None or peer.id != target:
            return None
        return target, pass_value

    def note_asset(self, cookies: dict[str, str], path: str, selector: str) -> None:
        if not path or "." not in selector:
            return
        clean = "/" + path.lstrip("/")
        if clean.startswith(("/api/", "/auth/")):
            return
        is_local = selector.startswith("local.")
        local_pass = cookies.get(gw.PASS_COOKIE, "")
        live_local = (context_for(self.server.plane_key, "local", local_pass)
                      if local_pass else "")
        for dev_id in self._cookie_devices(cookies):
            key = (dev_id, clean)
            if not is_local and live_local:
                prev = self._asset_contexts.get(key, "")
                if prev and hmac.compare_digest(prev, live_local):
                    continue
            self._asset_contexts[key] = selector
            self._asset_contexts.move_to_end(key)
            while len(self._asset_contexts) > 1024:
                self._asset_contexts.popitem(last=False)

    def note_html_assets(self, cookies: dict[str, str], html_text: str, selector: str) -> None:
        for asset_path in _HTML_ASSET_RE.findall(html_text):
            self.note_asset(cookies, asset_path, selector)

    def _subresource_selector(self, scope, h: dict[str, str], ref,
                              cookies: dict[str, str]) -> str:
        """Module sub-imports and CSS subresources carry the script or sheet's
        own URL in Referer without the document's query string."""
        if scope["type"] != "http" or scope.get("method") not in ("GET", "HEAD"):
            return ""
        if h.get("sec-fetch-dest") in _NON_SUBRESOURCE_DESTS:
            return ""
        host = (h.get("host") or "").lower()
        if not host or ref.netloc.lower() != host:
            return ""
        path = scope.get("path") or ""
        raw_path = scope.get("raw_path") or path.encode("latin-1")
        if not path.startswith("/") or path.startswith(("/api/", "/auth/")) or _has_dot_segment(raw_path, path):
            return ""
        ref_path = ref.path or ""
        if (not ref_path.startswith("/") or ref_path.startswith(("/api/", "/auth/"))
                or _has_dot_segment(ref_path.encode("latin-1"), ref_path)):
            return ""
        if not (path.lower().endswith(_SUBRESOURCE_EXTS) or gw.ASSET.fullmatch(path) is not None):
            return ""
        devs = self._cookie_devices(cookies)
        if not devs:
            return ""
        for dev_id in devs:
            cand = self._asset_contexts.get((dev_id, ref_path), "")
            if cand and self._valid_selector(cand, cookies, h) is not None:
                return cand
        if not ref_path.lower().endswith(_CODE_STYLE_EXTS):
            return ""
        cand = cookies.get(COOKIE, "")
        if cand and self._valid_selector(cand, cookies, h) is not None:
            return cand
        candidates: list[str] = []
        if self.local and gw.PASS_COOKIE in cookies:
            lp = cookies[gw.PASS_COOKIE]
            c = context_for(self.server.plane_key, "local", lp)
            if self._valid_selector(c, cookies, h) is not None:
                candidates.append(c)
        for k, v in cookies.items():
            if k.startswith(PASS_COOKIE_PREFIX):
                pid = k[len(PASS_COOKIE_PREFIX):]
                if pid:
                    c = context_for(self.server.plane_key, pid, v)
                    if self._valid_selector(c, cookies, h) is not None:
                        candidates.append(c)
        return candidates[0] if len(candidates) == 1 else ""

    def _spend(self, nonce: str) -> bool:
        now = time.monotonic()
        for k in [k for k, until in self._spent.items() if until <= now]:
            del self._spent[k]
        if nonce in self._spent:
            return False
        self._spent[nonce] = now + gw.TICKET_TTL_S + 60
        return True

    def client_for(self, peer) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        base = fleet.http_base(peer)
        trust_env = not bool(peer.link)
        key = (peer.id, base, trust_env)
        cached = self._clients.get(key)
        if cached is not None and cached[0] is loop:
            return cached[1]
        for k, (old_loop, old_client) in list(self._clients.items()):
            if k[0] == peer.id or old_loop is not loop:
                self._clients.pop(k, None)
                if old_loop is loop:
                    asyncio.create_task(old_client.aclose())
        client = httpx.AsyncClient(
            timeout=httpx.Timeout(60.0, connect=10.0),
            follow_redirects=False, trust_env=trust_env,
        )
        client.cookies.jar.set_policy(DefaultCookiePolicy(allowed_domains=[]))
        self._clients[key] = (loop, client)
        return client

    async def aclose(self) -> None:
        loop = asyncio.get_running_loop()
        for _, (old_loop, client) in list(self._clients.items()):
            if old_loop is loop:
                await client.aclose()
        self._clients.clear()

    def peer_for(self, value, kind="peer-pass", h: dict[str, str] | None = None):
        claims = gw.pass_claims(self.server.plane_key, value, kind=kind)
        if claims is None:
            return None
        peer_id, device_id, email, _ = claims
        via = TunnelGate.address(h["cf-connecting-ip"]) if h and "cf-connecting-ip" in h else None
        door = getattr(self.server, "board_door", None)
        if door is not None:
            if door(device_id, via, email) is None:
                return None
        elif not self.server._still_paired(device_id):
            return None
        dev = self.server.cfg.devices.get(device_id)
        return self.server._peer_for(dev, peer_id) if dev else None

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            while True:
                msg = await receive()
                if msg["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif msg["type"] == "lifespan.shutdown":
                    await self.aclose()
                    if self.local:
                        await self.local.client.aclose()
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        h = gw.PlaneGateway._headers(scope)
        if forged_peer(scope) is not None or gw.PlaneGateway._foreign(h) is not None:
            return await reject(scope, receive, send, 403)
        pairs = parse_qsl(scope.get("query_string", b"").decode("latin-1"), keep_blank_values=True)
        cookies = gw._cookies(h.get("cookie", ""))
        tickets = [v for k, v in pairs if k == PARAM]
        if tickets and scope["type"] == "http" and scope["method"] == "GET":
            value = tickets[-1]
            claims = gw.pass_claims(self.server.plane_key, value, kind="peer-ticket")
            if claims is None:
                return await reject(scope, receive, send, 401)
            peer_id, device_id, email, nonce = claims
            held_nonce = cookies.get(ticket_cookie(peer_id), "")
            if not nonce or not held_nonce or not hmac.compare_digest(held_nonce, nonce):
                return await reject(scope, receive, send, 401)
            if self.peer_for(value, "peer-ticket", h=h) is None or not self._spend(nonce):
                return await reject(scope, receive, send, 401)
            pass_value = gw._mint(self.server.plane_key, "peer-pass", peer_id, device_id,
                                  gw.PASS_TTL_S, None, email=email)
            ctx = context_for(self.server.plane_key, peer_id, pass_value)
            rest = urlencode([(k, v) for k, v in pairs if k not in (PARAM, CONTEXT)] + [(CONTEXT, ctx)])
            path = scope.get("raw_path", scope["path"].encode("latin-1")).decode("latin-1")
            secure = origin(scope, h).startswith("https:")
            response = Response(status_code=303, headers={
                "Location": "/" + path.lstrip("/\\") + ("?" + rest if rest else ""),
                "Cache-Control": "no-store",
            })
            response.set_cookie(pass_cookie(peer_id), pass_value, max_age=gw.PASS_TTL_S,
                                httponly=True, samesite="lax", secure=secure)
            response.set_cookie(COOKIE, ctx, max_age=gw.PASS_TTL_S,
                                httponly=True, samesite="lax", secure=secure)
            response.delete_cookie(ticket_cookie(peer_id), path="/")
            if "cf-connecting-ip" in h:
                board_host = (h.get("host") or "").split(":")[0].lower()
                parent = ".".join(board_host.split(".")[1:])
                if parent.count(".") >= 1:
                    response.delete_cookie(ticket_cookie(peer_id), path="/", domain=parent)
            return await response(scope, receive, send)
        # Entering the local board mints a local document selector bound to its pass.
        local_tickets = [v for k, v in pairs if k == gw.TICKET_PARAM]
        if (local_tickets and scope["type"] == "http" and scope["method"] == "GET"
                and self.local
                and self.local._admitted(local_tickets[-1], kind="ticket", h=h) is not None):
            public = origin(scope, h)
            secure_attr = "; Secure" if public.startswith("https:") else ""

            async def local_send(message):
                if message["type"] == "http.response.start":
                    hdrs = list(message.get("headers", []))
                    local_pass = ""
                    for hk, hv in hdrs:
                        if hk.lower() == b"set-cookie":
                            raw_cookie = hv.decode("latin-1")
                            if raw_cookie.startswith(gw.PASS_COOKIE + "="):
                                local_pass = raw_cookie.split(";", 1)[0].split("=", 1)[1]
                    if local_pass and message.get("status") == 303:
                        ctx = context_for(self.server.plane_key, "local", local_pass)
                        hdrs = [
                            (hk, _pin_location(hv.decode("latin-1"), public, ctx).encode("latin-1"))
                            if hk.lower() == b"location" else (hk, hv)
                            for hk, hv in hdrs
                        ]
                        hdrs.append((
                            b"set-cookie",
                            f"{COOKIE}={ctx}; Max-Age={gw.PASS_TTL_S}; Path=/; HttpOnly; SameSite=Lax{secure_attr}".encode("latin-1"),
                        ))
                    else:
                        hdrs.append((b"set-cookie", f"{COOKIE}=; Max-Age=0; Path=/".encode()))
                    message = {**message, "headers": hdrs}
                await send(message)
            return await self.local(scope, receive, local_send)
        if local_tickets and scope["type"] == "http" and scope["method"] == "GET" and not any(
            k == CONTEXT for k, _ in pairs
        ):
            return await reject(scope, receive, send, 401)
        contexts = [v for k, v in pairs if k == CONTEXT]
        ref = urlsplit(h.get("referer", ""))
        if not contexts and ref.netloc.lower() == (h.get("host") or "").lower():
            contexts = [v for k, v in parse_qsl(ref.query) if k == CONTEXT]
        selector = h.get("x-divan-board-pass") or (contexts[-1] if contexts else "")
        subresource_only = False
        if not selector:
            selector = self._subresource_selector(scope, h, ref, cookies)
            subresource_only = bool(selector)
        scope = {**scope, "query_string": urlencode([
            (k, v) for k, v in pairs if k not in (PARAM, CONTEXT, gw.TICKET_PARAM)
        ]).encode("latin-1")}
        checked = self._valid_selector(selector, cookies, h)
        if checked is None:
            return await reject(scope, receive, send, 401)
        target, pass_value = checked
        if target == "local":
            local_scope = {
                **scope,
                "divan_board_context": selector,
                "divan_subresource_only": subresource_only,
                "divan_note_asset": lambda p: self.note_asset(cookies, p, selector),
                "divan_note_html": lambda html: self.note_html_assets(cookies, html, selector),
            }
            return await self.local(local_scope, receive, send)
        peer = self.peer_for(pass_value, h=h)
        if peer is None or peer.id != target:
            return await reject(scope, receive, send, 401)
        if peer.link and not self.server.link_peers.listening(peer):
            return await reject(scope, receive, send, 502)
        bridge = Bridge(self, peer, pass_value, selector, origin(scope, h))
        await bridge({**scope, "divan_subresource_only": subresource_only}, receive, send)


def origin(scope, headers):
    tunnelled = "cf-connecting-ip" in headers and gw.is_loopback((scope.get("client") or (None,))[0])
    scheme = "https" if tunnelled or scope.get("scheme") in ("https", "wss") else "http"
    return scheme + "://" + headers.get("host", "")


async def reject(scope, receive, send, status):
    if scope["type"] == "websocket":
        await send({"type": "websocket.close", "code": 4401 if status == 401 else 1008})
    else:
        await Response("The board is unavailable. Open it again from Divan.", status_code=status,
                       headers={"Cache-Control": "no-store"})(scope, receive, send)


class Bridge(gw.PlaneGateway):
    """Reuse the gateway's streaming and websocket lifetimes, without a second
    copy of the peer's session or work-item policy."""
    def __init__(self, boards, peer, value, context, public):
        base = fleet.http_base(peer)
        super().__init__(base, boards.server.plane_key, boards.ancestors,
                         client=boards.client_for(peer), trust_env=not peer.link)
        self.boards, self.peer, self.value, self.context, self.public = boards, peer, value, context, public
        self._peer_url = httpx.URL(base)
        self.via = base if peer.link else ""
        self.prefix = "peer_" + peer.id + "_"

    def _holder(self, h):
        peer = self.boards.peer_for(self.value, h=h)
        return "" if peer is not None and peer.token == self.peer.token else None

    def _upstream_headers(self, h, skip):
        clean = {k: v for k, v in h.items() if k not in {
            "authorization", "cookie", "origin", "referer", "x-forwarded-host",
            "x-divan-board-origin", "x-divan-board-parent", "x-divan-board-pass",
        }}
        cookies = gw._cookies(h.get("cookie", ""))
        clean["cookie"] = "; ".join(
            (self.SESSION_COOKIE if k == self.prefix + self.SESSION_COOKIE else k) + "=" + v
            for k, v in cookies.items()
            if k == self.prefix + self.SESSION_COOKIE or
            (not k.startswith(("divan_", "peer_")) and k != self.SESSION_COOKIE))
        result = super()._upstream_headers(clean, skip)
        result.extend(fleet.auth_headers(self.peer.token).items())
        result.extend([("x-divan-board-origin", self.public),
                       ("x-divan-board-parent", " ".join(self.boards.ancestors))])
        return result

    def _response_headers(self, items, origin):
        out = []
        for k, v in super()._response_headers(items, origin):
            if k in _PEER_CACHE_SKIP:
                continue
            if k == b"set-cookie":
                if v.startswith((self.SESSION_COOKIE + "=").encode()):
                    v = self.prefix.encode() + v
                else:
                    cookie_name = v.split(b"=", 1)[0].strip().lower()
                    if cookie_name.startswith((b"divan_", b"peer_", b"cf_", b"__host-", b"__secure-")):
                        continue
            out.append((k, v))
        out.append((b"cache-control", b"no-store"))
        return out

    async def __call__(self, scope, receive, send):
        h = self._headers(scope)
        if "service-worker" in h or h.get("sec-fetch-dest") in ("serviceworker", "sharedworker"):
            return await reject(scope, receive, send, 403)
        checked = _forward_url(self._peer_url, scope)
        if checked is None:
            return await reject(scope, receive, send, 400)
        url, forward_raw_path = checked
        if scope["type"] == "websocket":
            ws_scope = {
                **scope,
                "raw_path": forward_raw_path,
                "path": forward_raw_path.decode("latin-1"),
            }
            return await self._ws(ws_scope, receive, send, h)
        subresource_only = bool(scope.get("divan_subresource_only"))
        cookies = gw._cookies(h.get("cookie", ""))
        async def body():
            while True:
                msg = await receive()
                if msg["type"] == "http.disconnect":
                    return
                yield msg.get("body", b"")
                if not msg.get("more_body"):
                    return
        try:
            response = await self.client.send(self.client.build_request(
                scope["method"], url, headers=self._upstream_headers(h, gw._HOP), content=body()), stream=True)
        except httpx.HTTPError:
            return await reject(scope, receive, send, 502)
        try:
            ct_low = response.headers.get("content-type", "").lower()
            is_html = ct_low.startswith("text/html")
            if subresource_only and is_html:
                await Response("Not found.", status_code=404,
                               headers={"Cache-Control": "no-store"})(scope, receive, send)
                return
            headers = self._response_headers(response.headers.multi_items(), self.public)
            if not subresource_only and response.status_code in _REDIRECT_STATUSES:
                headers = [
                    (k, _pin_location(v.decode("latin-1"), self.public, self.context).encode("latin-1"))
                    if k == b"location" else (k, v)
                    for k, v in headers
                ]
            headers = [(k, v) for k, v in headers if k != b"referrer-policy"]
            headers.append((b"referrer-policy", b"same-origin"))
            if response.status_code == 200 and (
                "javascript" in ct_low or ct_low.startswith("text/css")
                or scope.get("path", "").lower().endswith(_CODE_STYLE_EXTS)
            ):
                self.boards.note_asset(cookies, scope.get("path", "/"), self.context)
            if response.status_code == 200 and is_html:
                html_text = (await response.aread()).decode("utf-8", "replace")
                self.boards.note_html_assets(cookies, html_text, self.context)
                page = pin_page(html_text, self.context).encode()
                headers = [(k, v) for k, v in headers if k not in (b"content-length", b"content-encoding")]
                headers.append((b"content-length", str(len(page)).encode()))
                if "." in self.context:
                    secure_attr = "; Secure" if self.public.startswith("https://") else ""
                    headers.append((
                        b"set-cookie",
                        f"{COOKIE}={self.context}; Max-Age={gw.PASS_TTL_S}; Path=/; HttpOnly; SameSite=Lax{secure_attr}".encode("latin-1"),
                    ))
                await send({"type": "http.response.start", "status": 200, "headers": headers})
                await send({"type": "http.response.body", "body": page})
                return
            await send({"type": "http.response.start", "status": response.status_code,
                        "headers": headers})
            async for chunk in response.aiter_raw():
                await send({"type": "http.response.body", "body": chunk, "more_body": True})
            await send({"type": "http.response.body", "body": b""})
        finally:
            await response.aclose()


class Endpoint:
    """Authenticated access only to this daemon's configured Plane service.
    Mounted on the daemon port so link peers do not need a second listener."""
    def __init__(self, server):
        self.server = server
        self._gates: dict[tuple, tuple[asyncio.AbstractEventLoop, gw.PlaneGateway]] = {}

    async def aclose(self) -> None:
        loop = asyncio.get_running_loop()
        for _, (old_loop, gate) in list(self._gates.items()):
            if old_loop is loop:
                await gate.client.aclose()
        self._gates.clear()

    async def _gate_for(self, upstream: str, ancestors: list[str]) -> gw.PlaneGateway:
        from .plane_sync import labels
        loop = asyncio.get_running_loop()
        cur_labels = labels(self.server.cfg.plane)
        via = gw.via_of(self.server.cfg.plane)
        anc_key = tuple(sorted(set(a.rstrip("/") for a in ancestors if a)))
        gkey = (upstream, via, cur_labels, anc_key)
        cached = self._gates.get(gkey)
        if cached is not None and cached[0] is loop:
            return cached[1]
        for k, (old_loop, old_gate) in list(self._gates.items()):
            if k[:3] != gkey[:3] or old_loop is not loop:
                self._gates.pop(k, None)
                if old_loop is loop:
                    await old_gate.client.aclose()
        gate = gw.PlaneGateway(upstream, self.server.plane_key, list(anc_key),
                               session_for=gw.stored_session, labels=cur_labels,
                               via=via, holder_of=self.server.plane_holder)
        self._gates[gkey] = (loop, gate)
        return gate

    async def __call__(self, scope, receive, send):
        h = gw.PlaneGateway._headers(scope)
        try:
            dev = self.server._device(h.get("authorization", ""), h.get("cf-connecting-ip"))
        except HTTPException as exc:
            return await reject(scope, receive, send, exc.status_code)
        refresh = getattr(self.server.cfg, "refresh_tunnel", None)
        if refresh is not None:
            refresh()
        upstream = str(self.server.cfg.plane.get("url") or "").strip()
        if not upstream.startswith(("http://", "https://")):
            return await reject(scope, receive, send, 404)
        public = urlsplit(h.get("x-divan-board-origin", ""))
        if public.scheme not in ("http", "https") or not public.netloc:
            return await reject(scope, receive, send, 400)
        prefix = scope.get("root_path", "")
        path = scope["path"]
        raw_path = scope.get("raw_path", path.encode("latin-1"))
        if prefix:
            raw_prefix = prefix.encode("latin-1")
            if not (path == prefix or path.startswith(prefix + "/")):
                return await reject(scope, receive, send, 400)
            if not (raw_path == raw_prefix or raw_path.startswith(raw_prefix + b"/")):
                return await reject(scope, receive, send, 400)
            path = path[len(prefix):] or "/"
            raw_path = raw_path[len(raw_prefix):] or b"/"
        if not path.startswith("/") or not raw_path.startswith(b"/") or _has_dot_segment(raw_path, path):
            return await reject(scope, receive, send, 400)
        gate = await self._gate_for(upstream, h.get("x-divan-board-parent", "").split())
        # The outer daemon already authenticated the gateway's device. The
        # board gets a pass for that same device, never the browser's token.
        person = self.server.cfg.person_of(dev.id) or ""
        headers = [(k, v) for k, v in scope["headers"] if k.decode("latin-1").lower() not in {
            "authorization", "cookie", "host", "origin", "referer", "x-forwarded-host",
            "x-forwarded-proto", "x-divan-board-origin", "x-divan-board-parent",
            "cf-connecting-ip",
        }]
        cookies = gw._without_pass(h.get("cookie", ""))
        cookies += ("; " if cookies else "") + gw.PASS_COOKIE + "=" + gw.mint(
            self.server.plane_key, person, device=dev.id)
        headers += [(b"host", public.netloc.encode("latin-1")), (b"cookie", cookies.encode("latin-1")),
                    (b"origin", (public.scheme + "://" + public.netloc).encode("latin-1")),
                    (b"referer", (public.scheme + "://" + public.netloc + "/").encode("latin-1"))]
        inner = {**scope, "path": path, "raw_path": raw_path, "root_path": "",
                 "headers": headers, "scheme": public.scheme}
        await gate(inner, receive, send)
