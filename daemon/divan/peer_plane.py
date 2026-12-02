"""A peer's board on the gateway's separate Plane origin.

Only registered peers can be selected. A signed pass binds the selection to a
paired device; the peer authenticates the gateway's own credential on every
request and applies its usual Plane session and work-item rules.
"""
import json
from urllib.parse import parse_qsl, urlencode, urlsplit

import httpx
from starlette.exceptions import HTTPException
from starlette.responses import Response

from . import fleet, plane_gateway as gw
from .security import forged_peer

COOKIE = "divan_peer_plane"
PARAM = "divan_peer_pass"
CONTEXT = "divan_peer_context"


def pin_page(page, value):
    # Each document retains its own target when another tab opens a different
    # board at the shared gateway origin. Do not send this pass to Plane.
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



def ticket(server, peer_id, device_id):
    return gw._mint(server.plane_key, "peer-ticket", peer_id, device_id, gw.TICKET_TTL_S, None)


class LocalBoard(gw.PlaneGateway):
    """The local board keeps its own target and never receives peer sessions."""
    def _upstream_headers(self, h, skip):
        cookies = gw._cookies(h.get("cookie", ""))
        clean = {k: v for k, v in h.items() if k != "x-divan-board-pass"}
        clean["cookie"] = "; ".join(k + "=" + v for k, v in cookies.items()
                                     if not k.startswith("peer_") and k != COOKIE)
        return super()._upstream_headers(clean, skip)

    async def _http(self, scope, receive, send, h, session=None, handed=False):
        start = None
        chunks = []
        async def pinned(message):
            nonlocal start
            if message["type"] == "http.response.start" and message["status"] == 200 and any(
                k == b"content-type" and v.startswith(b"text/html") for k, v in message["headers"]):
                start = message
            elif start is not None and message["type"] == "http.response.body":
                chunks.append(message.get("body", b""))
                if not message.get("more_body"):
                    body = pin_page(b"".join(chunks).decode("utf-8", "replace"), "local").encode()
                    start["headers"] = [(k, v) for k, v in start["headers"] if k != b"content-length"]
                    start["headers"].append((b"content-length", str(len(body)).encode()))
                    await send(start)
                    await send({"type": "http.response.body", "body": body})
            else:
                await send(message)
        await super()._http(scope, receive, pinned, h, session, handed)


class Boards:
    def __init__(self, server, local, ancestors):
        self.server, self.local, self.ancestors = server, local, ancestors

    def peer_for(self, value, kind="peer-pass"):
        got = gw.pass_of(self.server.plane_key, value, kind=kind)
        if got is None:
            return None
        peer_id, device_id = got
        if not self.server._still_paired(device_id):
            return None
        dev = self.server.cfg.devices.get(device_id)
        return self.server._peer_for(dev, peer_id) if dev else None

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            if self.local:
                return await self.local(scope, receive, send)
            while True:
                msg = await receive()
                await send({"type": msg["type"] + ".complete"})
                if msg["type"] == "lifespan.shutdown":
                    return
        h = gw.PlaneGateway._headers(scope)
        if forged_peer(scope) is not None or gw.PlaneGateway._foreign(h) is not None:
            return await reject(scope, receive, send, 403)
        pairs = parse_qsl(scope.get("query_string", b"").decode("latin-1"), keep_blank_values=True)
        tickets = [v for k, v in pairs if k == PARAM]
        if tickets and scope["type"] == "http" and scope["method"] == "GET":
            value = tickets[-1]
            if self.peer_for(value, "peer-ticket") is None:
                return await reject(scope, receive, send, 401)
            peer_id, device_id = gw.pass_of(self.server.plane_key, value, kind="peer-ticket")
            pass_value = gw._mint(self.server.plane_key, "peer-pass", peer_id, device_id, gw.PASS_TTL_S, None)
            rest = urlencode([(k, v) for k, v in pairs if k not in (PARAM, CONTEXT)] + [(CONTEXT, pass_value)])
            path = scope.get("raw_path", scope["path"].encode()).decode("latin-1")
            response = Response(status_code=303, headers={
                "Location": "/" + path.lstrip("/\\") + ("?" + rest if rest else ""),
                "Cache-Control": "no-store",
            })
            response.set_cookie(COOKIE, pass_value, max_age=gw.PASS_TTL_S,
                                httponly=True, samesite="lax", secure=origin(scope, h).startswith("https:"))
            return await response(scope, receive, send)
        # Entering the local board explicitly replaces the selected peer.
        if any(k == gw.TICKET_PARAM for k, _ in pairs) and self.local:
            async def local_send(message):
                if message["type"] == "http.response.start":
                    message["headers"].append((b"set-cookie", f"{COOKIE}=; Max-Age=0; Path=/".encode()))
                await send(message)
            return await self.local(scope, receive, local_send)
        contexts = [v for k, v in pairs if k == CONTEXT]
        ref = urlsplit(h.get("referer", ""))
        if not contexts and ref.netloc == h.get("host"):
            contexts = [v for k, v in parse_qsl(ref.query) if k == CONTEXT]
        value = (h.get("x-divan-board-pass") or (contexts[-1] if contexts else None)
                 or gw._cookies(h.get("cookie", "")).get(COOKIE))
        scope = {**scope, "query_string": urlencode([(k, v) for k, v in pairs
                                                    if k not in (PARAM, CONTEXT)]).encode("latin-1")}
        if not value or value == "local":
            if self.local:
                return await self.local(scope, receive, send)
            return await reject(scope, receive, send, 401)
        peer = self.peer_for(value)
        if peer is None:
            return await reject(scope, receive, send, 401)
        if peer.link and not self.server.link_peers.listening(peer):
            return await reject(scope, receive, send, 502)
        bridge = Bridge(self, peer, value, origin(scope, h))
        try:
            await bridge(scope, receive, send)
        finally:
            await bridge.client.aclose()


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
    def __init__(self, boards, peer, value, public):
        super().__init__(fleet.http_base(peer), boards.server.plane_key, boards.ancestors, trust_env=not peer.link)
        self.boards, self.peer, self.value, self.public = boards, peer, value, public
        self.upstream += "/plane/forward"
        self.via = fleet.http_base(peer) if peer.link else ""
        self.prefix = "peer_" + peer.id + "_"

    def _holder(self, h):
        peer = self.boards.peer_for(self.value)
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
        out = super()._response_headers(items, origin)
        return [(k, (self.prefix.encode() + v) if k == b"set-cookie" and
                 v.startswith((self.SESSION_COOKIE + "=").encode()) else v) for k, v in out]

    async def __call__(self, scope, receive, send):
        h = self._headers(scope)
        if scope["type"] == "websocket":
            return await self._ws(scope, receive, send, h)
        path = scope.get("raw_path", scope["path"].encode()).decode("latin-1")
        url = self.upstream + "/" + path.lstrip("/")
        if scope.get("query_string"):
            url += "?" + scope["query_string"].decode("latin-1")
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
            headers = self._response_headers(response.headers.multi_items(), self.public)
            if response.status_code == 200 and response.headers.get("content-type", "").startswith("text/html"):
                page = pin_page((await response.aread()).decode("utf-8", "replace"), self.value).encode()
                headers = [(k, v) for k, v in headers if k not in
                           (b"content-length", b"content-encoding", b"cache-control", b"referrer-policy")]
                headers += [(b"content-length", str(len(page)).encode()), (b"cache-control", b"no-store"),
                            (b"referrer-policy", b"same-origin")]
                await send({"type": "http.response.start", "status": 200, "headers": headers})
                await send({"type": "http.response.body", "body": page})
                return
            await send({"type": "http.response.start", "status": 502 if response.status_code in (401, 403)
                        else response.status_code,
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

    async def __call__(self, scope, receive, send):
        h = gw.PlaneGateway._headers(scope)
        try:
            dev = self.server._device(h.get("authorization", ""), h.get("cf-connecting-ip"))
        except HTTPException as exc:
            return await reject(scope, receive, send, exc.status_code)
        upstream = str(self.server.cfg.plane.get("url") or "").strip()
        if not upstream.startswith(("http://", "https://")):
            return await reject(scope, receive, send, 404)
        public = urlsplit(h.get("x-divan-board-origin", ""))
        if public.scheme not in ("http", "https") or not public.netloc:
            return await reject(scope, receive, send, 400)
        from .plane_sync import labels
        gate = gw.PlaneGateway(upstream, self.server.plane_key,
                               h.get("x-divan-board-parent", "").split(),
                               session_for=gw.stored_session, labels=labels(self.server.cfg.plane),
                               via=gw.via_of(self.server.cfg.plane), holder_of=self.server.plane_holder)
        # The outer daemon already authenticated the gateway's device. The
        # board gets a pass for that same device, never the browser's token.
        person = self.server.cfg.person_of(dev.id) or ""
        headers = [(k, v) for k, v in scope["headers"] if k.decode().lower() not in {
            "authorization", "cookie", "host", "origin", "referer", "x-forwarded-host",
            "x-forwarded-proto", "x-divan-board-origin", "x-divan-board-parent",
            "cf-connecting-ip",
        }]
        cookies = gw._without_pass(h.get("cookie", ""))
        cookies += ("; " if cookies else "") + gw.PASS_COOKIE + "=" + gw.mint(
            self.server.plane_key, person, device=dev.id)
        headers += [(b"host", public.netloc.encode()), (b"cookie", cookies.encode()),
                    (b"origin", (public.scheme + "://" + public.netloc).encode()),
                    (b"referer", (public.scheme + "://" + public.netloc + "/").encode())]
        prefix = scope.get("root_path", "")
        path = scope["path"][len(prefix):] if prefix and scope["path"].startswith(prefix) else scope["path"]
        raw_path = scope.get("raw_path", scope["path"].encode())
        if prefix and raw_path.startswith(prefix.encode()):
            raw_path = raw_path[len(prefix):]
        inner = {**scope, "path": path or "/", "raw_path": raw_path or b"/", "root_path": "",
                 "headers": headers, "scheme": public.scheme}
        try:
            await gate(inner, receive, send)
        finally:
            await gate.client.aclose()
