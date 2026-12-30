"""The person's passwords (vault.py), against a stand-in Vaultwarden.

The stand-in speaks the few routes the daemon uses and keeps its items sealed
the way the real server's clients seal them, so what is checked here is the
encryption as much as the requests. Nothing here reaches a network or a
keychain.
"""
from __future__ import annotations

import asyncio
import base64
import os
import re

from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from divan import secret_values, vault
from divan.vault import VaultError, decrypt, encrypt
from divan.vault_lock import VaultLock

EMAIL = "agent@example.com"
PASSWORD = "correct horse battery staple"
ITERATIONS = 1000
CONF = {"url": "http://vault.test", "email": EMAIL, "password_item": "rac-secret-vault-test"}


def _sealed_for(public_key, data: bytes) -> str:
    return "4." + base64.b64encode(public_key.encrypt(
        data, padding.OAEP(padding.MGF1(hashes.SHA1()), hashes.SHA1(), None))).decode()


class Server:
    """A Vaultwarden that knows one account, one organization and its two
    collections (one read-only)."""

    def __init__(self) -> None:
        self.stretched, self.hash = vault.master_keys(PASSWORD, EMAIL, ITERATIONS)
        self.user_key, self.org_key = os.urandom(64), os.urandom(64)
        private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.private_der = private.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
                                                 serialization.NoEncryption())
        self.public = private.public_key()
        self.ciphers: list[dict] = []
        self.calls: list[tuple[str, str, object]] = []
        self.unauthorized_once = False
        self.tokens = 0
        self.grants: list[str] = []
        self.revision = 0
        self.rounds = ITERATIONS
        self.always_unauthorized = False

    def item(self, name, username, password, *, org=False, collections=(), own_key=False, kind=1,
             notes=""):
        base = self.org_key if org else self.user_key
        key = base
        cipher: dict = {"id": f"i{len(self.ciphers) + 1}", "type": kind, "edit": True,
                        "organizationId": "org1" if org else None, "collectionIds": list(collections),
                        "revisionDate": "2026-12-01T00:00:00.000Z", "deletedDate": None}
        if own_key:
            key = os.urandom(64)
            cipher["key"] = encrypt(base, key)
        cipher["name"] = encrypt(key, name.encode())
        cipher["notes"] = encrypt(key, notes.encode()) if notes else None
        cipher["login"] = {"username": encrypt(key, username.encode()),
                           "password": encrypt(key, password.encode()),
                           "uris": [{"uri": encrypt(key, b"https://example.com"), "match": None}]}
        self.ciphers.append(cipher)
        return cipher

    def __call__(self, method, url, body, form, headers):
        path = url.removeprefix(CONF["url"])
        self.calls.append((method, path, body))
        auth = headers.get("Authorization", "")
        if path == "/identity/accounts/prelogin":
            return 200, {"kdf": 0, "kdfIterations": self.rounds}
        if path == "/identity/connect/token":
            self.grants.append(body["grant_type"])
            if body["grant_type"] == "password" and body["password"] != self.hash:
                return 400, {"error_description": "Username or password is incorrect"}
            self.tokens += 1
            return 200, {"access_token": f"t{self.tokens}", "refresh_token": "r", "expires_in": 3600,
                         "Key": encrypt(self.stretched, self.user_key),
                         "PrivateKey": encrypt(self.user_key, self.private_der)}
        if not auth.startswith("Bearer t") or self.always_unauthorized:
            return 401, None
        if self.unauthorized_once:
            self.unauthorized_once = False
            return 401, None
        if path.startswith("/api/sync"):
            return 200, {
                "profile": {"id": "user1", "organizations": [
                    {"id": "org1", "name": "Navi", "status": 2, "key": _sealed_for(self.public, self.org_key)}]},
                "collections": [
                    {"id": "c1", "organizationId": "org1", "name": encrypt(self.org_key, b"Shared"),
                     "readOnly": False},
                    {"id": "c2", "organizationId": "org1", "name": encrypt(self.org_key, b"Board"),
                     "readOnly": True}],
                "ciphers": self.ciphers,
            }
        self.revision += 1
        if method == "POST" and path in ("/api/ciphers", "/api/ciphers/create"):
            cipher = dict(body["cipher"] if path.endswith("/create") else body)
            cipher.update(id=f"n{self.revision}", edit=True, deletedDate=None,
                          collectionIds=body.get("collectionIds", []), revisionDate=f"r{self.revision}")
            self.ciphers.append(cipher)
            return 200, {"id": cipher["id"]}
        m = re.fullmatch(r"/api/ciphers/([^/]+)(/delete)?", path)
        if m:
            cipher = next(c for c in self.ciphers if c["id"] == m.group(1))
            if m.group(2):
                cipher["deletedDate"] = "2026-12-06T00:00:00.000Z"
                return 200, None
            cipher.update({k: v for k, v in body.items() if k != "lastKnownRevisionDate"})
            return 200, {"id": cipher["id"]}
        return 404, "not here"


@pytest.fixture(autouse=True)
def few_rounds(monkeypatch):
    """Real servers ask for 600,000 PBKDF2 rounds; the stand-in for a thousand."""
    monkeypatch.setattr(vault, "ITERATIONS", (1000, 2_000_000))


@pytest.fixture
def server():
    return Server()


def make(server, conf=CONF, password=PASSWORD):
    return vault.Vault(lambda: conf, read_secret=lambda item: password, fetch=server)


def test_a_tampered_item_is_refused_not_misread():
    key = os.urandom(64)
    sealed = encrypt(key, b"hunter2")
    assert decrypt(key, sealed) == b"hunter2"
    kind, rest = sealed.split(".", 1)
    iv, ct, mac = rest.split("|")
    flipped = base64.b64encode(bytes([base64.b64decode(ct)[0] ^ 1]) + base64.b64decode(ct)[1:]).decode()
    with pytest.raises(VaultError) as e:
        decrypt(key, f"{kind}.{iv}|{flipped}|{mac}")
    assert e.value.code == "vault_crypto"


def test_the_list_carries_no_password_and_names_the_collection(server):
    server.item("Mail", "me@x", "pw-own", notes="secret note")
    server.item("GitHub", "team", "pw-shared", org=True, collections=["c1"], own_key=True)
    server.item("Card", "x", "pw-card", kind=3)
    gone = server.item("Old", "x", "pw-old")
    gone["deletedDate"] = "2026-11-01T00:00:00.000Z"
    answer = asyncio.run(make(server).listing())
    assert [(i["name"], i["shared"], i["collections"]) for i in answer["items"]] == [
        ("GitHub", True, ["Shared"]), ("Mail", False, [])]
    assert answer["items"][0]["username"] == "team" and answer["items"][0]["uri"] == "https://example.com"
    assert [(c["name"], c["org"], c["read_only"]) for c in answer["collections"]] == [
        ("Board", "Navi", True), ("Shared", "Navi", False)]
    text = repr(answer)
    assert "pw-" not in text and "secret note" not in text


def test_reveal_opens_an_item_sealed_with_its_own_key(server):
    shared = server.item("GitHub", "team", "pw-shared", org=True, collections=["c1"], own_key=True,
                         notes="2fa codes in the safe")
    assert asyncio.run(make(server).reveal(shared["id"])) == {
        "password": "pw-shared", "notes": "2fa codes in the safe"}


def test_a_new_item_in_a_collection_is_sealed_with_the_organization_key(server):
    v = make(server)
    new = asyncio.run(v.save({"name": "VPN", "username": "ops", "password": "pw-vpn", "collection_id": "c1"}))
    method, path, body = [c for c in server.calls if c[1].startswith("/api/ciphers")][-1]
    assert (method, path, body["collectionIds"]) == ("POST", "/api/ciphers/create", ["c1"])
    assert body["cipher"]["organizationId"] == "org1" and body["cipher"]["encryptedFor"] == "user1"
    assert decrypt(server.org_key, body["cipher"]["login"]["password"]) == b"pw-vpn"
    assert asyncio.run(v.reveal(new["id"]))["password"] == "pw-vpn"


def test_a_new_item_without_a_collection_stays_the_accounts_own(server):
    asyncio.run(make(server).save({"name": "Bank", "password": "pw-bank"}))
    method, path, body = [c for c in server.calls if c[1].startswith("/api/ciphers")][-1]
    assert (method, path, body["organizationId"]) == ("POST", "/api/ciphers", None)
    assert decrypt(server.user_key, body["login"]["password"]) == b"pw-bank"


@pytest.mark.parametrize("data, code", [
    ({"name": "x", "collection_id": "c2"}, "vault_read_only"),
    ({"name": "x", "collection_id": "nope"}, "vault_invalid"),
    ({"name": "  "}, "vault_invalid"),
])
def test_a_new_item_is_refused_where_it_cannot_go(server, data, code):
    with pytest.raises(VaultError) as e:
        asyncio.run(make(server).save(data))
    assert e.value.code == code


def test_a_change_keeps_what_was_left_out_and_the_old_password(server):
    item = server.item("GitHub", "team", "pw-1", org=True, collections=["c1"], own_key=True)
    username, own_key = item["login"]["username"], item["key"]
    old_password = item["login"]["password"]
    v = make(server)
    asyncio.run(v.save({"id": item["id"], "password": "pw-2"}))
    method, path, body = [c for c in server.calls if c[1].startswith("/api/ciphers")][-1]
    assert (method, path) == ("PUT", f"/api/ciphers/{item['id']}")
    assert body["key"] == own_key and body["login"]["username"] == username
    assert body["lastKnownRevisionDate"] == "2026-12-01T00:00:00.000Z"
    assert body["passwordHistory"][0]["password"] == old_password
    assert asyncio.run(v.reveal(item["id"]))["password"] == "pw-2"


def test_the_same_password_again_is_no_new_history(server):
    item = server.item("Mail", "me", "pw-1")
    asyncio.run(make(server).save({"id": item["id"], "password": "pw-1", "username": "me2"}))
    body = [c for c in server.calls if c[1].startswith("/api/ciphers")][-1][2]
    assert body["passwordHistory"] is None and body["login"]["password"] == item["login"]["password"]


def test_a_read_only_item_is_not_changed_or_deleted(server):
    item = server.item("Board", "x", "pw", org=True, collections=["c2"])
    item["edit"] = False
    v = make(server)
    for call in (v.save({"id": item["id"], "password": "new"}), v.delete(item["id"])):
        with pytest.raises(VaultError) as e:
            asyncio.run(call)
        assert e.value.code == "vault_read_only"
    assert not [c for c in server.calls if c[1].startswith("/api/ciphers")]


def test_delete_moves_the_item_to_the_trash(server):
    item = server.item("Mail", "me", "pw")
    v = make(server)
    asyncio.run(v.delete(item["id"]))
    assert ("PUT", f"/api/ciphers/{item['id']}/delete", None) in server.calls
    assert asyncio.run(v.listing())["items"] == []


def test_a_refused_token_is_renewed_once(server):
    server.item("Mail", "me", "pw")
    v = make(server)
    asyncio.run(v.listing())
    server.unauthorized_once = True
    v._sync = None
    assert len(asyncio.run(v.listing())["items"]) == 1
    assert server.grants == ["password", "refresh_token"]


def test_a_second_refusal_is_a_sign_in_error_not_a_loop(server):
    v = make(server)
    server.always_unauthorized = True
    with pytest.raises(VaultError) as e:
        asyncio.run(v.listing())
    assert e.value.code == "vault_auth"
    assert len(server.grants) == 2


def test_a_refused_sign_in_is_not_tried_again_at_once(server):
    v = make(server, password="wrong password")
    for _ in range(3):
        with pytest.raises(VaultError) as e:
            asyncio.run(v.listing())
        assert e.value.code == "vault_auth"
    assert server.grants == ["password"]


def test_rounds_out_of_range_are_refused_before_the_password_is_read(server):
    read = []
    server.rounds = 10**9
    v = vault.Vault(lambda: CONF, read_secret=lambda item: read.append(item) or PASSWORD, fetch=server)
    with pytest.raises(VaultError) as e:
        asyncio.run(v.listing())
    assert e.value.code == "vault_kdf" and read == []


def test_an_older_server_with_capitalised_names_still_signs_in(server):
    plain = server.__call__

    def capitalised(method, url, body, form, headers):
        status, answer = plain(method, url, body, form, headers)
        if url.endswith("/prelogin"):
            answer = {"Kdf": 0, "KdfIterations": ITERATIONS}
        return status, answer

    server.item("Mail", "me", "pw")
    v = vault.Vault(lambda: CONF, read_secret=lambda item: PASSWORD, fetch=capitalised)
    assert len(asyncio.run(v.listing())["items"]) == 1


def test_a_hidden_password_stays_hidden(server):
    item = server.item("Board", "x", "pw-hidden", org=True, collections=["c1"])
    item["viewPassword"] = False
    v = make(server)
    assert asyncio.run(v.listing())["items"][0]["view_password"] is False
    with pytest.raises(VaultError) as e:
        asyncio.run(v.reveal(item["id"]))
    assert e.value.code == "vault_hidden"


def test_one_odd_item_does_not_break_the_list(server):
    server.item("Mail", "me", "pw")
    server.item("Bytes", "me", "pw")["name"] = encrypt(server.user_key, b"\xff\xfe")
    server.item("Torn", "me", "pw")["name"] = "2.not|an|encstring"
    server.item("Bare", "me", "pw")["login"] = "not a dict"
    answer = asyncio.run(make(server).listing())
    assert [i["name"] for i in answer["items"]] == ["Mail"] and answer["unreadable"] == 3


def _checksum_matches(key, uri_entry, uri):
    want = base64.b64encode(__import__("hashlib").sha256(uri.encode()).digest())
    return decrypt(key, uri_entry["uriChecksum"]) == want


def test_every_address_written_carries_its_checksum(server):
    v = make(server)
    asyncio.run(v.save({"name": "VPN", "uri": "https://vpn.example", "collection_id": "c1"}))
    body = [c for c in server.calls if c[1].startswith("/api/ciphers")][-1][2]
    assert _checksum_matches(server.org_key, body["cipher"]["login"]["uris"][0], "https://vpn.example")
    item = server.item("GitHub", "team", "pw", org=True, collections=["c1"], own_key=True)
    item["login"]["uris"].append({"uri": encrypt(server.org_key, b"https://second.example"), "match": 1})
    asyncio.run(v.save({"id": item["id"], "uri": "https://github.com"}))
    uris = [c for c in server.calls if c[1].startswith("/api/ciphers")][-1][2]["login"]["uris"]
    own = decrypt(server.org_key, item["key"])
    assert _checksum_matches(own, uris[0], "https://github.com") and len(uris) == 2
    assert uris[1]["match"] == 1


@pytest.mark.parametrize("data", [
    {"name": ["a"]}, {"name": "x", "password": 5}, {"name": "x", "notes": "n" * 7001},
    {"name": "x", "notes": "\u015f" * 3600}, {"id": 3, "name": "x"},
])
def test_a_save_takes_only_text_of_sane_length(server, data):
    with pytest.raises(VaultError) as e:
        asyncio.run(make(server).save(data))
    assert e.value.code == "vault_invalid"
    assert not [c for c in server.calls if c[1].startswith("/api/ciphers")]


def test_a_revealed_password_is_masked_from_then_on():
    from divan.server import UNSCRUBBED_TYPES, Server

    passwords = iter(["pw-revealed-123", "pw-changed-456"])

    class Stub:
        async def reveal(self, item_id):
            return {"password": next(passwords), "notes": "door code 4711"}

    srv = Server.__new__(Server)
    srv.vault, srv._vault_shown, srv.vault_lock = Stub(), {}, VaultLock(dict)
    try:
        answer = asyncio.run(srv.h_vault_reveal(SimpleNamespace(name="phone"), {"id": "i1"}))
        assert answer["password"] == "pw-revealed-123" and "vault.reveal" in UNSCRUBBED_TYPES
        asyncio.run(srv.h_vault_reveal(SimpleNamespace(name="phone"), {"id": "i1"}))
        printed = secret_values.scrub("pw-revealed-123 pw-changed-456 door code 4711")
        assert "pw-" not in printed and "door code 4711" in printed
    finally:
        secret_values.clear()


@pytest.mark.parametrize("conf, password, code", [
    ({}, PASSWORD, "vault_not_set_up"),
    ({"url": "http://vault.test", "email": EMAIL}, PASSWORD, "vault_not_set_up"),
    (CONF, None, "vault_no_password"),
    (CONF, "wrong password", "vault_auth"),
])
def test_without_a_usable_account_it_says_why(server, conf, password, code):
    with pytest.raises(VaultError) as e:
        asyncio.run(make(server, conf, password).listing())
    assert e.value.code == code
    assert PASSWORD not in str(e.value) and "wrong password" not in str(e.value)
