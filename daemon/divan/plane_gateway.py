"""Plane, served from inside Divan.

Plane (plane.so) is the board; it runs on another computer and answers at
`[plane] url`. Divan shows it as one of its two faces, in a frame of the
panel's own page, so it is reached through Divan rather than beside it: this
is a small reverse proxy on the daemon's port + 1 that hands every request to
that Plane and the answer back.

Why a second port rather than a path on the first: Plane's pages and API live
at the root (`/api`, `/auth`, `/assets`, `/<workspace>/…`, and its sign-in page
is `/` itself), and a frame that navigates to `/` would load Divan inside
Divan. A second origin on the same site keeps the two apart while the browser
still treats them as one site, so Plane's sign-in cookie travels in the frame.

What it changes on the way through, and only this:
  - `X-Frame-Options: DENY` is dropped and `frame-ancestors` names the panel's
    own origins, so Plane can be framed by Divan and by nobody else.
  - A `Location` that points at Plane's own address is pointed back at this
    gateway, so a sign-in lands here and not on the other computer.
  - `Origin` and `Referer` are rewritten to Plane's own address, so its CSRF
    check sees the origin it was configured with.
  - The gate's own cookie is not passed on.

The door. Nothing is served without a pass: a signed cookie that names the
device it was made for. Only the daemon's own `/plane/pass` starts one, and
only for a device that got through Divan's whole door (on the tunnel: address
or Access; everywhere: the device token): it answers with a ticket that lives
two minutes, the frame's first address carries it here, and this gateway
trades it for the pass as a cookie of its own host. A cookie the panel set
would have had to be on the domain the panel and the gateway share, which is
every other name under it as well. The device is looked up on every request,
so a revoked device's pass opens nothing (`holder_of`).

Only the gateway's own pages may use it. A browser sends a host's cookies to
every port of that host, and a Lax cookie to every page of the same site, so a
request whose Origin is some other page is refused here: Plane would see only
the Origin this gateway writes for it.

One sign-in. The pass names whose device asked (`Config.person_of`), and a
person with a Plane session of their own (`divan plane-login`) is signed in
to Plane as themselves: a request that carries no Plane session gets theirs on
the way up. It is never handed to the browser: a Plane session lives a year,
and a browser that held it would keep it past the pass and past a revoke. A
person without one sees Plane's own sign-in, and nobody is ever signed in as
somebody else.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import inspect
import json
import logging
import os
import re
import secrets
import time
from pathlib import Path
from typing import Callable
from http.cookiejar import DefaultCookiePolicy
from urllib.parse import parse_qsl, urlencode, urlsplit

import httpx
import websockets

from .plane_sync import BOT, HUMAN, _folds
from .security import Told, TunnelGate, forged_peer, is_loopback

log = logging.getLogger("divan.plane")

PASS_COOKIE = "divan_plane"
PASS_TTL_S = 12 * 3600
# The ticket `/plane/pass` hands the panel, carried here by the frame's first
# address and traded for the pass. Short, because an address is written down
# in more places than a cookie is.
TICKET_PARAM = "divan_pass"
TICKET_TTL_S = 120

# Plane's built files: the app's, god-mode's and spaces' asset folders, and
# the folder ops/plane's patch moves the app's into. Every name in them
# carries its content's hash, so it never changes and a browser (and
# Cloudflare, in front of the tunnel) may keep it for a year. Plane's own
# server says nothing, and every one of a page's forty files then went back
# to this machine to be checked again on every open. Never `/api/assets/`:
# those are uploads. A plain name only: no `%`, no folder below.
ASSET = re.compile(r"/(?:god-mode/|spaces/)?(?:assets|dv-[0-9a-f]{10})/[\w.-]+")
KEEP_ASSET = b"public, max-age=31536000, immutable"

# Hop-by-hop headers (RFC 9110 §7.6.1) and what the proxy writes itself.
_HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailer", "transfer-encoding", "upgrade", "host",
}
_WS_SKIP = _HOP | {
    "sec-websocket-key", "sec-websocket-version", "sec-websocket-extensions",
    "sec-websocket-accept", "sec-websocket-protocol", "content-length",
}


# ── who does it ───────────────────────────────────────────────────────────
# A new work item must say who does it: the queue's label or the person label
# (`plane_sync.labels`, named in the board's language by config.toml's
# [plane] bot_label and human_label). Two layers, so the rule outlives a Plane upgrade:
#   - here, on the way through: a create (`POST …/projects/<id>/issues/`)
#     without either label is answered 400 and never reaches Plane. This reads
#     Plane's API, not its pages, which is what changes least between releases.
#   - in the page (`LOCK_JS`): the create form's Save stays off until a label
#     is chosen, and a create without the right one is stopped with the reason.
#     If an upgrade moves the form, this layer quietly stops helping and the
#     first one still holds; `tests/test_plane_gateway.py` pins both.
CREATE = re.compile(r"^/api/workspaces/([^/]+)/projects/[^/]+/issues/?$")
def must_say_who(bot: str = BOT, human: str = HUMAN) -> str:
    return f"Who does this? Pick the “{bot}” or the “{human}” label first."


MUST_SAY_WHO = must_say_who()

_LOCK_JS = r"""
(function () {
  if (window.__divanLock) return; window.__divanLock = 1;
  var WHO = %s, MSG = %s;
  var names = {}, at = 0;
  function folds(s) {
    s = String(s == null ? "" : s).trim();
    return [s.toLowerCase(), s.replace(/\u0130/g, "i").replace(/I/g, "\u0131").toLowerCase()];
  }
  function labels(ws) {
    if (Date.now() - at < 60000) return Promise.resolve(names);
    return fetch("/api/workspaces/" + ws + "/labels/", { credentials: "include" })
      .then(function (r) { return r.json(); })
      .then(function (j) { names = {}; (j || []).forEach(function (l) { names[l.id] = folds(l.name); }); at = Date.now(); return names; })
      .catch(function () { return names; });
  }
  var CREATE = /\/api\/workspaces\/([^/]+)\/projects\/[^/]+\/issues\/?$/;
  function owned(ids) {
    return (ids || []).some(function (i) {
      return (names[i] || []).some(function (n) { return WHO.indexOf(n) >= 0; });
    });
  }
  var open = XMLHttpRequest.prototype.open, send = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function (m, u) { this.__m = m; this.__u = String(u); return open.apply(this, arguments); };
  XMLHttpRequest.prototype.send = function (body) {
    var x = this, m = this.__m === "POST" && CREATE.exec(this.__u.split("?")[0]);
    if (!m) return send.apply(this, arguments);
    var ids = []; try { ids = JSON.parse(body).label_ids; } catch (e) {}
    labels(m[1]).then(function () {
      if (owned(ids) || !Object.keys(names).length) return send.call(x, body);
      window.alert(MSG);
      try { Object.defineProperty(x, "readyState", { value: 4, configurable: true }); } catch (e) {}
      x.dispatchEvent(new Event("readystatechange"));
      x.dispatchEvent(new Event("error"));
      x.dispatchEvent(new Event("loadend"));
    });
  };
  // Save stays off while the create form has no label at all.
  function lock() {
    document.querySelectorAll("form").forEach(function (f) {
      var save = f.querySelector('button[type="submit"]');
      if (!save) return;
      var lb = Array.prototype.find.call(f.querySelectorAll("button"), function (b) {
        return /^(Etiketler|Labels)$/.test(b.textContent.trim()) || /^\d+ Labels?$/.test(b.textContent.trim()) || /^\d+ Etiket/.test(b.textContent.trim());
      });
      if (!lb) return;
      var none = /^(Etiketler|Labels)$/.test(lb.textContent.trim());
      save.disabled = none; save.title = none ? MSG : "";
      save.style.opacity = none ? "0.45" : ""; save.style.cursor = none ? "not-allowed" : "";
      f.dataset.divanLock = none ? "on" : "off";
    });
  }
  // The document itself, not its <html>: Plane hydrates the whole document
  // and may replace the element an observer was on.
  new MutationObserver(lock).observe(document, { subtree: true, childList: true, characterData: true });
})();
"""


def lock_js(bot: str = BOT, human: str = HUMAN) -> str:
    """The page's lock, for these two label names."""
    folded = sorted(_folds(bot) | _folds(human))
    return _LOCK_JS % (json.dumps(folded), json.dumps(must_say_who(bot, human)))


LOCK_JS = lock_js()


def with_lock(page: str, bot: str = BOT, human: str = HUMAN) -> str:
    """A Plane page with the lock in it, before anything of Plane's runs."""
    tag = f"<script data-divan-lock>{lock_js(bot, human)}</script>"
    i = page.find("<head>")
    return page[:i + 6] + tag + page[i + 6:] if i >= 0 else tag + page


# ── the pass ──────────────────────────────────────────────────────────────
def load_key(path: Path) -> bytes:
    """The gate's signing key, made once and kept beside the config, so a
    restart does not sign everybody out of the board."""
    try:
        key = path.read_bytes()
        if len(key) >= 32:
            return key
    except OSError:
        pass
    key = secrets.token_bytes(32)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(key)
    return key


def _sign(key: bytes, body: str) -> str:
    return hmac.new(key, body.encode(), hashlib.sha256).hexdigest()


def _mint(key: bytes, kind: str, person: str | None, device: str, ttl: int, now: float | None,
          email: str | None = None, nonce: str = "") -> str:
    exp = int((now if now is not None else time.time()) + ttl)
    who_hex = (person or "").encode().hex()
    dev_hex = device.encode().hex()
    if email is None and not nonce:
        body = f"{exp}.{who_hex}.{dev_hex}"
    else:
        mail_field = "-" if email is None else email.encode().hex()
        body = f"{exp}.{who_hex}.{dev_hex}.{mail_field}.{nonce.encode().hex()}"
    return f"{body}.{_sign(key, kind + ':' + body)}"


def mint(key: bytes, person: str | None = None, now: float | None = None, device: str = "",
         email: str | None = None) -> str:
    """`<expiry>.<person, hex>.<device id, hex>.<signature>`: hex because a
    cookie value is no place for a name with a space or a dotless i in it."""
    return _mint(key, "pass", person, device, PASS_TTL_S, now, email=email)


def ticket(key: bytes, person: str | None, device: str, now: float | None = None,
           email: str | None = None) -> str:
    """What the frame's first address carries, to be traded for a pass. Signed
    as a ticket, so neither is ever taken for the other."""
    return _mint(key, "ticket", person, device, TICKET_TTL_S, now, email=email)


def pass_claims(key: bytes, value: str | None, now: float | None = None,
                kind: str = "pass") -> tuple[str, str, str | None, str] | None:
    """(who, device id, Access mail or None, nonce) a pass or ticket carries,
    or None when forged, expired, or absent."""
    if not value:
        return None
    parts = value.split(".")
    if len(parts) == 4:
        exp, who, dev, sig = parts
        mail, nonce, body = "-", "", f"{exp}.{who}.{dev}"
    elif len(parts) == 6:
        exp, who, dev, mail, nonce, sig = parts
        body = f"{exp}.{who}.{dev}.{mail}.{nonce}"
    else:
        return None
    if not exp.isdigit() or not hmac.compare_digest(_sign(key, f"{kind}:{body}"), sig):
        return None
    if int(exp) <= (now if now is not None else time.time()):
        return None
    try:
        email = None if mail == "-" else bytes.fromhex(mail).decode()
        return bytes.fromhex(who).decode(), bytes.fromhex(dev).decode(), email, bytes.fromhex(nonce).decode()
    except ValueError:
        return None


def pass_of(key: bytes, value: str | None, now: float | None = None,
            kind: str = "pass") -> tuple[str, str] | None:
    """(person, device id) a pass or ticket was made for ("" for nobody in
    particular), or None when it is not one: forged, expired, or not there."""
    got = pass_claims(key, value, now=now, kind=kind)
    return (got[0], got[1]) if got else None


def holder(key: bytes, value: str | None, now: float | None = None) -> str | None:
    """Whose the pass is ("" for nobody in particular), or None when it is not
    a pass: forged, expired, or not there."""
    got = pass_of(key, value, now)
    return got[0] if got else None


def valid(key: bytes, value: str | None, now: float | None = None) -> bool:
    return holder(key, value, now) is not None


def session_name(person: str) -> str:
    """A keychain-safe identity for the exact configured person name."""
    return "plane-session-v2-" + hashlib.sha256(person.encode("utf-8")).hexdigest()[:40]


def _legacy_session_name(person: str) -> str:
    import unicodedata
    # The dotless small i (U+0131) and the dotted capital I (U+0130) are the
    # two letters NFKD does not fold to ASCII.
    folded = unicodedata.normalize("NFKD", person.replace("\u0131", "i").replace("\u0130", "I"))
    slug = re.sub(r"[^a-z0-9]+", "-", folded.encode("ascii", "ignore").decode().lower()).strip("-")
    return f"plane-session-{slug or person.encode().hex()[:40]}"


def stored_session(person: str) -> str | None:
    from . import secret_share
    from .config import Config
    name = session_name(person)
    current = secret_share.read(secret_share.service_for(name))
    if current:
        return current
    # A legacy slug cannot say which of two colliding people signed in.
    # Only migrate an unambiguous entry; the others must sign in separately.
    legacy = _legacy_session_name(person)
    people = Config.load().person_names()
    if person not in people or sum(_legacy_session_name(p) == legacy for p in people) != 1:
        return None
    try:
        service = secret_share.service_for(legacy)
    except ValueError:
        return None
    previous = secret_share.read(service)
    if previous:
        secret_share.put(name, previous)
    return previous


# The Django shell script that makes a session for one Plane user, run where
# Plane runs (`[plane] shell`, which reads the script on stdin). Prints the key
# on a line of its own after a marker; `{email}` is filled in as a literal.
MINT_SCRIPT = r"""
from importlib import import_module
from django.conf import settings
from django.contrib.auth import SESSION_KEY, BACKEND_SESSION_KEY, HASH_SESSION_KEY
from plane.db.models import User
email = {email}
u = User.objects.get(email__iexact=email, is_active=True)
s = import_module(settings.SESSION_ENGINE).SessionStore()
s[SESSION_KEY] = str(u.pk)
s[BACKEND_SESSION_KEY] = "django.contrib.auth.backends.ModelBackend"
s[HASH_SESSION_KEY] = u.get_session_auth_hash()
s["device_info"] = {"user_agent": "divan", "ip_address": "", "domain": "divan"}
s.set_expiry(365 * 86400)
s.create()
print("DIVAN-SESSION " + s.session_key)
"""


EMAIL = re.compile(r"^[^@\s'\"\\]+@[^@\s'\"\\]+\.[a-z]{2,}$", re.I)


def mint_session(shell: str, email: str, timeout: float = 120.0) -> str:
    """A new Plane session for `email`, made by Plane's own Django shell."""
    import shlex
    import subprocess
    if not EMAIL.match(email or ""):
        raise ValueError("not an email address")
    if not shell.strip():
        raise ValueError("[plane] shell is not set: the command that opens Plane's Django shell")
    r = subprocess.run(shlex.split(shell), input=MINT_SCRIPT.replace("{email}", repr(email)),
                       capture_output=True, text=True, timeout=timeout)
    for line in r.stdout.splitlines():
        if line.startswith("DIVAN-SESSION "):
            key = line.split(" ", 1)[1].strip()
            if re.fullmatch(r"[a-z0-9]{20,128}", key):
                return key
    tail = (r.stderr or r.stdout).strip().splitlines()[-1:] or ["no answer"]
    raise RuntimeError(f"Plane made no session: {tail[0][:200]}")


def shared_domain(a: str, b: str) -> str:
    """The domain two host names share, for a cookie both are sent: at least
    two labels, never a bare TLD, never an IP address. "" when there is none."""
    a, b = a.split(":")[0].lower(), b.split(":")[0].lower()
    if not a or not b or a.replace(".", "").isdigit() or b.replace(".", "").isdigit():
        return ""
    la, lb = a.split("."), b.split(".")
    common = []
    for x, y in zip(reversed(la), reversed(lb)):
        if x != y:
            break
        common.append(x)
    return ".".join(reversed(common)) if len(common) >= 2 else ""


def _cookies(raw: str) -> dict[str, str]:
    out = {}
    for part in raw.split(";"):
        k, _, v = part.strip().partition("=")
        if k:
            out[k] = v
    return out


def _without_pass(raw: str) -> str:
    return "; ".join(p.strip() for p in raw.split(";")
                     if p.strip() and not p.strip().startswith(PASS_COOKIE + "="))


#: websockets 15 looks for a proxy by itself; before that there is none to refuse.
PROXY_ARG = "proxy" in inspect.signature(websockets.connect).parameters


class Via(httpx.AsyncBaseTransport):
    """Plane at an address of this machine's own (`[plane] via`): a local port
    that leads to it when its own address does not. Plane is still asked by its
    own name, which is what its pages and the phone know it by."""

    def __init__(self, via: str, inner: httpx.AsyncBaseTransport | None = None) -> None:
        self.at = httpx.URL(via)
        self.inner = inner or httpx.AsyncHTTPTransport()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        request.url = request.url.copy_with(scheme=self.at.scheme, host=self.at.host, port=self.at.port)
        return await self.inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self.inner.aclose()


def via_of(plane: dict) -> str:
    """`[plane] via`, or nothing when it is not a plain http address with a
    port: it is typed by hand, and a slip must not stop the daemon."""
    via = str(plane.get("via") or "").strip()
    if not via:
        return ""
    try:
        u = urlsplit(via)
        if u.scheme == "http" and u.hostname and u.port and httpx.URL(via).host:
            return f"http://{u.netloc}"
    except (ValueError, httpx.InvalidURL):
        pass
    log.error("[plane] via is not http://host:port, ignored: %r", via)
    return ""


# ── the gateway ───────────────────────────────────────────────────────────
class PlaneGateway:
    """An ASGI app: everything that reaches it goes to Plane."""

    SESSION_COOKIE = "session-id"  # Plane's own (SESSION_COOKIE_NAME)
    # How often an open socket asks again whether its device is still paired.
    RECHECK_S = 2.0

    def __init__(self, upstream: str, key: bytes, ancestors: list[str],
                 session_for: Callable[[str], str | None] | None = None,
                 labels: tuple[str, str] = (BOT, HUMAN), via: str = "",
                 holder_of: Callable[[str], str | None] | None = None,
                 door_of: Callable[[str, str | None, str | None], str | None] | None = None,
                 client: httpx.AsyncClient | None = None,
                 trust_env: bool = True) -> None:
        u = urlsplit(upstream.rstrip("/"))
        # The queue's label and the person label (plane_sync.labels).
        self.labels = labels
        # A person's Plane session, or None: read where it is kept (the
        # keychain), each time, so a new sign-in needs no restart.
        self.session_for = session_for or (lambda person: None)
        # Whose a device is now ("" for nobody in particular), or None once it
        # is not paired: asked on every request, so a revoke closes the board
        # at once. Without it (a test) the pass's own word is taken.
        self.holder_of = holder_of
        self.door_of = door_of
        self._sessions: dict[str, tuple[str | None, float]] = {}
        self._label_cache: dict[str, tuple[dict[str, str], float]] = {}
        self.upstream = f"{u.scheme}://{u.netloc}"
        self._upstream_url = httpx.URL(self.upstream)
        self.up_host = u.netloc
        self.key = key
        # Who may frame Plane: the panel's own origins.
        self.ancestors = " ".join(sorted(set(a.rstrip("/") for a in ancestors if a)))
        self.via = via
        self._owns_client = client is None
        self.client = client or httpx.AsyncClient(
            timeout=httpx.Timeout(60.0, connect=10.0),
            follow_redirects=False, transport=Via(via) if via else None, trust_env=trust_env)
        # One client, everybody's requests: a cookie Plane sets for one person
        # must not be kept and sent along with the next person's.
        self.client.cookies.jar.set_policy(DefaultCookiePolicy(allowed_domains=[]))
        self._told = Told()

    # who is asking, and from where
    @staticmethod
    def _headers(scope) -> dict[str, str]:
        return {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}

    def _origin(self, scope, h: dict[str, str]) -> str:
        """This gateway's origin as the browser sees it."""
        # Only cloudflared's, on loopback, gets this far with the header — see
        # __call__.
        client = scope.get("client")
        tunnelled = "cf-connecting-ip" in h and is_loopback(client[0] if client else None)
        proto = h.get("x-forwarded-proto") or ("https" if tunnelled else
                                                 ("https" if scope.get("scheme") in ("https", "wss") else "http"))
        host = h.get("host") or self.up_host
        return f"{proto}://{host}"

    def _holder(self, h: dict[str, str]) -> str | None:
        return self._admitted(_cookies(h.get("cookie", "")).get(PASS_COOKIE), h=h)

    def _admitted(self, value: str | None, kind: str = "pass",
                  h: dict[str, str] | None = None) -> str | None:
        """The person a pass (or ticket) lets in, as the device and tunnel rules say now."""
        got = pass_claims(self.key, value, kind=kind)
        if got is None:
            return None
        person, device, email, _ = got
        via = TunnelGate.address(h["cf-connecting-ip"]) if h and "cf-connecting-ip" in h else None
        if self.door_of is not None:
            if not device:
                return None
            current = self.door_of(device, via, email)
            if current is None or (person and current != person):
                return None
            return current
        if self.holder_of is None:
            return person
        if not device:
            return None
        current = self.holder_of(device)
        if current is None or (person and current != person):
            return None
        return current

    @staticmethod
    def _foreign(h: dict[str, str]) -> str | None:
        """The Origin of a request some other page made, or None when it is
        this gateway's own (or a navigation, which carries none). Compared by
        host and port with the Host the browser asked for, which a page on
        another port or another name of the same site cannot write."""
        origin = h.get("origin")
        if origin is None:
            return None
        # A page whose referrer policy is no-referrer says "null" even to its
        # own origin; Sec-Fetch-Site is the browser's, and says which it is.
        if origin == "null" and h.get("sec-fetch-site") == "same-origin":
            return None
        try:
            at = urlsplit(origin).netloc.lower()
        except ValueError:
            return origin
        own = {h.get("host", "").lower(), h.get("x-forwarded-host", "").lower()} - {""}
        return None if at and at in own else origin

    async def _enter(self, scope, send, h: dict[str, str]) -> bool:
        """Trade a ticket on the frame's first address for the pass, as a
        cookie of this host, and send the browser on to the same address
        without it. True when it answered. A ticket that is no good is only
        taken off: the pass the browser already has may still be."""
        query = scope.get("query_string") or b""
        if TICKET_PARAM.encode() not in query:
            return False
        pairs = parse_qsl(query.decode("latin-1"), keep_blank_values=True)
        tickets = [v for k, v in pairs if k == TICKET_PARAM]
        rest = urlencode([(k, v) for k, v in pairs if k != TICKET_PARAM])
        scope["query_string"] = rest.encode("latin-1")
        if scope["type"] != "http" or scope.get("method") != "GET" or not tickets:
            return False
        got = pass_claims(self.key, tickets[-1], kind="ticket")
        if got is None or self._admitted(tickets[-1], kind="ticket", h=h) is None:
            return False
        person, device, email, _ = got
        origin = self._origin(scope, h)
        secure = "; Secure" if origin.startswith("https://") else ""
        cookie = (f"{PASS_COOKIE}={mint(self.key, person, device=device, email=email)}; Max-Age={PASS_TTL_S}; "
                  f"Path=/; HttpOnly; SameSite=Lax{secure}")
        path = scope.get("raw_path") or scope["path"].encode()
        # One leading slash: "//elsewhere/" would be another host's address.
        where = "/" + path.decode("latin-1").lstrip("/\\") + (f"?{rest}" if rest else "")
        await send({"type": "http.response.start", "status": 303,
                    "headers": [(b"location", where.encode("latin-1")),
                                (b"set-cookie", cookie.encode("latin-1")),
                                (b"cache-control", b"no-store")]})
        await send({"type": "http.response.body", "body": b""})
        return True

    SESSION_KEEP_S = 300.0

    async def _session(self, person: str) -> str | None:
        """The person's session, read from where it is kept at most every five
        minutes (a keychain read is a process, and Plane's page is dozens of
        requests), and never on the loop's own thread."""
        hit = self._sessions.get(person)
        if hit and time.monotonic() - hit[1] < self.SESSION_KEEP_S:
            return hit[0]
        try:
            value = await asyncio.to_thread(self.session_for, person) or None
        except Exception:  # noqa: BLE001 - no session is Plane's own sign-in
            log.warning("no Plane session for %s", person)
            value = None
        self._sessions[person] = (value, time.monotonic())
        return value

    async def _signed_in(self, h: dict[str, str]) -> str | None:
        """The session to sign this request in with: the person's own, when
        the browser carries none of its own. A browser signed in by hand
        keeps its own. One that carries the person's own session was handed
        it by an earlier version of this gateway: it is signed in the same
        way, and `_http` takes the cookie back."""
        person = self._holder(h)
        if not person:
            return None
        own = _cookies(h.get("cookie", "")).get(self.SESSION_COOKIE)
        session = await self._session(person)
        if own is not None and own != session:
            return None
        return session

    def _upstream_headers(self, h: dict[str, str], skip: set[str]) -> list[tuple[str, str]]:
        out = []
        for k, v in h.items():
            if k in skip or k.startswith("cf-") or k in ("x-forwarded-proto", "x-forwarded-for", "cdn-loop"):
                continue
            if k == "cookie":
                v = _without_pass(v)
                if not v:
                    continue
            elif k == "origin":
                v = self.upstream
            elif k == "referer":
                p = urlsplit(v)
                v = self.upstream + (p.path or "/") + (f"?{p.query}" if p.query else "")
            out.append((k, v))
        # httpx asks for gzip when nothing is said, and the body is passed on
        # as it came: a client that did not ask must not get it compressed.
        if "accept-encoding" not in h:
            out.append(("accept-encoding", "identity"))
        return out

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "lifespan":
            while True:
                msg = await receive()
                if msg["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif msg["type"] == "lifespan.shutdown":
                    if self._owns_client:
                        await self.client.aclose()
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        h = self._headers(scope)
        # CF-Connecting-IP is cloudflared's, and cloudflared is on loopback:
        # from any other peer the header is the client's own, and the request
        # is refused before its pass is looked at (security.TunnelGate).
        forged = forged_peer(scope)
        if forged is not None:
            self._told(forged, "board request carrying CF-Connecting-IP from %s refused: "
                               "only cloudflared on this machine may send it", forged)
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
                return
            await send({"type": "http.response.start", "status": 403,
                        "headers": [(b"content-type", b"application/json")]})
            await send({"type": "http.response.body", "body": b'{"detail":"forbidden"}'})
            return
        foreign = self._foreign(h)
        if foreign is not None:
            self._told(f"origin {foreign}", "board request from another page (%s) refused", foreign)
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
                return
            await send({"type": "http.response.start", "status": 403,
                        "headers": [(b"content-type", b"application/json")]})
            await send({"type": "http.response.body", "body": b'{"detail":"forbidden"}'})
            return
        if await self._enter(scope, send, h):
            return
        if self._holder(h) is None:
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 4401})
                return
            body = (b"<!doctype html><meta charset=utf-8><title>Divan</title>"
                    b"<body style=\"font:15px system-ui;padding:40px;color:#888\">"
                    b"Open the board from Divan.</body>")
            await send({"type": "http.response.start", "status": 401,
                        "headers": [(b"content-type", b"text/html; charset=utf-8"),
                                    (b"cache-control", b"no-store")]})
            await send({"type": "http.response.body", "body": body})
            return
        session = await self._signed_in(h)
        handed = session is not None and self.SESSION_COOKIE in _cookies(h.get("cookie", ""))
        if session and not handed:
            h = {**h, "cookie": "; ".join(c for c in (h.get("cookie", ""), f"{self.SESSION_COOKIE}={session}") if c)}
        if scope["type"] == "websocket":
            await self._ws(scope, receive, send, h)
        else:
            await self._http(scope, receive, send, h, session, handed)

    def _target_url(self, scope) -> httpx.URL | None:
        raw = scope.get("raw_path") or scope["path"].encode("latin-1")
        clean = b"/" + raw.lstrip(b"/\\")
        qs = scope.get("query_string") or b""
        try:
            url = self._upstream_url.copy_with(raw_path=clean + (b"?" + qs if qs else b""))
        except httpx.InvalidURL:
            return None
        if (url.scheme, url.host, url.port, url.userinfo) != (
            self._upstream_url.scheme, self._upstream_url.host, self._upstream_url.port, b""
        ):
            return None
        return url

    async def _http(self, scope, receive, send, h, session: str | None = None, handed: bool = False) -> None:
        url = self._target_url(scope)
        if url is None:
            await send({"type": "http.response.start", "status": 400,
                        "headers": [(b"content-type", b"text/plain; charset=utf-8")]})
            await send({"type": "http.response.body", "body": b"Invalid board path."})
            return
        clean_path = url.raw_path.decode("latin-1").split("?", 1)[0]

        async def body():
            while True:
                msg = await receive()
                if msg["type"] == "http.disconnect":
                    return
                chunk = msg.get("body", b"")
                if chunk:
                    yield chunk
                if not msg.get("more_body"):
                    return

        method = scope["method"]
        has_body = method not in ("GET", "HEAD", "OPTIONS") or "content-length" in h
        content = body() if has_body else None
        created = CREATE.match(clean_path) if method == "POST" else None
        if created:
            # A new work item: read it whole, and refuse it without a "who".
            raw = b"".join([c async for c in body()])
            content = raw
            why = await self._unowned(created.group(1), raw, h)
            if why:
                await send({"type": "http.response.start", "status": 400,
                            "headers": [(b"content-type", b"application/json")]})
                await send({"type": "http.response.body",
                            "body": json.dumps({"error": why, "detail": why}).encode()})
                return
        req = self.client.build_request(
            method, url, headers=self._upstream_headers(h, _HOP), content=content)
        # A built file is judged by the path Plane is asked for ("/x/../" is
        # folded by then), and asked for whole: a 304 has no type to tell it
        # from the page Plane answers for a missing file, and a copy kept
        # before this header would be checked again forever.
        asset = ASSET.fullmatch(req.url.raw_path.decode("ascii").split("?")[0]) is not None
        if asset:
            for k in ("if-none-match", "if-modified-since"):
                req.headers.pop(k, None)
        try:
            r = await self.client.send(req, stream=True)
        except httpx.HTTPError as e:
            log.warning("plane unreachable: %s", e)
            msg = b"Plane does not answer."
            await send({"type": "http.response.start", "status": 502,
                        "headers": [(b"content-type", b"text/plain; charset=utf-8")]})
            await send({"type": "http.response.body", "body": msg})
            return
        try:
            origin = self._origin(scope, h)
            headers = self._response_headers(r.headers.multi_items(), origin)
            # The person's session stays on this side. Plane renews the
            # cookie it was sent, and passed on that renewal would hand the
            # browser the session itself.
            if session:
                mine = f"{self.SESSION_COOKIE}={session}".encode("latin-1")
                headers = [(k, v) for k, v in headers
                           if not (k == b"set-cookie" and (v == mine or v.startswith(mine + b";")))]
                if handed:
                    headers.append((b"set-cookie", f"{self.SESSION_COOKIE}=; Max-Age=0; Path=/".encode()))
            if r.headers.get("content-type", "").startswith("text/html") and r.status_code == 200:
                page = with_lock((await r.aread()).decode("utf-8", "replace"), *self.labels).encode()
                # A page is never kept: it names the build's assets, and a page
                # kept from before a patch (ops/plane) keeps the old build.
                headers = [(k, v) for k, v in headers
                           if k not in (b"content-length", b"content-encoding", b"cache-control", b"expires")]
                headers.append((b"cache-control", b"no-cache"))
                headers.append((b"content-length", str(len(page)).encode()))
                await send({"type": "http.response.start", "status": 200, "headers": headers})
                await send({"type": "http.response.body", "body": page})
                return
            # A built file is kept; one that sets a cookie is nobody's to share.
            if asset and r.status_code == 200 and all(k != b"set-cookie" for k, _ in headers):
                headers = [(k, v) for k, v in headers if k not in (b"cache-control", b"expires")]
                headers.append((b"cache-control", KEEP_ASSET))
            await send({"type": "http.response.start", "status": r.status_code, "headers": headers})
            async for chunk in r.aiter_raw():
                await send({"type": "http.response.body", "body": chunk, "more_body": True})
            await send({"type": "http.response.body", "body": b""})
        finally:
            await r.aclose()

    LABELS_KEEP_S = 60.0

    async def _unowned(self, ws: str, raw: bytes, h: dict[str, str]) -> str | None:
        """Why a new work item may not be made, or None when it may: it must
        carry the queue's or the person label (self.labels)."""
        try:
            ids = [str(x) for x in (json.loads(raw or b"{}").get("label_ids") or [])]
        except (ValueError, AttributeError):
            return None  # not the shape this guards; Plane answers it
        names = await self._label_names(ws, h)
        if names is None:
            return None  # cannot tell: Plane decides, the sync bounces it later
        from .plane_sync import who
        if who([names.get(i, "") for i in ids], *self.labels):
            return None
        return must_say_who(*self.labels)

    async def _label_names(self, ws: str, h: dict[str, str]) -> dict[str, str] | None:
        hit = self._label_cache.get(ws)
        if hit and time.monotonic() - hit[1] < self.LABELS_KEEP_S:
            return hit[0]
        try:
            r = await self.client.get(f"{self.upstream}/api/workspaces/{ws}/labels/",
                                      headers=self._upstream_headers(h, _HOP | {"content-length", "content-type"}))
            r.raise_for_status()
            names = {str(x["id"]): str(x["name"]) for x in r.json()}
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return None
        self._label_cache[ws] = (names, time.monotonic())
        return names

    def _response_headers(self, items, origin: str) -> list[tuple[bytes, bytes]]:
        out = []
        for k, v in items:
            lk = k.lower()
            if lk in _HOP or lk == "x-frame-options":
                continue
            if lk == "content-security-policy":
                v = "; ".join(d for d in (p.strip() for p in v.split(";"))
                              if d and not d.lower().startswith("frame-ancestors"))
                if not v:
                    continue
            if lk == "location" and (
                v == self.upstream
                or v.startswith((self.upstream + "/", self.upstream + "?", self.upstream + "#"))
            ):
                v = origin + v[len(self.upstream):]
            out.append((lk.encode("latin-1"), v.encode("latin-1")))
        out.append((b"content-security-policy",
                    f"frame-ancestors 'self' {self.ancestors}".strip().encode("latin-1")))
        return out

    async def _ws(self, scope, receive, send, h) -> None:
        target = self._target_url(scope)
        if target is None:
            await send({"type": "websocket.close", "code": 1008})
            return
        ws_scheme = "wss" if self._upstream_url.scheme == "https" else "ws"
        url = str(target.copy_with(scheme=ws_scheme))
        protocols = [p.strip() for p in h.get("sec-websocket-protocol", "").split(",") if p.strip()]
        msg = await receive()  # websocket.connect
        if msg["type"] != "websocket.connect":
            return
        at = {}
        if self.via:
            v = urlsplit(self.via)
            url = str(target.copy_with(scheme="ws"))
            at = {"host": v.hostname, "port": v.port}
            if PROXY_ARG:
                at["proxy"] = None       # a port on this machine is no proxy's to dial
        try:
            up = await websockets.connect(
                url, **at, additional_headers=self._upstream_headers(h, _WS_SKIP | {"origin"}),
                origin=self.upstream, subprotocols=protocols or None,
                open_timeout=10, ping_interval=None, max_size=None)
        except Exception as e:  # noqa: BLE001 - any failure is "Plane does not answer"
            log.warning("plane websocket refused: %s", e)
            await send({"type": "websocket.close", "code": 1011})
            return
        await send({"type": "websocket.accept", "subprotocol": up.subprotocol})

        async def down():
            try:
                async for m in up:
                    if isinstance(m, bytes):
                        await send({"type": "websocket.send", "bytes": m})
                    else:
                        await send({"type": "websocket.send", "text": m})
            except websockets.ConnectionClosed:
                pass

        async def upward():
            while True:
                m = await receive()
                if m["type"] == "websocket.disconnect":
                    return
                if m.get("bytes") is not None:
                    await up.send(m["bytes"])
                elif m.get("text") is not None:
                    await up.send(m["text"])

        async def paired():
            # A board socket outlives no revoke: asked again every few seconds.
            while self._holder(h) is not None:
                await asyncio.sleep(self.RECHECK_S)

        tasks = [asyncio.create_task(down()), asyncio.create_task(upward()), asyncio.create_task(paired())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in tasks:
                t.cancel()
            await up.close()
            try:
                await send({"type": "websocket.close", "code": 1000})
            except Exception:  # noqa: BLE001 - already closed
                pass
