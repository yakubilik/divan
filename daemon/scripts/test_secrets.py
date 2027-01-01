#!/usr/bin/env python3
"""A key pasted into a chat ends up in the keychain, not in the history. No network.

    python scripts/test_secrets.py

Every key here is fake, built from pieces so no real-looking one sits in the
source, and no check ever prints a value — only kinds and counts.
"""
from __future__ import annotations

import asyncio
import subprocess
import base64
import json
import logging
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from divan import lang                                 # noqa: E402
from divan import secrets                              # noqa: E402
from divan.config import Config                       # noqa: E402
from divan.db import DB                               # noqa: E402
from divan.providers.base import TurnResult           # noqa: E402
from divan.server import Server                        # noqa: E402
from divan.session import ChatSession                  # noqa: E402

failures: list[str] = []


def check(ok: bool, label: str, detail: str = "") -> None:
    print(f"  {'ok  ' if ok else 'FAIL'}  {label}{'' if ok else f'  — {detail}'}")
    if not ok:
        failures.append(label)


A = "FAKEfake0123456789abcdefghijKLMNOPqrstuvwxyz"   # filler, letters and digits

OPENAI = "sk-proj-" + A[:32]
KEYS = {
    "anthropic": "sk-ant-api03-" + A[:30],
    "openai": OPENAI,
    "openai (classic)": "sk-" + A[:24],
    "aws": "AKIA" + "FAKE0123456789AB",
    "github (ghp_)": "ghp_" + A[:36],
    "github (github_pat_)": "github_pat_" + "11FAKE0123_" + A[:30],
    "google": "AIza" + A[:35],
    "resend": "re_" + "Fake1234_" + A[:24],
    "posthog (phc_)": "phc_" + A[:43],
    "posthog (phx_)": "phx_" + A[:40],
    "sentry (sntrys_)": "sntrys_" + "eyJpYXQiOjE3MDB9_" + A[:30],
    "sentry (sntryu_)": "sntryu_" + "0123456789abcdef" * 4,
    "slack": "xoxb-" + "123456789012-" + A[:24],
    "telegram": "123456789:" + "AA" + A[:33],
    "stripe (sk_live_)": "sk_" + "live_" + A[:24],
    "stripe (rk_live_)": "rk_" + "live_" + A[:24],
    "jwt": "eyJhbGciOiJIUzI1NiJ9." + "eyJzdWIiOiJmYWtlIn0." + A[:20],
    "pem": "-----BEGIN RSA " + "PRIVATE KEY-----\nMIIEfake" + A + "\n" + A + "\n-----END RSA PRIVATE KEY-----",
}
# key=value: the name stays, only the value goes; a name with a password in it
# makes the value a password.
ASSIGNMENTS = {
    "env assignment": ("DB_PASSWORD=", "hunter2" + A[:12], "password"),
    "json field": ('"client_secret": "', A[4:24], "secret"),
    "yaml api key": ("api_key: ", A[:20], "secret"),
}

# A password said in a sentence, and an app password near the words that name it.
SAID = {
    "english password": ("the password is ", "Hunter22!", "password"),
    "app password": ("gmail app password: ", "abcd efgh ijkl mnop", "apppassword"),
    "short env password": ("E2E_PASSWORD=", "Hunter22!", "password"),
    "shell pass=": ("pass=", "Hidden-2026x", "password"),
}

DATA_URL = "data:image/png;base64," + base64.b64encode(bytes(range(256)) * 8).decode() \
    + "/AKIA" + "FAKE0123456789AB" + "=="
ORDINARY = {
    "git sha": "Merged 46f60d3a9b8c7d6e5f4a3b2c1d0e9f8a7b6c5d4e into main",
    "uuid": "chat 3f2a8c1e-9b7d-4e6f-a1b2-c3d4e5f60789 is done",
    "image data url": f"![shot]({DATA_URL})",
    "identifier": "use re_compile_everything_here and sk-learn-style naming",
    "env reference": "password: process.env.DB_PASSWORD",
    "key path": "EXPO_ASC_API_KEY_PATH=/Users/me/keys/AuthKey_" + "AB12CD34EF.p8",
    "talk about a password": "reset your password, hide the password field, that will pass the tests",
    "four short words": "what does this mean when then",
    # 5 Nov 2026: each of these had been turned into a placeholder by the history scrub.
    "branch slug": "cd /Users/me/.ustabasi/wt/633-isghocam-password-change-keeps-the-current-sess",
    "slug with pass": "cd wt/reset-pass-flow-v2 && ls",
    "file name with pw": "edit src/pw-reset-2fa.ts now",
    "keychain command": "security find-generic-password -s rac-secret-x -w",
    "product name": "1Password CLI integration, see one-password: 1Password vaults",
    "password then words": "after a password reset-link-v2 is sent",
    "pwd in an env dump": "'PWD=/Users/me/projects/app' 'HOME=/Users/me'",
    "shell expansion": "pass=$(security find-generic-password -s x -w)",
    "type annotation": "function login(email: string, password: string, code2: number)",
    "a name with an apostrophe after the word": "the password is John's birthday",
    "a word with an apostrophe as the value": "password: John's",
}


class FakeKeychain:
    """Service → value, the way the keychain keeps a generic password."""

    def __init__(self):
        self.items: dict[str, str] = {}
        self.writes = 0

    def store(self, service, value):
        self.writes += 1
        self.items[service] = value


class RefusingKeychain:
    def store(self, service, value):
        raise secrets.KeychainError("security exited 45")


def detection():
    print("\nevery family is found and replaced")
    for name, key in KEYS.items():
        kind = name.split(" ")[0]
        text = f"here is a key {key} use it"
        hits = secrets.find(text)
        masked = secrets.mask(text)
        check([h.kind for h in hits] == [kind] and key not in masked
              and secrets.service_for(kind, key) in masked
              and masked.startswith("here is a key [secret ") and masked.endswith("] use it"),
              f"{name} is detected and masked", f"kinds={[h.kind for h in hits]}")
    for name, (prefix, value, kind) in ASSIGNMENTS.items():
        text = f"set {prefix}{value} please"
        masked = secrets.mask(text)
        check(value not in masked and prefix in masked and f"[secret {kind} rac-secret-{kind}-" in masked,
              f"{name}: the value is masked, the name stays")
    named = "OPENAI_API_KEY=" + OPENAI
    check([h.kind for h in secrets.find(named)] == ["openai"],
          "a named key in an assignment is filed under its own family")

    # The Turkish sentences come from the language pack, and are only looked
    # for when the module has the pack's words too.
    tr = lang.load("tr", "tests/daemon/test_secrets") if secrets._TR else {}
    if not tr:
        print("skip: no language pack (the Turkish sentences)")
    said = [(name, lead, value, kind, " use it") for name, (lead, value, kind) in SAID.items()]
    said += [(name, lead, value, kind, tr.get("said_tail", " use it"))
             for name, (lead, value, kind) in (tr.get("said") or {}).items()]
    for name, lead, value, kind, tail in said:
        masked = secrets.mask(f"{lead}{value}{tail}")
        check(value not in masked and masked.startswith(lead) and f"[secret {kind} " in masked,
              f"{name} is masked", masked)

    print("\nordinary text is left alone")
    for name, text in {**ORDINARY, **(tr.get("ordinary") or {})}.items():
        check(secrets.mask(text) == text, f"{name} is unchanged",
              f"kinds={[h.kind for h in secrets.find(text)]}")

    once = secrets.mask(f"a {OPENAI} b")
    check(secrets.mask(once) == once, "a placeholder is not masked a second time")


def keychain_wrapper():
    print("\nthe real keychain wrapper")
    calls = []

    class R:
        returncode = 0

    real_run = secrets.subprocess.run
    secrets.subprocess.run = lambda args, **kw: (calls.append((args, kw.get("input", ""))), R())[1]
    try:
        kc = secrets.Keychain()
        kc.store("rac-secret-openai-00000000", OPENAI)
        kc.store("rac-secret-openai-00000000", OPENAI)
    finally:
        secrets.subprocess.run = real_run
    args, stdin = calls[0]
    check(len(calls) == 1, "the same service is written once per process", f"{len(calls)} writes")
    check(OPENAI not in " ".join(args) and OPENAI not in stdin and OPENAI.encode().hex() in stdin
          and "-U" in stdin, "the value goes over stdin, hex-encoded, as an upsert")


def keychain_long_value():
    print("\nthe real keychain, a key longer than security -i takes on one line")
    import sys as _sys
    if _sys.platform != "darwin":
        print("  (skipped: not macOS)")
        return
    import os as _os
    kc = secrets.Keychain(account="divan-test")
    # The login keychain is one for every checkout on this computer: a name of
    # this run's own, so a second run beside it cannot delete it mid-test.
    service = f"rac-secret-test-longvalue-{_os.getpid()}"
    # A long value in the shape of a PEM key, not a key. The header is put
    # together here so the line is not itself a key header to the audit scan.
    pem = "PRIVATE " + "KEY-----"
    value = "-----BEGIN " + pem + "\n" + "QUJD" * 1500 + "\n-----END " + pem
    try:
        kc.store(service, value)
        secrets.Keychain(account="divan-test").store(service, value + "x")   # second write updates
        got = subprocess.run(["/usr/bin/security", "find-generic-password", "-a", "divan-test",
                              "-s", service, "-w"], capture_output=True, text=True).stdout
        got = bytes.fromhex(got.strip()).decode()   # a value with a newline comes back as hex
        check(got.rstrip("\n") == value + "x", "a 6 KB key is stored whole and updated in place, readable by security without a dialog",
              f"{len(got)} of {len(value) + 1} chars")
    finally:
        subprocess.run(["/usr/bin/security", "delete-generic-password", "-a", "divan-test",
                        "-s", service], capture_output=True)


def keychain_read_back():
    print("\nthe real keychain, read back with the placeholder's own command")
    if sys.platform != "darwin":
        print("  (skipped: not macOS)")
        return
    service = f"rac-secret-test-readback-{os.getpid()}"   # of this run's own, as above
    for label, value in (("plain", "Plain-Value1!"), ("a letter beyond ASCII", "ab\u00f1cd12!"),
                         ("a newline", "line one\nline two")):
        try:
            secrets.Keychain(account="divan-test").store(service, value)
            read = secrets.placeholder("password", service, value=value).split("read with: ", 1)[1].rstrip("]")
            got = subprocess.run(["/bin/sh", "-c", read], capture_output=True).stdout
            check(got.rstrip(b"\n") == value.encode(), f"{label}: the command hands on the value itself",
                  f"{len(got)} bytes")
        finally:
            subprocess.run(["/usr/bin/security", "delete-generic-password", "-a", "divan-test",
                            "-s", service], capture_output=True)


def capture_store():
    print("\ncapture writes each key under its placeholder's service")
    kc = FakeKeychain()
    got = secrets.capture(f"save this {OPENAI}", kc)
    service = secrets.service_for("openai", OPENAI)
    check(kc.items.get(service) == OPENAI and service in got.text, "the key is stored under the service the placeholder names")
    secrets.capture(f"again {OPENAI}", kc)
    check(len(kc.items) == 1, "the same key twice is one entry", f"{len(kc.items)} entries")

    print("\na keychain that refuses still masks")
    records: list[logging.LogRecord] = []
    handler = logging.Handler()
    handler.emit = records.append
    logging.getLogger("rac.secrets").addHandler(handler)
    try:
        got = secrets.capture(f"x {OPENAI} y", RefusingKeychain())
    finally:
        logging.getLogger("rac.secrets").removeHandler(handler)
    logged = " ".join(r.getMessage() for r in records)
    check(OPENAI not in got.text and service in got.text and "not saved" in got.text,
          "the message is masked and says the key was not kept")
    check(service in logged and OPENAI not in logged, "the failure is logged by service, never by value")


class FakeProvider:
    def __init__(self):
        self.prompts: list[str] = []

    async def steer(self, prompt, attachments=None):
        return False

    async def run(self, prompt, attachments=None):
        self.prompts.append(prompt)
        return TurnResult(session_id="sess-1", cost_usd=None, usage=None, duration_ms=1, num_turns=1)

    def has_pending(self):
        return False

    async def interrupt(self):
        pass

    async def close(self):
        pass


async def send_path():
    print("\nthe daemon's send path")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "db.sqlite"
        db = DB(path)
        chat = db.create_chat(title="New chat", provider="claude", model="sonnet", effort=None,
                              perm_mode="ask", cwd="/tmp")

        async def nothing(*_a):
            pass

        s = ChatSession(chat, db, Config(), nothing, nothing)
        provider = FakeProvider()
        s._make_provider = lambda _c: provider
        kc = FakeKeychain()
        s.keychain = kc

        class Host:
            draining = False

            async def resume_interrupted(self, *_a):
                pass

            async def _route_first(self, *_a):
                pass                          # which agent takes the chat is not this test's business

            def _sender(self, *_a):
                return None                   # the person's own message, not another chat's note
        host = Host()
        host.db = db
        host._send_locks = {}
        host.sessions = type("S", (), {"get": staticmethod(lambda _cid: s)})()

        service = secrets.service_for("openai", OPENAI)
        for text in (f"my OpenAI key is: {OPENAI} save it", f"again {OPENAI}"):
            await Server.h_chat_send(host, None, {"chat_id": chat["id"], "text": text})
            await s.running

        rows = sqlite3.connect(path).execute(
            "SELECT payload FROM events WHERE chat_id = ? AND type = 'message.user' ORDER BY seq",
            (chat["id"],)).fetchall()
        stored = [json.loads(r[0])["text"] for r in rows]
        raw = sqlite3.connect(path).iterdump()
        check(len(stored) == 2 and all(service in t and "security find-generic-password" in t for t in stored),
              "the stored message.user carries the keychain placeholder", f"{len(stored)} events")
        check(not any(OPENAI in line or OPENAI[8:] in line for line in raw),
              "no trace of the key anywhere in the database")
        check(len(provider.prompts) == 2 and all(service in p and OPENAI not in p for p in provider.prompts),
              "the provider is handed the placeholder, not the key")
        check(kc.items == {service: OPENAI}, "the keychain holds the key once, under that service",
              f"{len(kc.items)} entries")


async def main() -> int:
    detection()
    keychain_wrapper()
    keychain_long_value()
    keychain_read_back()
    capture_store()
    await send_path()
    print(f"\n{'FAILED: ' + ', '.join(failures) if failures else 'all checks passed'}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
