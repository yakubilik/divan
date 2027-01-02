"""A phone paired from the panel: `pair.phone`, the paired-phone flag, and
the chat a computer opens once to say how.

    python -m pytest -q tests/test_phone_pairing.py

No door is opened here: `Server.link_door` and `link_carrier` are what
`divan serve` hands over once it has opened them (`link_opened`), and the tests
set them to stand for that.
"""
from __future__ import annotations

import asyncio
import inspect
import time
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import pytest

import divan.__main__ as cli
from divan import config, link
from divan.config import Config, Device
from divan.errors import Err
from divan.server import PHONE_CHAT_KEY, Server


def device(did: str, **kw) -> Device:
    return Device(id=did, name=did, token_hash="0" * 64, created_at=time.time(), **kw)


def open_door(srv: Server, carrier: bool = True) -> None:
    srv.link_door = object()
    srv.link_carrier = object() if carrier else None


def chats(srv: Server) -> int:
    return srv.db._c.execute("SELECT COUNT(*) FROM chats").fetchone()[0]


@pytest.fixture
def srv(monkeypatch, tmp_path):
    home = tmp_path / "home"
    monkeypatch.setattr(config, "CONFIG_DIR", home)
    monkeypatch.setattr(config, "CONFIG_PATH", home / "config.toml")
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
    open_door(srv)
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
    open_door(srv)
    srv.cfg.link_tunnel = ""
    with pytest.raises(Err) as exc:
        asyncio.run(srv.h_pair_phone(device("web"), {}))
    assert exc.value.code == "link_unreachable"


def test_a_tunnel_whose_carrier_did_not_open_is_not_a_way(srv, monkeypatch):
    open_door(srv, carrier=False)
    with pytest.raises(Err) as exc:
        asyncio.run(srv.h_pair_phone(device("web"), {}))
    assert exc.value.code == "link_unreachable", "a dead tunnel is all there is"
    monkeypatch.setattr(config, "lan_ip", lambda: "192.168.1.5")
    q = parse_qs(urlsplit(asyncio.run(srv.h_pair_phone(device("web"), {}))["link"]).query)
    assert q["a"] == [f"192.168.1.5:{srv.cfg.resolve_link_port()}"] and "w" not in q


def test_codes_asked_for_again_and_again_do_not_pile_up(srv):
    open_door(srv)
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


def test_no_phone_chat_without_a_door_or_a_way_to_it(srv):
    before = chats(srv)
    assert asyncio.run(srv.offer_phone()) is None, "no door"
    open_door(srv, carrier=False)
    assert asyncio.run(srv.offer_phone()) is None, "a door, and no way to it"
    assert chats(srv) == before and not srv.db.meta_get(PHONE_CHAT_KEY)


def test_the_phone_chat_is_opened_once_and_never_again(srv):
    open_door(srv)
    cid = asyncio.run(srv.offer_phone())
    chat = srv.db.get_chat(cid)
    assert chat["title"] == "Connect your phone"
    said = [e for e in srv.db.events(cid) if e["event"] == "message.assistant"]
    assert len(said) == 1 and said[0]["data"]["origin"] == {"kind": "pair_phone"}
    assert "**Show QR code**" in said[0]["data"]["text"]
    assert "[Divan AI](https://apps.apple.com/app/id6815430115)" in said[0]["data"]["text"]
    assert not [e for e in srv.db.events(cid) if e["event"] == "turn.started"], "no turn ran"
    # Deleted, and the computer started again: it stays gone.
    srv.db.delete_chat(cid)
    assert asyncio.run(srv.offer_phone()) is None


def test_no_phone_chat_where_a_phone_is_paired(srv):
    open_door(srv)
    srv.cfg.devices["app"] = device("app", app=True)
    assert asyncio.run(srv.offer_phone()) is None



def test_a_chat_whose_message_was_not_written_goes_and_is_offered_again(srv):
    open_door(srv)
    before = chats(srv)
    srv.say_at_home = AsyncMock(side_effect=OSError("disk full"))
    assert asyncio.run(srv.offer_phone()) is None
    assert chats(srv) == before and not srv.db.meta_get(PHONE_CHAT_KEY)
    assert [m["event"] for m in srv.told] == ["chat.created", "chat.deleted"]
    del srv.say_at_home
    assert asyncio.run(srv.offer_phone()) and srv.db.meta_get(PHONE_CHAT_KEY)


def test_the_phone_chat_on_a_computer_that_is_not_a_demo(srv):
    srv.cfg.demo = False
    srv.catalog = lambda: {"claude": {"models": [{"id": "opus", "efforts": ["high"]}], "efforts": ["high"],
                                      "perm_modes": ["bypass"]}}
    srv._live_account = AsyncMock(return_value=None)
    open_door(srv)
    chat = srv.db.get_chat(asyncio.run(srv.offer_phone()))
    assert (chat["provider"], chat["model"], chat["title"]) == ("claude", "opus", "Connect your phone")


def test_serve_hands_its_doors_over_and_the_chat_is_offered(srv):
    # `divan serve` opens the door and the carrier, and only it can say so.
    assert "phone = srv.link_opened(door, carrier)" in inspect.getsource(cli.cmd_serve)

    async def go(door, carrier):
        task = srv.link_opened(door, carrier)
        return task and await task
    assert asyncio.run(go(None, None)) is None and srv.link_door is None
    door, carrier = object(), object()
    cid = asyncio.run(go(door, carrier))
    assert (srv.link_door, srv.link_carrier) == (door, carrier) and srv.db.get_chat(cid)


def test_the_cli_names_the_tunnel_only_while_its_carrier_answers(srv, monkeypatch, capsys):
    import socket
    monkeypatch.setattr(config, "lan_ip", lambda: "192.168.1.5")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        carrier = probe.getsockname()[1]
    srv.cfg.link_port = carrier - 1

    def printed() -> dict:
        cli._pair_link(srv.cfg, "iPhone")
        text = next(ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("divan://link?"))
        return parse_qs(urlsplit(text).query)
    assert "w" not in printed(), "nothing on the carrier's port: its port was taken, or no daemon runs"
    with socket.socket() as up:
        up.bind(("127.0.0.1", carrier))
        up.listen()
        assert printed()["w"] == ["phone.example.org"]


def test_revoking_a_device_drops_the_pairing_codes_it_minted(srv):
    open_door(srv)
    d1, _ = srv.cfg.add_device("Panel A")
    d2, _ = srv.cfg.add_device("Panel B")
    got1 = asyncio.run(srv.h_pair_phone(d1, {}))
    got2 = asyncio.run(srv.h_pair_phone(d2, {}))
    code1 = parse_qs(urlsplit(got1["link"]).query)["code"][0]
    code2 = parse_qs(urlsplit(got2["link"]).query)["code"][0]

    assert srv.cfg.revoke(d1.id) is True
    assert link.take_code(code1) is None
    raced = link.mint_code("iPhone", by=d1.id)
    assert link.take_code(raced, active_devices=srv.cfg.devices) is None
    assert link.take_code(code2, active_devices=srv.cfg.devices) == "iPhone"
