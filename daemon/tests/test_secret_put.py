"""`secret.put`: a secret from the masked composer box goes straight to the
keychain, returns only its placeholder, is registered in `secret_values` at
once, and is never logged."""
from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

import pytest

from divan import secret_values, secrets
from divan.errors import Err
from divan.server import Server


class FakeKeychain:
    def __init__(self, fail: bool = False):
        self.items: dict[str, str] = {}
        self.fail = fail

    def store(self, service: str, value: str) -> None:
        if self.fail:
            raise secrets.KeychainError("security exited 1")
        self.items[service] = value


def _srv(kc: FakeKeychain) -> Server:
    srv = Server.__new__(Server)
    srv.secret_keychain = kc
    return srv


def _dev() -> SimpleNamespace:
    return SimpleNamespace(id="dev1", name="Browser")


def test_secret_put_stores_and_scrubs(caplog):
    secret_values.clear()
    try:
        kc = FakeKeychain()
        srv = _srv(kc)
        raw = "my spaced.secret, with! punctuation."
        with caplog.at_level(logging.DEBUG, logger="rac"):
            out = asyncio.run(srv.h_secret_put(_dev(), {"value": raw}))
        service = out["service"]
        assert service == secrets.service_for("password", raw)
        assert kc.items[service] == raw
        assert out["placeholder"] == secrets.placeholder("password", service, True, raw)
        assert raw not in out["placeholder"]
        assert secret_values.scrub(f"leaked: {raw}!") == f"leaked: {secret_values.BLANK}!"
        assert not secrets.find(out["placeholder"])
        assert all(raw not in r.getMessage() for r in caplog.records)
    finally:
        secret_values.clear()


def test_secret_put_multiline_and_non_ascii_decode_hint():
    secret_values.clear()
    try:
        kc = FakeKeychain()
        srv = _srv(kc)
        raw = "line-one\nline-two-with-unicode-\u00e9"
        out = asyncio.run(srv.h_secret_put(_dev(), {"value": raw, "kind": "secret"}))
        assert out["service"].startswith("rac-secret-secret-")
        assert kc.items[out["service"]] == raw
        assert "| xxd -r -p" in out["placeholder"]
        assert secret_values.scrub(raw) == secret_values.BLANK
    finally:
        secret_values.clear()


def test_secret_put_rejects_empty_and_surfaces_keychain_error():
    secret_values.clear()
    try:
        srv = _srv(FakeKeychain())
        with pytest.raises(Err) as exc:
            asyncio.run(srv.h_secret_put(_dev(), {"value": ""}))
        assert exc.value.code == "empty_secret"

        refused = _srv(FakeKeychain(fail=True))
        with pytest.raises(Err) as exc2:
            asyncio.run(refused.h_secret_put(_dev(), {"value": "topsecret123"}))
        assert exc2.value.code == "keychain_refused"
    finally:
        secret_values.clear()
