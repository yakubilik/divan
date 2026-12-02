"""CF-Connecting-IP is cloudflared's, and cloudflared is on this machine: the
header is believed from loopback and refused from anywhere else."""
import pytest
from fastapi import HTTPException

from divan.security import SOCKET_PEER, ForgedTunnel, forged_peer, is_loopback, tunnel_via


@pytest.mark.parametrize("host", ["127.0.0.1", "127.8.9.10", "::1", "::ffff:127.0.0.1"])
def test_loopback(host):
    assert is_loopback(host)


@pytest.mark.parametrize("host", ["100.101.102.103", "192.168.178.20", "::ffff:192.168.1.2",
                                  "fd7a:115c:a1e0::1", "testclient", "", None, "0.0.0.0"])
def test_not_loopback(host):
    assert not is_loopback(host)


def test_the_header_is_read_only_from_loopback():
    assert tunnel_via(None, "100.101.102.103") is None
    assert tunnel_via(None, None) is None
    assert tunnel_via("203.0.113.4, 10.0.0.1", "127.0.0.1") == "203.0.113.4"
    assert tunnel_via("203.0.113.4", "::1") == "203.0.113.4"
    for peer in ("100.101.102.103", "192.168.178.20", None, "testclient"):
        with pytest.raises(ForgedTunnel):
            tunnel_via("203.0.113.4", peer)


def test_forged_peer_reads_the_scope():
    h = [(b"cf-connecting-ip", b"203.0.113.4")]
    assert forged_peer({"headers": h, "client": ("127.0.0.1", 1)}) is None
    assert forged_peer({"headers": h, "client": ("100.1.2.3", 1)}) == "100.1.2.3"
    assert forged_peer({"headers": h, "client": None}) == "?"
    assert forged_peer({"headers": [], "client": ("100.1.2.3", 1)}) is None


def test_a_route_refuses_the_header_without_the_gate_in_front(tmp_path, monkeypatch):
    """`Server._device` checks the socket itself, so a route reached without
    TunnelGate around it (no peer known) still does not take the header."""
    from divan.server import Server

    class Bare:
        def _admit(self, token, via, peer=None):
            raise AssertionError("the token must not be looked at")

    with pytest.raises(HTTPException) as exc:
        Server._device(Bare(), "Bearer t", "203.0.113.4")
    assert exc.value.status_code == 403
    seen = []

    class Counting:
        def _admit(self, token, via, peer=None):
            seen.append(via)
            return object(), ""

    tok = SOCKET_PEER.set("127.0.0.1")
    try:
        Server._device(Counting(), "Bearer t", "203.0.113.4")
    finally:
        SOCKET_PEER.reset(tok)
    Server._device(Counting(), "Bearer t", None)
    assert seen == ["203.0.113.4", None]


def _tunnel_door(alerts):
    """A Server stand-in holding one tunnel device that has never used this address."""
    from types import SimpleNamespace
    from divan.config import Config
    dev = SimpleNamespace(id="d1", name="Laptop", tunnel=True, seen_addrs=[], last_addr=None)
    cfg = SimpleNamespace(find_device_by_token=lambda t: dev, tunnel_key=Config.tunnel_key,
                          record=lambda: None)
    return SimpleNamespace(cfg=cfg, tunnel_lock=SimpleNamespace(locked_until=lambda k: None),
                           _alert=lambda kind, **w: alerts.append(kind))


@pytest.mark.parametrize("email,pushed", [("owner@example.com", []), (None, ["new_address"])])
def test_a_new_address_is_pushed_only_when_access_did_not_name_who(email, pushed):
    """Access lets in only the listed mails, so a sign-in it names is the owner's own."""
    from divan.security import ACCESS_EMAIL
    from divan.server import Server
    alerts = []
    tok = ACCESS_EMAIL.set(email)
    try:
        dev, why = Server._admit(_tunnel_door(alerts), "t", "203.0.113.9")
    finally:
        ACCESS_EMAIL.reset(tok)
    assert why == "" and dev.seen_addrs
    assert alerts == pushed
