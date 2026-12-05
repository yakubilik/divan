"""The values of the keychain items the daemon knows are blanked, not just their shapes.

    .venv312/bin/python -m pytest -q tests/test_secret_values.py

The incident: a plain password, stored by mistake as part of a value, was
printed by a later check into a tool result — stored in the events table and
shown on the phone. Nothing about it looked like a key, so the pattern
redaction let it through. Here a tool result carries a known value and the
stored event and the client's frame have it blanked. The keychain is a fake
reader; every value is made up.
"""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from divan import push, secret_values, security  # noqa: E402
from divan.config import Config  # noqa: E402
from divan.db import DB  # noqa: E402
from divan.server import Server  # noqa: E402
from divan.session import ChatSession  # noqa: E402

FAKE_VALUE = "plainpass42"      # no shape a family knows: only its value gives it away
SHORT = "ab12x"                 # five characters: never blanked
SERVICE = "rac-secret-test-shared"


@pytest.fixture(autouse=True)
def _clean():
    secret_values.clear()
    yield
    secret_values.clear()


class Clients:
    """Just enough of Server for `broadcast`: every frame a client would be sent."""

    broadcast = Server.broadcast

    def __init__(self):
        self.sent: list[str] = []
        self.outbox = {"phone": None}
        self.cfg = SimpleNamespace(office=False)
        self.talk = SimpleNamespace(observe=lambda _e: None)
        self._presence = False

    def _enqueue(self, _ws, msg, urgent=False, label="?"):
        self.sent.append(msg)


def _session(clients: Clients):
    db = DB(Path(tempfile.mkdtemp()) / "db.sqlite")
    chat = db.create_chat(provider="claude", model="opus", effort="high", perm_mode="bypass",
                          cwd=tempfile.mkdtemp())

    async def nothing(*_a, **_k):
        return None
    return db, ChatSession(chat, db, Config(), clients.broadcast, nothing)


def test_the_plain_password_passes_the_pattern_redaction():
    # Why this exists at all.
    assert FAKE_VALUE in security.redact(f"value: {FAKE_VALUE}\n")


def test_a_known_value_is_blanked_in_the_stored_event_and_what_clients_get():
    secret_values.watch(SERVICE)
    secret_values.refresh(reader=lambda s: FAKE_VALUE if s == SERVICE else None)

    async def go():
        clients = Clients()
        db, s = _session(clients)
        out = f"stored:\n{FAKE_VALUE}\nnext-value-{FAKE_VALUE}"
        await s.emit("tool.result", {"id": "t1", "output": out, "nested": [{"x": FAKE_VALUE}]}, True)
        await s.emit("message.assistant", {"text": f"The value is {FAKE_VALUE}."}, True)
        await s.emit("text.delta", {"text": f"{FAKE_VALUE} "}, False)
        stored = db.events(s.chat_id)
        assert stored and FAKE_VALUE not in json.dumps(stored, ensure_ascii=False)
        tool = next(e for e in stored if e["event"] == "tool.result")
        assert tool["data"]["output"] == f"stored:\n{secret_values.BLANK}\nnext-value-{secret_values.BLANK}"
        assert tool["data"]["nested"] == [{"x": secret_values.BLANK}]
        # Read back from the database itself, not the object it returned.
        raw = db._c.execute("SELECT payload FROM events WHERE chat_id=?", (s.chat_id,)).fetchall()
        assert raw and all(FAKE_VALUE not in r["payload"] for r in raw)
        assert clients.sent and all(FAKE_VALUE not in m for m in clients.sent)
        assert any(secret_values.BLANK in json.loads(m)["data"].get("output", "") for m in clients.sent)
    asyncio.run(go())


def test_the_providers_redaction_and_push_text_blank_it_too():
    secret_values.set_value(SERVICE, FAKE_VALUE)
    assert security.redact(f"pw {FAKE_VALUE} done") == f"pw {secret_values.BLANK} done"
    sent = []

    class Fake:
        def __init__(self, *_a, **_k): ...
        async def __aenter__(self): return self
        async def __aexit__(self, *_a): return False
        async def post(self, _url, json=None, **_k):
            sent.append(json)
            return SimpleNamespace(status_code=200, json=lambda: {"data": []}, text="")

    orig = push.httpx.AsyncClient
    push.httpx.AsyncClient = Fake
    try:
        asyncio.run(push.send_push(["ExponentPushToken[x]"], f"t {FAKE_VALUE}", f"b {FAKE_VALUE}"))
    finally:
        push.httpx.AsyncClient = orig
    assert sent and FAKE_VALUE not in json.dumps(sent)


def test_a_value_inside_json_text_is_blanked():
    secret_values.set_value(SERVICE, 'quo"te\\pw')
    out = json.dumps({"value": 'quo"te\\pw'})
    assert 'quo\\"te' not in security.redact(out)


def test_values_shorter_than_six_characters_are_not_redacted():
    secret_values.set_value("rac-secret-test-short", SHORT)
    secret_values.set_value(SERVICE, FAKE_VALUE)

    async def go():
        clients = Clients()
        db, s = _session(clients)
        await s.emit("tool.result", {"id": "t1", "output": f"{SHORT} {FAKE_VALUE}"}, True)
        stored = db.events(s.chat_id)[-1]["data"]["output"]
        assert stored == f"{SHORT} {secret_values.BLANK}"
    asyncio.run(go())
    assert security.redact(f"x {SHORT} y") == f"x {SHORT} y"


def test_an_item_a_chat_names_is_read_before_the_event_is_stored(monkeypatch):
    reads = []

    def reader(service):
        reads.append(service)
        return FAKE_VALUE if service == SERVICE else None
    from divan import secret_share
    monkeypatch.setattr(secret_share, "read", reader)

    async def go():
        clients = Clients()
        db, s = _session(clients)
        # What `divan secret put` prints, and the value in the same result.
        await s.emit("tool.result", {"id": "t1", "output": f"[secret-share {SERVICE}]\n{FAKE_VALUE}"}, True)
        assert FAKE_VALUE not in json.dumps(db.events(s.chat_id))
        assert f"[secret-share {SERVICE}]" in db.events(s.chat_id)[-1]["data"]["output"]
        await s.emit("tool.result", {"id": "t2", "output": f"again {SERVICE}"}, True)
    asyncio.run(go())
    assert reads == [SERVICE]          # read once, not on every mention


def test_an_unreadable_item_is_not_asked_for_again_within_the_hour():
    reads = []

    def reader(service):
        reads.append(service)
        return None
    secret_values.watch(SERVICE)
    secret_values.refresh(reader=reader, now=1000.0)
    secret_values.refresh(reader=reader, now=1000.0 + 600)
    assert reads == [SERVICE]
    secret_values.refresh(reader=reader, now=1000.0 + secret_values.FAIL_BACKOFF_S + 1)
    assert reads == [SERVICE, SERVICE]


def test_nothing_known_leaves_payloads_untouched():
    payload = {"output": "anything"}
    assert secret_values.scrub_obj(payload) is payload
    assert not secret_values.due()
