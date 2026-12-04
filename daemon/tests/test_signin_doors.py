"""A sign-in leaves this computer only for a tailnet device.

    uv run python -m pytest -q tests/test_signin_doors.py

`account.export` hands over a Claude/Codex sign-in, a bearer credential, and
`account.import` writes one. Moving a sign-in is the phone's job, over the
tailnet (app/app/move-signin.tsx); the panel never asks. So a browser behind
the Cloudflare tunnel is answered `forbidden` for both, and the fleet gateway
answers `forbidden` itself rather than relay either to a peer. A tailnet
device is answered as before. The CLI is never run: the account helpers the
handlers call are replaced for the test.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import tomllib
from pathlib import Path

HOME = tempfile.mkdtemp(prefix="divan-signin-")
os.environ["DIVAN_HOME"] = HOME
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402
import tomli_w  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from divan import accounts as acct, config, fleet  # noqa: E402
from divan import server as servermod  # noqa: E402
from divan.config import Config  # noqa: E402
from divan.server import Server  # noqa: E402

TUNNEL_IP = "203.0.113.4"
BLOB = {"claudeAiOauth": {"accessToken": "sk-test-not-a-real-token"}}
RENEWED_BLOB = {"claudeAiOauth": {"accessToken": "dummy-renewed-token"}}


def ws_call(client: TestClient, token: str, typ: str, data: dict, headers: dict | None = None) -> dict:
    with client.websocket_connect(f"/ws?token={token}", headers=headers or {}) as ws:
        ws.send_text(json.dumps({"id": 7, "type": typ, "data": data}))
        while True:
            msg = json.loads(ws.receive_text())
            if msg.get("id") == 7:
                return msg


@pytest.fixture()
def setup(monkeypatch):
    monkeypatch.setattr(acct, "_keychain_read", lambda *args: None)
    monkeypatch.setattr(acct, "_keychain_exists", lambda *args: False)
    monkeypatch.setattr(acct, "_keychain_delete", lambda *args: None)
    monkeypatch.setattr(acct, "_transfer_snapshot", lambda a: {"file": acct._cred_path(a).read_text()})
    monkeypatch.setattr(servermod.tools, "version", lambda _: "dummy")
    # conftest may have pointed config at its own home before this module ran.
    monkeypatch.setattr(config, "CONFIG_DIR", Path(HOME))
    monkeypatch.setattr(config, "CONFIG_PATH", Path(HOME) / "config.toml")
    monkeypatch.setattr(config, "LOG_DIR", Path(HOME) / "logs")
    cfg = Config.load()
    _, phone_tok = cfg.add_device("phone")
    _, browser_tok = cfg.add_device("tunnel browser", tunnel=True)
    raw = tomllib.loads(config.CONFIG_PATH.read_text())
    config.CONFIG_PATH.write_text(tomli_w.dumps({**raw, "tunnel_allow_ips": [TUNNEL_IP]}))
    srv = Server(Config.load())
    account = acct.Account(id="acc1", provider="claude", label="work", home=str(Path(HOME) / "acc1"))
    srv.accounts[account.id] = account
    acct._write_credentials(account, BLOB)
    calls: list[tuple[str, str]] = []
    original_export, original_import = acct.export_credentials, acct.import_credentials
    original_write = acct._write_credentials

    def refresh(a):
        a.logged_in = True
        return a

    def export(a):
        calls.append(("export", a.home))
        return original_export(a)

    def import_(a, blob):
        calls.append(("import", a.home))
        return original_import(a, blob)

    def write(a, blob):
        calls.append(("write", a.home))
        return original_write(a, blob)

    def verify(a):
        calls.append(("verify", a.home))
        assert a is not account and a.home != account.home
        assert ("write", account.home) not in calls
        assert original_export(account) == BLOB
        assert original_export(a) == BLOB
        acct._write_credentials(a, RENEWED_BLOB)
        calls.append(("verified", a.home))
        return True, ""

    monkeypatch.setattr(servermod.acct, "refresh", refresh)
    monkeypatch.setattr(servermod.acct, "export_credentials", export)
    monkeypatch.setattr(servermod.acct, "import_credentials", import_)
    monkeypatch.setattr(servermod.acct, "verify_signed_in", verify)
    monkeypatch.setattr(servermod.acct, "_write_credentials", write)
    monkeypatch.setattr(srv, "_save_accounts", lambda: None)
    # The tunnel's header is believed only from this machine (cloudflared runs
    # here), so the test client speaks from loopback.
    with TestClient(srv.app, client=("127.0.0.1", 50000)) as client:
        yield client, phone_tok, browser_tok, calls
    shutil.rmtree(HOME, ignore_errors=True)


def test_tunnel_device_cannot_move_a_signin(setup):
    client, _, browser_tok, calls = setup
    via = {"CF-Connecting-IP": TUNNEL_IP}
    out = ws_call(client, browser_tok, "account.export", {"account_id": "acc1"}, via)
    assert out["type"] == "error" and out["data"]["code"] == "forbidden", out
    assert "credentials" not in json.dumps(out["data"]) and BLOB["claudeAiOauth"]["accessToken"] not in json.dumps(out)
    out = ws_call(client, browser_tok, "account.import", {"account_id": "acc1", "credentials": BLOB}, via)
    assert out["type"] == "error" and out["data"]["code"] == "forbidden", out
    assert calls == []
    # The same browser is otherwise served: it is the door, not the socket.
    assert ws_call(client, browser_tok, "ping", {}, via)["type"] == "ok"


def test_tailnet_device_moves_a_signin_as_before(setup):
    client, phone_tok, _, calls = setup
    out = ws_call(client, phone_tok, "account.export", {"account_id": "acc1", "cleanup_protocol": 1})
    assert out["type"] == "ok", out
    assert out["data"]["credentials"] == BLOB and out["data"]["provider"] == "claude"
    out = ws_call(client, phone_tok, "account.import", {"account_id": "acc1", "credentials": BLOB})
    assert out["type"] == "ok" and out["data"]["verified"] is True, out
    active_home = str(Path(HOME) / "acc1")
    writes = [(index, home) for index, (kind, home) in enumerate(calls) if kind == "write"]
    first_write, staged_home = writes[0]
    assert staged_home != active_home
    # Export and the destination fingerprint can both read the active home.
    # The first mutation must still be staged, and validation must finish
    # before the destination's original credentials are replaced.
    assert all(home == active_home for kind, home in calls[:first_write] if kind == "export")
    assert ("import", staged_home) in calls[:first_write]
    verified = calls.index(("verified", staged_home))
    active_writes = [index for index, home in writes if home == active_home]
    assert len(active_writes) == 1 and active_writes[0] > verified
    assert ("export", staged_home) in calls[verified:active_writes[0]]
    assert not Path(staged_home).exists()
    assert json.loads((Path(active_home) / ".credentials.json").read_text()) == RENEWED_BLOB


@pytest.mark.parametrize("typ", ["account.export", "account.import", "account.transfer_cleanup"])
def test_gateway_answers_forbidden_and_relays_nothing(typ):
    raw = json.dumps({"id": 3, "type": typ, "data": {"account_id": "acc1", "credentials": BLOB}})
    fwd, answer = fleet.filter_request(raw)
    assert fwd is None
    assert answer == {"id": 3, "type": "error", "data": {"code": "forbidden", "message": fleet.BLOCKED[typ]}}


@pytest.mark.parametrize("typ", ["account_export", "account_import", "account_transfer_cleanup", "device_revoke_self"])
def test_gateway_blocks_the_spellings_the_peer_also_dispatches(typ):
    # The peer looks a handler up as "h_" + type with "." made "_".
    raw = json.dumps({"id": 4, "type": typ, "data": {"account_id": "acc1"}})
    fwd, answer = fleet.filter_request(raw)
    assert fwd is None and answer["data"]["code"] == "forbidden"
