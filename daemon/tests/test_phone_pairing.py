"""A phone paired from the panel: `pair.phone`, the paired-phone flag, and
the chat a computer opens once to say how.

    python -m pytest -q tests/test_phone_pairing.py

No door is opened here: `Server.link_door` is what `divan serve` sets once it
has opened one, and the tests set it to stand for that.
"""
from __future__ import annotations

import asyncio
import time
from urllib.parse import parse_qs, urlsplit

import pytest

from divan import config, link
from divan.config import Config, Device
from divan.errors import Err
from divan.server import PHONE_CHAT_KEY, Server


def device(did: str, **kw) -> Device:
    return Device(id=did, name=did, token_hash="0" * 64, created_at=time.time(), **kw)


@pytest.fixture
def srv(monkeypatch, tmp_path):
    # No network is needed for a route: the tunnel is one, the addresses none.
    monkeypatch.setattr(config, "lan_ip", lambda: None)
    monkeypatch.setattr(config, "tailscale_ip", lambda: None)
    cfg = Config.load()
    cfg.demo = True
    # A folder of its own for the chat, whatever earlier tests left in the file.
    cfg.allowed_roots, cfg.default_cwd = [str(tmp_path)], ""
    cfg.link, cfg.link_tunnel = True, "phone.example.org"
    cfg.devices.clear()
    s = Server(cfg)
    s.db.meta_set(PHONE_CHAT_KEY, None)
    told: list[dict] = []

    async def hear(msg):
        told.append(msg)
    s.broadcast = hear
    s.told = told
    return s


def test_no_door_no_code(srv):
    with pytest.raises(Err) as exc:
        asyncio.run(srv.h_pair_phone(device("web"), {}))
    assert exc.value.code == "link_off"


def test_a_code_with_its_qr_and_the_way_to_the_door(srv):
    srv.link_door = object()
    got = asyncio.run(srv.h_pair_phone(device("web"), {}))
    q = parse_qs(urlsplit(got["link"]).query)
    assert got["link"].startswith("divan://link?") and q["w"] == ["phone.example.org"]
    assert link.CODE_SHAPE.fullmatch(q["code"][0]) and len(q["fp"][0]) == 64
    assert got["svg"].startswith("<svg") and "<path" in got["svg"]
    assert got["expires_in"] == link.PAIR_TTL_S and abs(got["expires_at"] - time.time() - link.PAIR_TTL_S) < 5
    assert got["phone_paired"] is False
    # The code is one a phone can spend, once.
    assert link.take_code(q["code"][0]) == "iPhone" and link.take_code(q["code"][0]) is None


def test_no_way_to_the_door_is_said_so(srv):
    srv.link_door = object()
    srv.cfg.link_tunnel = ""
    with pytest.raises(Err) as exc:
        asyncio.run(srv.h_pair_phone(device("web"), {}))
    assert exc.value.code == "link_unreachable"


def test_codes_asked_for_again_and_again_do_not_pile_up(srv):
    srv.link_door = object()
    for _ in range(3):
        asyncio.run(srv.h_pair_phone(device("web"), {}))
    pending = link.link_dir() / "pending"
    for f in pending.glob("*.json"):
        f.write_text('{"name": "iPhone", "exp": 1}')
    asyncio.run(srv.h_pair_phone(device("web"), {}))
    assert len(list(pending.glob("*.json"))) == 1


def test_a_phone_is_a_device_the_app_spoke_from_or_one_with_a_push_token():
    cfg = Config()
    cfg.devices = {"web": device("web"), "cli": device("cli", tunnel=True)}
    assert not cfg.has_phone()
    cfg.devices["new"] = device("new", link_fp="ab" * 32)
    assert not cfg.has_phone(), "a link pairing whose phone never said hello"
    cfg.devices["push"] = device("push", push_token="ExponentPushToken[x]")
    assert cfg.has_phone()
    cfg.devices = {"app": device("app", app=True)}
    assert cfg.has_phone()


def test_a_pairing_is_told_to_every_screen(srv):
    async def go():
        srv.link_paired(device("iphone"))
        await asyncio.sleep(0.05)
    asyncio.run(go())
    paired = [m for m in srv.told if m["event"] == "phone.paired"]
    assert paired and paired[0]["data"] == {"device_id": "iphone", "name": "iphone"}


def test_the_phone_chat_is_opened_once_and_never_again(srv):
    assert asyncio.run(srv.offer_phone()) is None, "no door, no chat"
    srv.link_door = object()
    cid = asyncio.run(srv.offer_phone())
    chat = srv.db.get_chat(cid)
    assert chat["title"] == "Connect your phone"
    said = [e for e in srv.db.events(cid) if e["event"] == "message.assistant"]
    assert len(said) == 1 and said[0]["data"]["origin"] == {"kind": "pair_phone"}
    assert "**Show QR code**" in said[0]["data"]["text"] and "apps.apple.com/app/id6815430115" in said[0]["data"]["text"]
    assert not [e for e in srv.db.events(cid) if e["event"] == "turn.started"], "no turn ran"
    # Deleted, and the computer started again: it stays gone.
    srv.db.delete_chat(cid)
    assert asyncio.run(srv.offer_phone()) is None


def test_no_phone_chat_where_a_phone_is_paired(srv):
    srv.link_door = object()
    srv.cfg.devices["app"] = device("app", app=True)
    assert asyncio.run(srv.offer_phone()) is None

