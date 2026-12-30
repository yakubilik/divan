"""The mailed code in front of the passwords (vault_lock.py): who is asked for
it, what it opens and for how long, and what a guesser gets."""
import asyncio
import re
from email import message_from_bytes, policy
from types import SimpleNamespace

import pytest

from divan import vault_lock
from divan.config import Config, Device
from divan.vault import VaultError
from divan.vault_lock import VaultLock, masked

CONF = {"code_to": "ada@example.com", "code_from": "Divan <divan@example.com>", "code_mail": ["mailer", "-t"]}


class Mailer:
    """`subprocess.run`, keeping what it was given."""

    def __init__(self):
        self.sent, self.fails = [], False

    def __call__(self, command, input, **kw):
        self.sent.append((command, message_from_bytes(input, policy=policy.default)))
        code = self.code()
        return SimpleNamespace(returncode=1 if self.fails else 0, stderr=f"refused {code}".encode())

    def code(self):
        return re.search(r"\d{6}", self.sent[-1][1]["Subject"])[0]


class Clock:
    now = 1_000_000.0

    def __call__(self):
        return self.now


def make(conf=CONF):
    mailer, clock = Mailer(), Clock()
    return VaultLock(lambda: conf, run=mailer, clock=clock), mailer, clock


def device(**kw):
    return Device(id="d", name=kw.pop("name", "panel"), token_hash="", created_at=0, **kw)


def refused(call, *args):
    with pytest.raises(VaultError) as e:
        got = call(*args)
        if asyncio.iscoroutine(got):
            asyncio.run(got)
    return e.value.code


def test_a_browser_is_asked_and_a_phone_and_the_command_line_are_not():
    lock, _, _ = make()
    for dev in (device(), device(name="cli"), device(tunnel=True), device(tunnel=True, app=True)):
        assert refused(lock.check, dev, None) == "vault_locked", dev
    lock.check(device(app=True), None)
    lock.check(device(cli=True), None)
    # Nobody wrote an address: nothing is asked, as before there was a lock.
    make({})[0].check(device(), None)


def test_the_mailed_code_opens_it_once_for_ten_minutes():
    lock, mailer, clock = make()
    answer = asyncio.run(lock.send())
    assert answer == {"to": "a•••a@example.com", "resend_in": 60}
    command, mail = mailer.sent[0]
    code = mailer.code()
    assert command == ["mailer", "-t"] and mail["To"] == "ada@example.com" and mail["From"] == CONF["code_from"]
    assert code in mail.get_content() and code not in str(answer)
    got = lock.unlock(f" {code[:3]} {code[3:]} ")
    assert got["seconds"] == 600
    lock.check(device(), got["unlock"])
    assert refused(lock.check, device(), "something else") == "vault_locked"
    assert refused(lock.unlock, code) == "vault_code_expired"
    clock.now += 599
    lock.check(device(), got["unlock"])
    clock.now += 1
    assert refused(lock.check, device(), got["unlock"]) == "vault_locked"


def test_a_code_dies_after_ten_minutes_and_after_five_wrong_ones():
    lock, mailer, clock = make()
    assert refused(lock.unlock, "123456") == "vault_code_expired"
    asyncio.run(lock.send())
    clock.now += 600
    assert refused(lock.unlock, mailer.code()) == "vault_code_expired"
    asyncio.run(lock.send())
    wrong = "000000" if mailer.code() != "000000" else "111111"
    assert [refused(lock.unlock, w) for w in (wrong, "", None, "é" * 6)] == ["vault_code_wrong"] * 4
    assert refused(lock.unlock, wrong) == "vault_code_expired"
    assert refused(lock.unlock, mailer.code()) == "vault_code_expired"


def test_codes_are_not_mailed_without_end():
    lock, mailer, clock = make()

    async def together():
        return await asyncio.gather(lock.send(), lock.send())

    asyncio.run(together())
    clock.now += 20
    assert asyncio.run(lock.send())["resend_in"] == 40 and len(mailer.sent) == 1
    for _ in range(9):
        clock.now += 60
        asyncio.run(lock.send())
    clock.now += 60
    assert refused(lock.send) == "vault_code_wait" and len(mailer.sent) == 10
    clock.now += 3600
    asyncio.run(lock.send())


def test_a_mail_that_did_not_go_says_so_and_leaves_no_code(caplog):
    lock, mailer, _ = make()
    mailer.fails = True
    assert refused(lock.send) == "vault_code_mail"
    assert "exit 1" in caplog.text and mailer.code() not in caplog.text
    assert refused(lock.unlock, mailer.code()) == "vault_code_expired"
    mailer.fails = False
    asyncio.run(lock.send())
    lock.unlock(mailer.code())
    # An address and nothing to mail with: locked, and it says what is missing.
    lock, _, _ = make({"code_to": "ada@example.com"})
    assert refused(lock.check, device(), None) == "vault_locked"
    assert refused(lock.send) == "vault_code_mail"


def test_every_request_for_the_vault_goes_through_it():
    from divan.server import Server

    class Vault:
        async def listing(self): return {"items": []}
        async def reveal(self, item_id): return {"password": "", "notes": ""}
        async def save(self, d): return {"id": "i1"}
        async def delete(self, item_id): return None

    srv = Server.__new__(Server)
    lock, mailer, _ = make()
    srv.vault, srv._vault_shown, srv.vault_lock = Vault(), {}, lock
    handlers = [srv.h_vault_list, srv.h_vault_reveal, srv.h_vault_save, srv.h_vault_delete]
    assert [refused(h, device(), {"id": "i1"}) for h in handlers] == ["vault_locked"] * 4
    asyncio.run(srv.h_vault_code(device(), {"lang": "en"}))
    assert mailer.sent[-1][1]["Subject"] == f"{mailer.code()} is your Divan password code"
    key = asyncio.run(srv.h_vault_unlock(device(), {"code": mailer.code()}))["unlock"]
    for h in handlers:
        asyncio.run(h(device(), {"id": "i1", "unlock": key}))


def test_the_command_line_mark_is_on_disk_and_only_where_it_was_made(tmp_path, monkeypatch):
    from divan import config
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.toml")
    monkeypatch.setattr(config, "LOG_DIR", tmp_path / "logs")
    cfg = Config()
    made, _ = cfg.add_device("cli", cli=True)
    other, _ = cfg.add_device("cli")
    again = Config.load().devices
    assert again[made.id].cli is True and again[other.id].cli is False


def test_an_address_on_the_screen_is_not_the_whole_address():
    assert masked("ada.lovelace@example.com") == "a•••e@example.com"
    assert masked("ab@example.com") == "a•••@example.com"
    assert vault_lock.OPEN_S == vault_lock.CODE_S == 600
