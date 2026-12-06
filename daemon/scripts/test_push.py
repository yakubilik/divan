#!/usr/bin/env python3
"""A notification body is English unless the phone's language has a pack. No model turns, no network.

    python scripts/test_push.py

`PUSH_TEXT` (`server.py`) is keyed by the UI language a device reports at
`hello`. It used to carry a Turkish row next to the English one; the audit
removed it, which only holds if a device that asks for a language the table does
not have is *answered in English* rather than crashing or going silent. That is
the `PUSH_TEXT.get(d.lang, PUSH_TEXT["en"])` in `notify()`, and this is the
script that watches it happen for `lang="tr"`, for a language nobody has ever
sent, and for a device row old enough to carry no language at all.

The words of another language come from the computer's language pack
(`<lang>/daemon/server.json`, `push_text`, `link_push`, `captcha_push`,
`tunnel_push`), read when the push goes out (`push_words`). The last part
writes a made-up pack into a temporary folder and watches a Turkish phone get
its words, key by key, and an English phone beside it keep English; and
`device.prefs` changing a phone's language without a new `hello`.

Driven through the unbound `Server.notify`, like `test_pool.py` drives the pool:
constructing a real `Server` would open the daemon's own database. `send_push`
is replaced by a recorder, so nothing reaches Expo.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

# No pack at all, whatever this machine has installed: the English part below
# is about a computer without one.
_EMPTY = tempfile.mkdtemp(prefix="divan-push-lang-")
os.environ["DIVAN_LANG_DIR"] = _EMPTY

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import divan.server as server_mod                      # noqa: E402
from divan.config import Device                         # noqa: E402
from divan import lang as langmod                       # noqa: E402
from divan.server import (CAPTCHA_PUSH_TEXT, LINK_PUSH_TEXT, PUSH_TEXT,  # noqa: E402
                          TUNNEL_PUSH_TEXT, Server, push_words)

failures: list[str] = []


def check(ok: bool, label: str, detail: str = "") -> None:
    print(f"  {'ok  ' if ok else 'FAIL'}  {label}{'' if ok else f'  — {detail}'}")
    if not ok:
        failures.append(label)


def device(did: str, lang: str | None) -> Device:
    """A paired phone that can take a push. `lang=None` is a row from before the field."""
    kw = {} if lang is None else {"lang": lang}
    return Device(id=did, name=f"phone-{did}", token_hash="x", created_at=0.0,
                  push_token=f"ExponentPushToken[{did}]", **kw)


def stub_host(devices: list[Device]):
    """The half of the server `notify` touches: the device list and the host name."""
    class Host:
        pass

    host = Host()
    host.cfg = type("Cfg", (), {"devices": {d.id: d for d in devices},
                                "host_name": "this-computer"})()
    host.notify = Server.notify.__get__(host)
    host._phones = Server._phones.__get__(host)
    return host


async def bodies(devices: list[Device], kind: str) -> list[dict]:
    sent: list[dict] = []

    async def recorder(tokens, title, body, data=None):
        sent.append({"tokens": tokens, "title": title, "body": body, "data": data or {}})

    real, server_mod.send_push = server_mod.send_push, recorder
    try:
        await stub_host(devices).notify(kind, {"id": "c1", "title": "ledger · Fix it"})
    finally:
        server_mod.send_push = real
    return sent


async def main() -> None:
    print("the table is English and only English")
    check(list(PUSH_TEXT) == ["en"], "one row, 'en'", repr(list(PUSH_TEXT)))
    check(set(PUSH_TEXT["en"]) == {"approval", "done", "report"}, "and it answers every kind",
          repr(sorted(PUSH_TEXT["en"])))

    print("\na language the table does not carry is answered in English")
    english = PUSH_TEXT["en"]
    for lang, what in (("tr", "a language the table used to carry"),
                       ("de", "a language it never carried"),
                       ("en-GB", "a region tag"),
                       ("", "a phone that reported nothing"),
                       (None, "a device row from before the field existed")):
        for kind in ("approval", "done"):
            sent = await bodies([device("d1", lang)], kind)
            got = sent[0]["body"] if sent else None
            check(got == english[kind], f"lang={lang!r} · {kind} · {what}",
                  f"body={got!r} want={english[kind]!r}")

    print("\nand the rest of the notification is unchanged")
    sent = await bodies([device("d1", "tr")], "approval")
    check(len(sent) == 1, "one push", repr(sent))
    check(sent[0]["title"] == "Divan", "the title carries no conversation content",
          repr(sent[0]["title"]))
    check(sent[0]["tokens"] == ["ExponentPushToken[d1]"], "to that device's token",
          repr(sent[0]["tokens"]))
    check(sent[0]["data"] == {"chat_id": "c1", "kind": "approval",
                              "device_id": "d1", "host_name": "this-computer"},
          "carrying the chat, the kind and which computer it came from",
          repr(sent[0]["data"]))

    print("\nevery phone is told, whatever language each one asked for")
    sent = await bodies([device("d1", "tr"), device("d2", "en"), device("d3", "fr")], "done")
    check([s["body"] for s in sent] == [english["done"]] * 3,
          "three phones, three English bodies", repr([s["body"] for s in sent]))

    print("\nand the switches still decide who is told at all")
    off = device("d1", "tr")
    off.push_approval = False
    check(await bodies([off], "approval") == [], "approvals off means no push")
    off.push_done = False
    check(await bodies([off], "done") == [], "done off means no push")
    no_token = device("d2", "tr")
    no_token.push_token = None
    check(await bodies([no_token], "done") == [], "no push token means no push")

    print("\na phone paired twice is told once, through the pairing it used last")
    old, new = device("old", "en"), device("new", "en")
    old.push_token = new.push_token = "ExponentPushToken[same]"
    old.last_seen, new.last_seen = 1.0, 2.0
    sent = await bodies([old, new, device("d3", "en")], "done")
    check(sorted((s["tokens"][0], s["data"]["device_id"]) for s in sent)
          == [("ExponentPushToken[d3]", "d3"), ("ExponentPushToken[same]", "new")],
          "one banner per token", repr(sent))

    print("\na language with a pack: its words, key by key")
    packs = Path(tempfile.mkdtemp(prefix="divan-push-pack-"))
    (packs / "tr" / "daemon").mkdir(parents=True)
    # Made-up words: the repository holds English only, and these only have to differ.
    (packs / "tr" / "daemon" / "server.json").write_text(json.dumps({
        "push_text": {"approval": "APPROVAL-x", "done": "DONE-x", "report": ""},
        "link_push": "PAIRED-x {name}", "captcha_push": "CAPTCHA-x {where}",
        "tunnel_push": {"locked": "LOCKED-x {addr} {n}", "unknown": "ignored"},
    }))
    os.environ["DIVAN_LANG_DIR"] = str(packs)
    langmod.reset()
    try:
        sent = await bodies([device("d1", "tr"), device("d2", "en"), device("d3", None)], "approval")
        check([s["body"] for s in sent] == ["APPROVAL-x", english["approval"], english["approval"]],
              "a Turkish phone reads the pack; English and an old row stay English",
              repr([s["body"] for s in sent]))
        sent = await bodies([device("d1", "tr")], "report")
        check(sent[0]["body"] == english["report"], "a message the pack carries empty is English",
              repr(sent[0]["body"]))
        check(push_words(LINK_PUSH_TEXT, "link_push", "tr").format(name="ipad") == "PAIRED-x ipad",
              "a new pairing is told in the pack's words")
        check(push_words(CAPTCHA_PUSH_TEXT, "captcha_push", "tr") == "CAPTCHA-x {where}"
              and push_words(CAPTCHA_PUSH_TEXT, "captcha_push", "en") == CAPTCHA_PUSH_TEXT["en"],
              "so is a captcha, and English stays English")
        tunnel = push_words(TUNNEL_PUSH_TEXT, "tunnel_push", "tr")
        check(tunnel["locked"] == "LOCKED-x {addr} {n}"
              and tunnel["new_address"] == TUNNEL_PUSH_TEXT["en"]["new_address"]
              and "unknown" not in tunnel,
              "the tunnel's: the pack's where it has them, English for the rest", repr(tunnel))

        print("\nSettings in the app changes the language without a new hello")
        phone = device("d1", "en")

        class Host:
            pass
        host = Host()
        host.cfg = type("Cfg", (), {"save": lambda self: None})()
        got = await Server.h_device_prefs(host, phone, {"lang": "tr"})
        check(phone.lang == "tr" and "push_approval" in got, "device.prefs {lang: tr} is kept", repr(phone.lang))
        await Server.h_device_prefs(host, phone, {"lang": "../etc"})
        check(phone.lang == "tr", "a language it does not know is ignored", repr(phone.lang))
        sent = await bodies([phone], "done")
        check(sent[0]["body"] == "DONE-x", "and the next push is in it", repr(sent[0]["body"]))
    finally:
        os.environ["DIVAN_LANG_DIR"] = _EMPTY
        langmod.reset()
        shutil.rmtree(packs, ignore_errors=True)
    shutil.rmtree(_EMPTY, ignore_errors=True)

    print(f"\n{'all good' if not failures else str(len(failures)) + ' failed'}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    asyncio.run(main())
