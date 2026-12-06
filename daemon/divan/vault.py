"""The person's passwords: a Vaultwarden account this daemon holds for them.

Divan keeps no passwords of its own. They live on a Vaultwarden server
(Bitwarden's protocol, end-to-end encrypted), in an account whose master
password is in this computer's keychain. The daemon signs in, decrypts here,
and gives the panel and the phone a list with no password in it; a password
leaves only on `vault.reveal`, to the device that asked. Sharing is the
server's own: an item saved into an organization's collection is seen by every
member that collection is given to.

`[vault]` in config.toml, written by hand; without all three there is no vault:

    [vault]
    url = "http://127.0.0.1:8096"
    email = "agent-navi@grinavigasyon.com"
    password_item = "rac-secret-vaultwarden-agent-navi"

Only login items (Bitwarden's type 1) are listed; cards, notes and identities
are left out. Only PBKDF2 accounts sign in, the kind the machine's setup script
makes. An item stays where it was saved: moving one between the person's own
vault and a collection is not offered. Nothing here logs a value.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

from cryptography.hazmat.primitives import hashes, padding as sympad, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.hkdf import HKDFExpand

from . import secret_share

log = logging.getLogger("rac.vault")

LOGIN = 1
#: How long one sync answers a list: a phone that reopens the screen does not
#: decrypt the whole vault again, and a save forgets it at once.
SYNC_TTL_S = 15.0
TIMEOUT_S = 15.0
#: Who is asking, as Bitwarden's web vault says it: the server logs every
#: request without them as an error.
CLIENT = {"Bitwarden-Client-Name": "web", "Bitwarden-Client-Version": "2025.12.0", "Device-Type": "10"}
#: Old passwords a changed item keeps, as Bitwarden's own clients do.
HISTORY = 5
#: Plain-text sizes in UTF-8 bytes; the server limits a sealed note to 10,000 characters.
MAX_LEN = {"name": 1000, "username": 1000, "password": 1000, "uri": 2000, "notes": 7000}
#: The PBKDF2 rounds a server may ask for: below is not Bitwarden's, above
#: would hold a thread for seconds on every sign-in.
ITERATIONS = (100_000, 2_000_000)
#: A refused sign-in is not tried again for this long: every daemon on the
#: Mac dials the server from 127.0.0.1, and its login limit is per address.
AUTH_BACKOFF_S = 60.0


class VaultError(Exception):
    """Why the vault did not answer. The message never contains a value."""

    def __init__(self, message: str, code: str):
        super().__init__(message)
        self.code = code


# ── Bitwarden's encryption ──────────────────────────────────────────────────

def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def encrypt(key: bytes, data: bytes) -> str:
    """An EncString of type 2: AES-256-CBC, then HMAC-SHA256 over the IV and
    the ciphertext. `key` is 64 bytes, the AES half first."""
    iv = os.urandom(16)
    padder = sympad.PKCS7(128).padder()
    data = padder.update(data) + padder.finalize()
    enc = Cipher(algorithms.AES(key[:32]), modes.CBC(iv)).encryptor()
    ct = enc.update(data) + enc.finalize()
    mac = hmac.new(key[32:], iv + ct, hashlib.sha256).digest()
    return f"2.{_b64(iv)}|{_b64(ct)}|{_b64(mac)}"


def _kind(value: str) -> str:
    """An EncString's type, for a message: never more of the value than that."""
    kind = str(value).partition(".")[0]
    return kind if kind.isdigit() and len(kind) <= 2 else "?"


def decrypt(key: bytes, value: str) -> bytes:
    """The bytes inside a type-2 EncString, after its MAC is checked."""
    kind, _, rest = str(value).partition(".")
    parts = rest.split("|")
    if kind != "2" or len(parts) != 3 or len(key) != 64:
        raise VaultError(f"an item is encrypted in a way Divan does not read (type {_kind(value)})",
                         "vault_crypto")
    try:
        iv, ct, mac = (base64.b64decode(p) for p in parts)
    except ValueError:
        raise VaultError("an item is damaged", "vault_crypto") from None
    if not hmac.compare_digest(hmac.new(key[32:], iv + ct, hashlib.sha256).digest(), mac):
        raise VaultError("an item did not decrypt with this account's key", "vault_crypto")
    dec = Cipher(algorithms.AES(key[:32]), modes.CBC(iv)).decryptor()
    unpadder = sympad.PKCS7(128).unpadder()
    try:
        return unpadder.update(dec.update(ct) + dec.finalize()) + unpadder.finalize()
    except ValueError:
        raise VaultError("an item is damaged", "vault_crypto") from None


def rsa_decrypt(private_der: bytes, value: str) -> bytes:
    """An organization's key, sealed to this account's RSA key (types 3 and 4)."""
    kind, _, rest = str(value).partition(".")
    algo = {"3": hashes.SHA256(), "4": hashes.SHA1()}.get(kind)
    if algo is None:
        raise VaultError(f"an organization key is sealed in a way Divan does not read (type {_kind(value)})",
                         "vault_crypto")
    try:
        key = serialization.load_der_private_key(private_der, None)
        return key.decrypt(base64.b64decode(rest.split("|")[0]),  # type: ignore[union-attr]
                           padding.OAEP(padding.MGF1(algo), algo, None))
    except (ValueError, TypeError):
        raise VaultError("an organization key did not open with this account's key", "vault_crypto") from None


def uri_checksum(key: bytes, uri: str) -> str:
    """What Bitwarden's apps check an address against: the sealed base64 of its
    SHA-256. An address without it, on an item with its own key, is dropped
    by those apps, and their next save deletes it."""
    return encrypt(key, _b64(hashlib.sha256(uri.encode()).digest()).encode())


def master_keys(password: str, email: str, iterations: int) -> tuple[bytes, str]:
    """The stretched master key (64 bytes) and the hash the server checks."""
    master = hashlib.pbkdf2_hmac("sha256", password.encode(), email.strip().lower().encode(),
                                 iterations, 32)
    server_hash = _b64(hashlib.pbkdf2_hmac("sha256", master, password.encode(), 1, 32))
    stretched = (HKDFExpand(hashes.SHA256(), 32, b"enc").derive(master)
                 + HKDFExpand(hashes.SHA256(), 32, b"mac").derive(master))
    return stretched, server_hash


# ── the server ──────────────────────────────────────────────────────────────

Fetch = Callable[[str, str, Any, bool, dict], "tuple[int, Any]"]


def _http(method: str, url: str, body: Any, form: bool, headers: dict) -> tuple[int, Any]:
    """One request; (status, parsed JSON or text). Blocking: run it in a thread."""
    data = None
    headers = {**CLIENT, **headers}
    if body is not None:
        if form:
            data = urllib.parse.urlencode(body).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        else:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
            status, raw = resp.status, resp.read()
    except urllib.error.HTTPError as e:
        status, raw = e.code, e.read()
    except (urllib.error.URLError, OSError) as e:
        raise VaultError(f"the vault server does not answer ({getattr(e, 'reason', e)})",
                         "vault_unreachable") from None
    try:
        return status, json.loads(raw) if raw else None
    except ValueError:
        return status, raw.decode(errors="replace")


def _dicts(value: Any) -> list[dict]:
    """The objects of a list in a server answer; anything else is skipped."""
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _server_says(answer: Any) -> str:
    """The reason in an error answer, for the message the person reads."""
    if isinstance(answer, dict):
        for k in ("message", "Message", "error_description"):
            if isinstance(answer.get(k), str) and answer[k]:
                return answer[k]
        model = answer.get("errorModel") or answer.get("ErrorModel") or {}
        if isinstance(model, dict) and model.get("message"):
            return str(model["message"])
    return "no reason given"


class Vault:
    """One daemon's account: signed in on first use and kept signed in by its
    refresh token. Its keys live only in this process's memory."""

    def __init__(self, conf: Callable[[], dict], *, read_secret: Callable[[str], str | None] = secret_share.read,
                 fetch: Fetch = _http):
        self._conf = conf
        self._read = read_secret
        self._fetch = fetch
        self._lock = asyncio.Lock()
        self._seen: dict = {}
        self._reset()

    def _reset(self) -> None:
        self._token = ""
        self._refresh = ""
        self._expires = 0.0
        self._user_key = b""
        self._private = b""
        self._sync: dict | None = None
        self._synced = 0.0
        self._org_keys: dict[str, bytes] = {}
        self._user_id = ""
        self._refused: tuple[float, VaultError] | None = None

    # ── settings ──
    def _settings(self) -> tuple[str, str, str]:
        conf = self._conf() or {}
        if conf != self._seen:  # edited by hand: whoever was signed in is not the account now
            self._seen = dict(conf)
            self._reset()
        url = str(conf.get("url") or "").strip().rstrip("/")
        email = str(conf.get("email") or "").strip().lower()
        item = str(conf.get("password_item") or "").strip()
        if not (url and email and item):
            raise VaultError("there is no password vault on this computer", "vault_not_set_up")
        return url, email, item

    # ── requests ──
    async def _call(self, method: str, path: str, body: Any = None, *, form: bool = False,
                    auth: bool = True) -> Any:
        url, _, _ = self._settings()
        for attempt in (1, 2):
            headers = {"Authorization": f"Bearer {await self._bearer()}"} if auth else {}
            status, answer = await asyncio.to_thread(self._fetch, method, url + path, body, form, headers)
            if status == 401 and auth:
                self._token = ""  # revoked or expired early: sign in again, once
                if attempt == 1:
                    continue
                raise VaultError("the vault does not accept this account's sign-in", "vault_auth")
            if status >= 400:
                raise VaultError(f"the vault refused it: {_server_says(answer)}", "vault_refused")
            return answer
        raise AssertionError("unreachable")

    async def _bearer(self) -> str:
        if self._token and time.time() < self._expires:
            return self._token
        if self._refresh and await self._renew():
            return self._token
        await self._sign_in()
        return self._token

    def _took(self, answer: dict) -> None:
        self._token = str(answer.get("access_token") or "")
        self._refresh = str(answer.get("refresh_token") or self._refresh)
        self._expires = time.time() + max(60, int(answer.get("expires_in") or 3600)) - 60

    async def _renew(self) -> bool:
        url, _, _ = self._settings()
        status, answer = await asyncio.to_thread(
            self._fetch, "POST", url + "/identity/connect/token",
            {"grant_type": "refresh_token", "client_id": "web", "refresh_token": self._refresh}, True, {})
        if status != 200 or not isinstance(answer, dict) or not answer.get("access_token"):
            self._refresh = ""
            return False
        self._took(answer)
        return True

    async def _sign_in(self) -> None:
        if self._refused and time.time() < self._refused[0]:
            raise self._refused[1]
        try:
            await self._signing_in()
        except VaultError as e:
            if e.code == "vault_auth":
                self._refused = (time.time() + AUTH_BACKOFF_S, e)
            raise
        self._refused = None

    async def _signing_in(self) -> None:
        url, email, item = self._settings()
        status, pre = await asyncio.to_thread(self._fetch, "POST", url + "/identity/accounts/prelogin",
                                              {"email": email}, False, {})
        if status != 200 or not isinstance(pre, dict):
            raise VaultError(f"the vault did not answer the sign-in ({status})", "vault_unreachable")
        pre = {k[:1].lower() + k[1:]: v for k, v in pre.items()}  # older servers capitalise
        if pre.get("kdf") not in (0, None):
            raise VaultError("this vault account uses Argon2; Divan signs in only with PBKDF2 accounts",
                             "vault_kdf")
        rounds = pre.get("kdfIterations")
        if not isinstance(rounds, int) or not ITERATIONS[0] <= rounds <= ITERATIONS[1]:
            raise VaultError(f"the vault asks for {rounds if isinstance(rounds, int) else 'unknown'} PBKDF2 rounds; Divan takes "
                             f"{ITERATIONS[0]} to {ITERATIONS[1]}", "vault_kdf")
        password = await asyncio.to_thread(self._read, item)
        if not password:
            raise VaultError(f"the vault password is not in the keychain ({item})", "vault_no_password")
        stretched, server_hash = await asyncio.to_thread(master_keys, password, email, rounds)
        del password
        status, answer = await asyncio.to_thread(self._fetch, "POST", url + "/identity/connect/token", {
            "grant_type": "password", "username": email, "password": server_hash,
            "scope": "api offline_access", "client_id": "web", "deviceType": 10,
            "deviceIdentifier": str(uuid.uuid5(uuid.NAMESPACE_URL, f"divan-vault:{email}")),
            "deviceName": "Divan",
        }, True, {})
        if status != 200 or not isinstance(answer, dict):
            raise VaultError(f"the vault refused this account's sign-in: {_server_says(answer)}", "vault_auth")
        try:
            user_key = decrypt(stretched, answer.get("Key") or answer.get("key") or "")
            private = decrypt(user_key, answer.get("PrivateKey") or answer.get("privateKey") or "")
        except VaultError:
            raise VaultError("this account's keys do not open with its password", "vault_auth") from None
        self._took(answer)
        self._user_key, self._private = user_key, private
        log.info("vault: signed in as %s", email)

    # ── reading ──
    async def _load(self, fresh: bool = False) -> dict:
        if not fresh and self._sync is not None and time.time() - self._synced < SYNC_TTL_S:
            return self._sync
        sync = await self._call("GET", "/api/sync?excludeDomains=true")
        if not isinstance(sync, dict):
            raise VaultError("the vault answered something that is not a vault", "vault_refused")
        org_keys = {}
        for org in _dicts((sync.get("profile") or {}).get("organizations")):
            if org.get("key") and org.get("status") == 2:  # confirmed members hold the key
                try:
                    org_keys[org["id"]] = rsa_decrypt(self._private, org["key"])
                except Exception as e:  # one organization's key, not the whole vault
                    log.warning("vault: organization %s: %s", org.get("id"), type(e).__name__)
        self._sync, self._synced, self._org_keys = sync, time.time(), org_keys
        self._user_id = str((sync.get("profile") or {}).get("id") or "")
        return sync

    def _key_for(self, cipher: dict) -> bytes:
        org = cipher.get("organizationId")
        base = self._org_keys.get(org) if org else self._user_key
        if not base:
            raise VaultError("this account cannot open that organization's items yet", "vault_crypto")
        return decrypt(base, cipher["key"]) if cipher.get("key") else base

    @staticmethod
    def _text(key: bytes, value: Any) -> str:
        try:
            return decrypt(key, value).decode() if value else ""
        except UnicodeDecodeError:
            raise VaultError("an item holds text that is not UTF-8", "vault_crypto") from None

    def _logins(self, sync: dict) -> list[dict]:
        return [c for c in _dicts(sync.get("ciphers")) if c.get("type") == LOGIN and not c.get("deletedDate")]

    def _find(self, sync: dict, item_id: str) -> dict | None:
        return next((c for c in self._logins(sync) if c.get("id") == item_id), None)

    async def listing(self) -> dict:
        """Every login item and the collections it may go into; no password."""
        async with self._lock:
            sync = await self._load()
            orgs = {o["id"]: str(o.get("name") or "") for o in _dicts((sync.get("profile") or {}).get("organizations"))
                    if isinstance(o.get("id"), str) and o["id"] in self._org_keys}
            collections = []
            for c in _dicts(sync.get("collections")):
                org_id = c.get("organizationId")
                key = self._org_keys.get(org_id) if isinstance(org_id, str) else None
                if not key or not isinstance(c.get("id"), str):
                    continue
                try:
                    name = self._text(key, c.get("name"))
                except Exception:
                    continue
                collections.append({"id": c["id"], "name": name, "org": orgs.get(c["organizationId"], ""),
                                    "read_only": bool(c.get("readOnly"))})
            names = {c["id"]: c["name"] for c in collections}
            items, unreadable = [], 0
            for c in self._logins(sync):
                try:
                    key = self._key_for(c)
                    login = c.get("login") or {}
                    uris = login.get("uris") or []
                    items.append({
                        "id": c["id"],
                        "name": self._text(key, c.get("name")),
                        "username": self._text(key, login.get("username")),
                        "uri": self._text(key, uris[0].get("uri")) if uris else "",
                        "has_password": bool(login.get("password")),
                        "has_notes": bool(c.get("notes")),
                        "shared": bool(c.get("organizationId")),
                        "collections": [names[i] for i in c.get("collectionIds") or [] if i in names],
                        "edit": c.get("edit") is not False,
                        "revised": c.get("revisionDate") or "",
                        "view_password": c.get("viewPassword") is not False,
                    })
                except Exception:  # one odd item, not the whole list; its content is never logged
                    unreadable += 1
            if unreadable:
                log.warning("vault: %d item(s) did not decrypt", unreadable)
            items.sort(key=lambda i: (i["name"].casefold(), i["username"].casefold()))
            collections.sort(key=lambda c: (c["org"].casefold(), c["name"].casefold()))
            return {"items": items, "collections": collections, "unreadable": unreadable}

    async def reveal(self, item_id: str) -> dict:
        """One item's password and notes, for the device that asked."""
        async with self._lock:
            cipher = self._find(await self._load(), item_id) or self._find(await self._load(fresh=True), item_id)
            if cipher is None:
                raise VaultError("that item is not in the vault", "vault_missing")
            if cipher.get("viewPassword") is False:
                raise VaultError("this item's password is hidden from this account", "vault_hidden")
            key = self._key_for(cipher)
            return {"password": self._text(key, (cipher.get("login") or {}).get("password")),
                    "notes": self._text(key, cipher.get("notes"))}

    # ── writing ──
    async def save(self, d: dict) -> dict:
        """Add an item, or change one. On a change, a field left out stays as
        it is, and a replaced password goes into the item's history."""
        fields = {}
        for k, most in MAX_LEN.items():
            v = d.get(k)
            if v is None:
                continue
            if not isinstance(v, str):
                raise VaultError(f"{k} must be text", "vault_invalid")
            if len(v.encode()) > most:
                raise VaultError(f"{k} is too long", "vault_invalid")
            fields[k] = v.strip() if k in ("name", "username", "uri") else v
        for k in ("id", "collection_id"):
            if d.get(k) is not None and not isinstance(d[k], str):
                raise VaultError(f"{k} must be text", "vault_invalid")
        item_id = str(d.get("id") or "")
        if not item_id and not fields.get("name"):
            raise VaultError("an item needs a name", "vault_invalid")
        if item_id and "name" in fields and not fields["name"]:
            raise VaultError("an item needs a name", "vault_invalid")
        async with self._lock:
            sync = await self._load(fresh=True)
            if item_id:
                answer = await self._change(sync, item_id, fields)
            else:
                answer = await self._add(sync, fields, str(d.get("collection_id") or ""))
            self._sync = None
            return {"id": (answer or {}).get("id") or item_id}

    async def _add(self, sync: dict, fields: dict, collection_id: str) -> Any:
        org = None
        if collection_id:
            coll = next((c for c in _dicts(sync.get("collections")) if c.get("id") == collection_id), None)
            if coll is None or not isinstance(coll.get("organizationId"), str) \
                    or coll["organizationId"] not in self._org_keys:
                raise VaultError("that collection is not one this account can use", "vault_invalid")
            if coll.get("readOnly"):
                raise VaultError("that collection is read-only for this account", "vault_read_only")
            org = coll["organizationId"]
        key = self._org_keys[org] if org else self._user_key
        enc = lambda v: encrypt(key, v.encode()) if v else None  # noqa: E731
        cipher = {
            "type": LOGIN, "name": enc(fields["name"]), "notes": enc(fields.get("notes", "")),
            "login": {"username": enc(fields.get("username", "")), "password": enc(fields.get("password", "")),
                      "uris": [{"uri": enc(fields["uri"]), "uriChecksum": uri_checksum(key, fields["uri"]),
                                "match": None}] if fields.get("uri") else None,
                      "totp": None},
            "organizationId": org, "folderId": None, "favorite": False, "reprompt": 0,
            "encryptedFor": self._user_id,
        }
        if org:
            return await self._call("POST", "/api/ciphers/create",
                                    {"cipher": cipher, "collectionIds": [collection_id]})
        return await self._call("POST", "/api/ciphers", cipher)

    async def _change(self, sync: dict, item_id: str, fields: dict) -> Any:
        cipher = self._find(sync, item_id)
        if cipher is None:
            raise VaultError("that item is not in the vault", "vault_missing")
        if cipher.get("edit") is False:
            raise VaultError("this account may only read that item", "vault_read_only")
        key = self._key_for(cipher)  # an item's own key stays its key; every field is sealed with it
        enc = lambda v: encrypt(key, v.encode()) if v else None  # noqa: E731
        login = dict(cipher.get("login") or {})
        history = list(cipher.get("passwordHistory") or [])
        if "username" in fields:
            login["username"] = enc(fields["username"])
        if "password" in fields and fields["password"] != self._text(key, login.get("password")):
            if login.get("password"):
                now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
                history = ([{"password": login["password"], "lastUsedDate": now}] + history)[:HISTORY]
            login["password"] = enc(fields["password"])
            login["passwordRevisionDate"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        if "uri" in fields:  # the first address is the one shown; the rest stay
            uris = list(login.get("uris") or [])
            first = {**(uris[0] if uris else {}), "uri": enc(fields["uri"]),
                     "uriChecksum": uri_checksum(key, fields["uri"]) if fields["uri"] else None}
            login["uris"] = (([first] if fields["uri"] else []) + uris[1:]) or None
        body = {
            "type": LOGIN,
            "name": enc(fields["name"]) if "name" in fields else cipher.get("name"),
            "notes": enc(fields["notes"]) if "notes" in fields else cipher.get("notes"),
            "login": login,
            "organizationId": cipher.get("organizationId"),
            "folderId": cipher.get("folderId"),
            "favorite": bool(cipher.get("favorite")),
            "reprompt": cipher.get("reprompt") or 0,
            "key": cipher.get("key"),
            "fields": cipher.get("fields"),
            "passwordHistory": history or None,
            "lastKnownRevisionDate": cipher.get("revisionDate"),
            "encryptedFor": self._user_id,
        }
        return await self._call("PUT", f"/api/ciphers/{urllib.parse.quote(item_id)}", body)

    async def delete(self, item_id: str) -> None:
        """Into the server's trash, where an owner can still restore it."""
        async with self._lock:
            cipher = self._find(await self._load(fresh=True), item_id)
            if cipher is None:
                raise VaultError("that item is not in the vault", "vault_missing")
            if cipher.get("edit") is False:
                raise VaultError("this account may only read that item", "vault_read_only")
            await self._call("PUT", f"/api/ciphers/{urllib.parse.quote(item_id)}/delete")
            self._sync = None
