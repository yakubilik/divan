"""OAuth for the MCP bridge when it is reached over a public HTTPS address.

One person, one password. ChatGPT registers itself (dynamic client
registration), sends the browser to `/authorize`, and this sends it on to a
small page here that asks for the password kept in the keychain. Right password:
an authorization code goes back to ChatGPT, which trades it for tokens. Nothing
else can get a token, and a token only reads (the bridge has no other tools).

The door, in order:
  * a client may only register redirect addresses on OpenAI's own hosts, so a
    stranger cannot use this page to collect a code for themselves;
  * the password page refuses everybody for 15 minutes after 5 wrong tries;
  * codes live 5 minutes, access tokens an hour, refresh tokens 30 days and
    are rotated on use;
  * only hashes of tokens are written to disk (`mcp-oauth.json`, mode 600), so
    the file is no key to the bridge.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import html
import json
import os
import secrets as pysecrets
import subprocess
import time
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from mcp.server.auth.provider import (
    AccessToken, AuthorizationCode, AuthorizationParams, AuthorizeError,
    RefreshToken, RegistrationError, TokenError, construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

from . import keychain
from .config import resolve_home

PASSWORD_SERVICE = os.environ.get("DIVAN_MCP_PASSWORD_SERVICE", "rac-secret-divan-mcp")
#: Where a registered client may send a code. ChatGPT's connector redirect
#: lives on chatgpt.com; the others are OpenAI's other surfaces.
REDIRECT_HOSTS = tuple(h.strip() for h in os.environ.get(
    "DIVAN_MCP_REDIRECT_HOSTS", "chatgpt.com,chat.openai.com,platform.openai.com").split(",") if h.strip())
REDIRECT_PATHS = tuple(p.strip() for p in os.environ.get(
    "DIVAN_MCP_REDIRECT_PATHS", "/connector_platform_oauth_redirect").split(",") if p.strip())
LOGIN_COOKIE = "divan_mcp_login"

CODE_TTL = 300
ACCESS_TTL = 3600
REFRESH_TTL = 30 * 86400
PENDING_TTL = 600
MAX_FAILS = 5
LOCKOUT = 900
SCOPE = "divan.read"


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def keychain_password() -> str | None:
    try:
        out = subprocess.run(["security", "find-generic-password", "-s", PASSWORD_SERVICE, "-w",
                              *keychain.args()],
                             capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.stdout.strip() or None if out.returncode == 0 else None


class Provider:
    """`OAuthAuthorizationServerProvider` for a single person behind one password."""

    def __init__(self, public_url: str, state_path: Path | None = None,
                 password: callable = keychain_password):
        self.public_url = public_url.rstrip("/")
        self.path = state_path or (resolve_home() / "mcp-oauth.json")
        self._password = password
        self.pending: dict[str, tuple[float, str, AuthorizationParams, str]] = {}
        self.codes: dict[str, AuthorizationCode] = {}
        self._auth_lock = asyncio.Lock()
        self.state = self._load()
        now = time.time()
        self.fails: list[float] = [float(t) for t in self.state.get("fails", [])
                                   if isinstance(t, (int, float)) and t > now - LOCKOUT]

    # --- persistence: clients, token hashes and failed tries survive a restart
    def _load(self) -> dict:
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            data = {}
        data.setdefault("clients", {})
        data.setdefault("access", {})
        data.setdefault("refresh", {})
        data.setdefault("fails", [])
        return data

    def _save(self) -> None:
        now = time.time()
        for kind in ("access", "refresh"):
            self.state[kind] = {k: v for k, v in self.state[kind].items()
                                if not v.get("expires_at") or v["expires_at"] > now}
        self.fails = [t for t in self.fails if t > now - LOCKOUT]
        self.state["fails"] = self.fails
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(self.state, indent=1))
        tmp.replace(self.path)

    # --- clients -------------------------------------------------------------
    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        raw = self.state["clients"].get(client_id)
        return OAuthClientInformationFull.model_validate(raw) if raw else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        for uri in client_info.redirect_uris or []:
            u = urlparse(str(uri))
            local = (u.scheme == "http" and u.hostname in ("127.0.0.1", "localhost")
                     and "localhost" in REDIRECT_HOSTS)
            if u.username or u.password or u.fragment:
                raise RegistrationError("invalid_redirect_uri",
                                        "redirect address may not carry credentials or a fragment")
            if u.scheme != "https" and not local:
                raise RegistrationError("invalid_redirect_uri", "redirects must be https")
            if u.hostname not in REDIRECT_HOSTS:
                raise RegistrationError("invalid_redirect_uri", f"{u.hostname} may not receive codes here")
            if not local and REDIRECT_PATHS and u.path not in REDIRECT_PATHS:
                raise RegistrationError("invalid_redirect_uri", f"{u.path or '/'} is not an allowed callback path")
        self.state["clients"][client_info.client_id] = client_info.model_dump(mode="json", exclude_none=True)
        self._save()

    # --- the password step ---------------------------------------------------
    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        now = time.time()
        self.pending = {k: v for k, v in self.pending.items() if v[0] > now}
        rid = pysecrets.token_urlsafe(24)
        self.pending[rid] = (now + PENDING_TTL, client.client_id, params, "")
        return f"{self.public_url}/login?r={rid}"

    def wrap_authorize(self, asgi_app):
        """Tie each `/authorize` redirect to the browser that opened it."""
        secure = "; Secure" if self.public_url.startswith("https://") else ""

        async def wrapped(scope, receive, send):
            if scope.get("type") != "http":
                await asgi_app(scope, receive, send)
                return
            had = ""
            for k, v in scope.get("headers") or ():
                if k.lower() == b"cookie":
                    jar = SimpleCookie()
                    try:
                        jar.load(v.decode("latin-1"))
                        if LOGIN_COOKIE in jar:
                            had = jar[LOGIN_COOKIE].value
                    except Exception:
                        pass

            async def send_bound(msg):
                if msg.get("type") == "http.response.start" and msg.get("status") == 302:
                    headers = list(msg.get("headers") or ())
                    loc = next((v.decode("latin-1") for k, v in headers if k.lower() == b"location"), "")
                    if loc.startswith(f"{self.public_url}/login?"):
                        rid = (parse_qs(urlparse(loc).query).get("r") or [""])[0]
                        entry = self.pending.get(rid)
                        if entry:
                            token = had if len(had) >= 32 else pysecrets.token_urlsafe(24)
                            self.pending[rid] = (entry[0], entry[1], entry[2], _hash(token))
                            cookie = (f"{LOGIN_COOKIE}={token}; Max-Age={PENDING_TTL}; Path=/; "
                                      f"HttpOnly; SameSite=Lax{secure}")
                            headers.append((b"set-cookie", cookie.encode("latin-1")))
                            msg = {**msg, "headers": headers}
                await send(msg)

            await asgi_app(scope, receive, send_bound)

        return wrapped

    def locked(self) -> bool:
        now = time.time()
        self.fails = [t for t in self.fails if t > now - LOCKOUT]
        return len(self.fails) >= MAX_FAILS

    async def login_page(self, request: Request) -> Response:
        rid = request.query_params.get("r") or ""
        form = None
        if request.method == "POST":
            form = await request.form()
            rid = str(form.get("r") or "")
        entry = self.pending.get(rid)
        if not entry or entry[0] < time.time():
            return _page("This sign-in has expired. Start again from ChatGPT.", status=400)
        _, client_id, params, browser_hash = entry
        cookie = request.cookies.get(LOGIN_COOKIE) or ""
        if not browser_hash or not cookie or not hmac.compare_digest(_hash(cookie), browser_hash):
            return _page("Open this sign-in in the browser that started it.", status=403)
        raw_client = self.state["clients"].get(client_id) or {}
        client_name = str(raw_client.get("client_name") or client_id or "Client").strip()
        redirect_to = str(params.redirect_uri)
        if request.method == "GET":
            return _page(None, rid=rid, client_name=client_name, redirect_uri=redirect_to)
        async with self._auth_lock:
            entry = self.pending.get(rid)
            if not entry or entry[0] < time.time():
                return _page("This sign-in has expired. Start again from ChatGPT.", status=400)
            if self.locked():
                return _page("Too many wrong passwords. Try again in 15 minutes.", status=429,
                             client_name=client_name, redirect_uri=redirect_to)
            given = str((form.get("password") if form else "") or "")
            expected = await asyncio.to_thread(self._password)       # a `security` run
            if not expected or not hmac.compare_digest(given.encode(), expected.encode()):
                self.fails.append(time.time())
                self._save()
                return _page("Wrong password.", rid=rid, status=401,
                             client_name=client_name, redirect_uri=redirect_to)
            del self.pending[rid]
            code = pysecrets.token_urlsafe(32)
            self.codes[code] = AuthorizationCode(
                code=code, scopes=params.scopes or [SCOPE], expires_at=time.time() + CODE_TTL,
                client_id=client_id, code_challenge=params.code_challenge,
                redirect_uri=params.redirect_uri,
                redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
                resource=params.resource, subject="owner")
        return RedirectResponse(construct_redirect_uri(str(params.redirect_uri), code=code, state=params.state),
                                status_code=302)

    # --- codes and tokens ----------------------------------------------------
    async def load_authorization_code(self, client, authorization_code: str):
        code = self.codes.get(authorization_code)
        if not code or code.client_id != client.client_id or code.expires_at < time.time():
            return None
        return code

    def _issue(self, client_id: str, scopes: list[str], resource: str | None) -> OAuthToken:
        access, refresh = pysecrets.token_urlsafe(32), pysecrets.token_urlsafe(32)
        now = int(time.time())
        common = {"client_id": client_id, "scopes": scopes, "resource": resource}
        self.state["access"][_hash(access)] = {**common, "expires_at": now + ACCESS_TTL}
        self.state["refresh"][_hash(refresh)] = {**common, "expires_at": now + REFRESH_TTL}
        self._save()
        return OAuthToken(access_token=access, expires_in=ACCESS_TTL, scope=" ".join(scopes),
                          refresh_token=refresh)

    async def exchange_authorization_code(self, client, authorization_code: AuthorizationCode) -> OAuthToken:
        if self.codes.pop(authorization_code.code, None) is None:
            raise TokenError("invalid_grant", "code already used")
        return self._issue(client.client_id, authorization_code.scopes, authorization_code.resource)

    async def load_refresh_token(self, client, refresh_token: str):
        raw = self.state["refresh"].get(_hash(refresh_token))
        if not raw or raw["client_id"] != client.client_id or raw["expires_at"] < time.time():
            return None
        return RefreshToken(token=refresh_token, subject="owner", **raw)

    async def exchange_refresh_token(self, client, refresh_token: RefreshToken, scopes: list[str]) -> OAuthToken:
        if self.state["refresh"].pop(_hash(refresh_token.token), None) is None:
            raise TokenError("invalid_grant", "refresh token already used")
        return self._issue(client.client_id, scopes or refresh_token.scopes, refresh_token.resource)

    async def load_access_token(self, token: str):
        raw = self.state["access"].get(_hash(token))
        if not raw or raw["expires_at"] < time.time():
            return None
        return AccessToken(token=token, subject="owner", **raw)

    async def revoke_token(self, token) -> None:
        h = _hash(token.token)
        self.state["access"].pop(h, None)
        self.state["refresh"].pop(h, None)
        self._save()


def _page(error: str | None, rid: str = "", status: int = 200,
          *, client_name: str = "", redirect_uri: str = "") -> HTMLResponse:
    form = "" if not rid else f"""
<form method="post" action="/login">
  <input type="hidden" name="r" value="{html.escape(rid)}">
  <input type="password" name="password" placeholder="Password" autofocus autocomplete="current-password">
  <button type="submit">Allow read access</button>
</form>"""
    err = f'<p class="err">{html.escape(error)}</p>' if error else ""
    if client_name or redirect_uri:
        who = html.escape(client_name or "Client")
        dest = html.escape(redirect_uri)
        about = (f"<p><strong>{who}</strong> asks to read your chats and tickets on this computer "
                 f"and send a sign-in code to <code>{dest}</code>. It cannot change anything.</p>")
    else:
        about = "<p>Read-only access to your chats and tickets on this computer.</p>"
    return HTMLResponse(f"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Divan</title>
<style>body{{font:16px -apple-system,system-ui,sans-serif;max-width:420px;margin:15vh auto;padding:0 20px}}
code{{word-break:break-all;font-size:13px}}
input,button{{font:inherit;width:100%;padding:12px;margin:6px 0;box-sizing:border-box;border-radius:10px;border:1px solid #ccc}}
button{{background:#111;color:#fff;border:0}}.err{{color:#b00}}</style></head><body>
<h2>Divan</h2>{about}
{err}{form}</body></html>""", status_code=status, headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY"})
