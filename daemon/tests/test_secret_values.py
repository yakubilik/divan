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


class FakeKeychain:
    """Stands in for `security`: `lookup` as `secret_share.lookup` answers.
    Items in `locked` cannot be read (a dialog nobody answered)."""

    def __init__(self):
        self.items: dict[str, str] = {}
        self.locked: set[str] = set()
        self.reads: list[str] = []

    def lookup(self, service, timeout=10.0):
        self.reads.append(service)
        if service in self.locked:
            return None, False
        if service not in self.items:
            return None, True
        return self.items[service], False


@pytest.fixture
def keychain(monkeypatch):
    from divan import secret_share
    kc = FakeKeychain()
    monkeypatch.setattr(secret_share, "lookup", kc.lookup)
    return kc


def _clear_of(value: str, db, clients, chat_id) -> bool:
    raw = db._c.execute("SELECT payload FROM events WHERE chat_id=?", (chat_id,)).fetchall()
    return (all(value not in r["payload"] for r in raw)
            and all(value not in m for m in clients.sent))


def test_an_item_a_chat_names_is_read_before_the_event_is_stored(keychain):
    keychain.items[SERVICE] = FAKE_VALUE

    async def go():
        clients = Clients()
        db, s = _session(clients)
        # What `divan secret put` prints, and the value in the same result.
        await s.emit("tool.result", {"id": "t1", "output": f"[secret-share {SERVICE}]\n{FAKE_VALUE}"}, True)
        assert FAKE_VALUE not in json.dumps(db.events(s.chat_id))
        assert f"[secret-share {SERVICE}]" in db.events(s.chat_id)[-1]["data"]["output"]
        await s.emit("tool.result", {"id": "t2", "output": f"again {SERVICE}"}, True)
        assert _clear_of(FAKE_VALUE, db, clients, s.chat_id)
    asyncio.run(go())
    # Every stored event that names it reads it again: a mention is what
    # happens around a change.
    assert keychain.reads == [SERVICE, SERVICE]


def test_an_item_named_before_it_exists_is_read_once_it_does(keychain):
    # Named first by a check that finds nothing, then made: `divan secret put`
    # prints its token, and a later check prints the value.
    async def go():
        clients = Clients()
        db, s = _session(clients)
        await s.emit("tool.use", {"id": "t1", "tool": "Bash", "input": {
            "command": f"security find-generic-password -s {SERVICE} >/dev/null || echo none"}}, True)
        await s.emit("tool.result", {"id": "t1", "output": "none"}, True)
        assert SERVICE in secret_values.watched()
        keychain.items[SERVICE] = FAKE_VALUE
        await s.emit("tool.result", {"id": "t2", "output": f"[secret-share {SERVICE} Test]"}, True)
        await s.emit("tool.result", {"id": "t3", "output": f"value: {FAKE_VALUE}"}, True)
        assert db.events(s.chat_id)[-1]["data"]["output"] == f"value: {secret_values.BLANK}"
        assert _clear_of(FAKE_VALUE, db, clients, s.chat_id)
    asyncio.run(go())


def test_a_missing_item_is_not_backed_off_but_an_unreadable_one_is(keychain):
    other = "rac-secret-test-locked"
    keychain.locked.add(other)
    secret_values.watch(SERVICE)
    secret_values.watch(other)
    secret_values.refresh(now=1000.0)
    keychain.items[SERVICE] = FAKE_VALUE
    # The next periodic refresh, minutes later, finds the item made since.
    secret_values.refresh(now=1000.0 + secret_values.REFRESH_S)
    assert secret_values.scrub(f"x {FAKE_VALUE}") == f"x {secret_values.BLANK}"
    assert keychain.reads.count(SERVICE) == 2 and keychain.reads.count(other) == 1


def test_an_overwritten_item_is_read_again_when_its_token_comes(keychain):
    old = "firstvalue7"
    keychain.items[SERVICE] = old

    async def go():
        clients = Clients()
        db, s = _session(clients)
        await s.emit("message.assistant", {"text": f"[secret-share {SERVICE} Test]"}, True)
        # `divan secret put` overwrites the watched item, then a check prints it.
        keychain.items[SERVICE] = FAKE_VALUE
        await s.emit("tool.result", {"id": "t1", "output": f"[secret-share {SERVICE} Test]"}, True)
        await s.emit("tool.result", {"id": "t2", "output": f"{FAKE_VALUE}\n"}, True)
        assert db.events(s.chat_id)[-1]["data"]["output"] == f"{secret_values.BLANK}\n"
        assert _clear_of(FAKE_VALUE, db, clients, s.chat_id)
    asyncio.run(go())
    # The value it had is still blanked: it may still be printed somewhere.
    assert secret_values.scrub(old) == secret_values.BLANK


def test_shared_items_are_watched_again_after_a_restart(keychain):
    keychain.items[SERVICE] = FAKE_VALUE
    keychain.items["rac-secret-test-put"] = "putvalue99"

    async def go():
        clients = Clients()
        db, s = _session(clients)
        await s.emit("message.assistant", {"text": f"Here: [secret-share {SERVICE} Test]"}, True)
        await s.emit("tool.result", {"id": "t1", "output": "[secret-share rac-secret-test-put]"}, True)
        await s.emit("message.user", {"text": "[secret-share rac-secret-test-user]"}, True)
        assert db.shared_services() == ["rac-secret-test-put", SERVICE]

        secret_values.clear()          # what a restart leaves
        assert secret_values.scrub(FAKE_VALUE) == FAKE_VALUE
        host = SimpleNamespace(db=db, _shares_seeded=False,
                               cfg=SimpleNamespace(refresh_tunnel=lambda: None, sudo_secret=""))
        await Server._keep_secret_values(host)
        assert host._shares_seeded
        assert secret_values.watched() == {SERVICE, "rac-secret-test-put"}

        await s.emit("tool.result", {"id": "t2", "output": f"{FAKE_VALUE} putvalue99"}, True)
        assert db.events(s.chat_id)[-1]["data"]["output"] == f"{secret_values.BLANK} {secret_values.BLANK}"
        assert _clear_of(FAKE_VALUE, db, clients, s.chat_id)
    asyncio.run(go())


def test_the_chat_row_and_the_chat_list_carry_no_known_value(tmp_path):
    secret_values.set_value(SERVICE, FAKE_VALUE)
    db = DB(tmp_path / "db.sqlite")
    chat = db.create_chat(provider="claude", model="opus", effort="high", perm_mode="bypass",
                          cwd=tempfile.mkdtemp())
    cfg = Config()
    cfg.approval_timeout_s = 0.05
    notified = []

    async def notify(kind, data):
        notified.append(data)

    async def nothing(*_a, **_k):
        return None
    s = ChatSession(chat, db, cfg, nothing, notify)

    async def go():
        # A command awaiting approval: its preview goes onto the chat row.
        await s._approval("Bash", {"command": f"echo {FAKE_VALUE} | sudo -S true"}, "asks")
        row = db._c.execute("SELECT * FROM chats WHERE id=?", (s.chat_id,)).fetchone()
        assert FAKE_VALUE not in json.dumps(dict(row)) and secret_values.BLANK in row["last_preview"]
        assert notified and FAKE_VALUE not in json.dumps(notified)
        # A user message: the title and the preview are made from its text.
        db.update_chat(s.chat_id, title=f"Store {FAKE_VALUE}", last_preview=f"Store {FAKE_VALUE} now")
        db.recap_chat(s.chat_id, f"keep {FAKE_VALUE}", [f"stored {FAKE_VALUE}"])
        row = db._c.execute("SELECT * FROM chats WHERE id=?", (s.chat_id,)).fetchone()
        assert FAKE_VALUE not in json.dumps(dict(row))
        assert row["title"] == f"Store {secret_values.BLANK}"

        # A row written before the value was known still goes out blanked.
        db._c.execute("UPDATE chats SET last_preview=? WHERE id=?", (f"old {FAKE_VALUE}", s.chat_id))
        sent = []
        host = SimpleNamespace(
            db=db, cfg=cfg, _agent_marks=lambda chats: {}, _project_marks=lambda chats: {},
            _enqueue=lambda ws, msg, urgent=False, label="?": sent.append(msg))
        listed = await Server.h_chat_list(host, SimpleNamespace(id="phone"), {})
        await Server.send_to(host, "ws", {"id": 1, "type": "ok", "data": listed})
        assert sent and FAKE_VALUE not in sent[0]
        mine = next(c for c in json.loads(sent[0])["data"]["chats"] if c["id"] == s.chat_id)
        assert mine["title"] == f"Store {secret_values.BLANK}"
        assert mine["last_preview"] == f"old {secret_values.BLANK}"
        # The one answer that is the value, on purpose: `secret.copy`'s.
        await Server.send_to(host, "ws", {"id": 2, "type": "ok", "data": {"value": FAKE_VALUE}},
                             scrub=False)
        assert FAKE_VALUE in sent[-1]
    asyncio.run(go())


def _streamed(sent: list[str], kind: str = "text.delta") -> str:
    return "".join(json.loads(m)["data"]["text"] for m in sent
                   if json.loads(m)["event"] == kind)


def test_a_value_split_across_streamed_pieces_never_reaches_a_client_whole():
    secret_values.set_value(SERVICE, FAKE_VALUE)

    async def go():
        clients = Clients()
        db, s = _session(clients)
        s.cfg.demo = True
        provider = s._make_provider(db.get_chat(s.chat_id))
        emit = provider.emit
        for piece in ("The value is pla", "in", "pass", "42 and it", " is ok."):
            await emit("text.delta", {"segment": 0, "text": piece}, False)
        await emit("thinking.delta", {"text": "maybe plainp"}, False)
        await emit("thinking.delta", {"text": "ass42?"}, False)
        await emit("message.assistant", {"segment": 0,
                                         "text": f"The value is {FAKE_VALUE} and it is ok."}, True)
        assert FAKE_VALUE not in _streamed(clients.sent)
        assert _streamed(clients.sent) == f"The value is {secret_values.BLANK} and it is ok."
        assert _streamed(clients.sent, "thinking.delta") == f"maybe {secret_values.BLANK}?"
        assert all(FAKE_VALUE not in m for m in clients.sent)

        # Text that only looks like a start is sent once the stream ends.
        clients.sent.clear()
        await emit("text.delta", {"segment": 1, "text": "ends in plain"}, False)
        assert _streamed(clients.sent) == "ends in "
        await emit("text.delta", {"segment": 2, "text": "next"}, False)
        texts = [(json.loads(m)["data"]["segment"], json.loads(m)["data"]["text"]) for m in clients.sent]
        assert texts == [(1, "ends in "), (1, "plain"), (2, "next")]
        await emit("tool.use", {"id": "t1", "tool": "Bash", "input": {"command": "true"}}, True)
        assert _streamed(clients.sent) == "ends in plainnext"
    asyncio.run(go())


def test_text_held_when_a_turn_stops_is_not_carried_into_the_next():
    secret_values.set_value(SERVICE, FAKE_VALUE)

    async def go():
        clients = Clients()
        db, s = _session(clients)
        s.cfg.demo = True
        emit = s._make_provider(db.get_chat(s.chat_id)).emit
        await emit("text.delta", {"segment": 0, "text": "stopped at plain"}, False)
        # Stopped: no message for the segment, the session ends the turn.
        await s.emit("turn.done", {"stopped": True}, True)
        await emit("text.delta", {"segment": 0, "text": "fresh answer"}, False)
        texts = [json.loads(m)["data"]["text"] for m in clients.sent
                 if json.loads(m)["event"] == "text.delta"]
        assert texts == ["stopped at ", "plain", "fresh answer"]
        events = [json.loads(m)["event"] for m in clients.sent]
        assert events.index("turn.done") > 1      # the held end went out before it
    asyncio.run(go())


def test_streamed_text_with_nothing_known_is_sent_as_it_comes():
    stream = secret_values.Stream()
    first, data = stream.feed("text.delta", {"segment": 0, "text": "plain"})
    assert first == [] and data == {"segment": 0, "text": "plain"}
    assert stream.flush() == []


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


def test_reset_delta_discards_held_tail_and_forwards_clear_only_reset():
    secret_values.set_value(SERVICE, FAKE_VALUE)

    # 1. Direct Stream.pending() and Stream.feed() with a clear-only reset delta.
    stream = secret_values.Stream()
    first, data = stream.feed("text.delta", {"segment": 0, "text": "Aborted prefix pla"})
    assert first == [] and data == {"segment": 0, "text": "Aborted prefix "}
    assert "text.delta" in stream._held

    reset_payload = {"segment": 0, "text": "", "reset": True}
    assert stream.pending("text.delta", reset_payload) == ""
    first, reset_out = stream.feed("text.delta", reset_payload)
    assert first == []
    assert reset_out == {"segment": 0, "text": "", "reset": True}
    assert stream.flush() == []

    # Next chunk after reset must not carry the discarded "pla" prefix.
    first, after = stream.feed("text.delta", {"segment": 0, "text": "inpass42 would have matched if stale"})
    assert first == [] and after == {"segment": 0, "text": "inpass42 would have matched if stale"}

    # 2. Direct Stream.feed() without prior pending() also discards held tail on reset (same or different segment)
    # and handles a replacement reset chunk whose own tail holds a secret prefix without re-sending reset on flush.
    stream2 = secret_values.Stream()
    stream2.feed("text.delta", {"segment": 0, "text": "Stale tail plain"})
    assert "text.delta" in stream2._held
    first2, repl_out = stream2.feed(
        "text.delta",
        {"segment": 0, "text": f"Fresh {FAKE_VALUE} ending in plain", "reset": True},
    )
    assert first2 == []
    assert repl_out == {"segment": 0, "text": f"Fresh {secret_values.BLANK} ending in ", "reset": True}
    flushed2 = stream2.flush()
    assert flushed2 == [("text.delta", {"segment": 0, "text": "plain"})]

    # 3. End-to-end through ChatSession provider emit wrapper: clear-only reset reaches broadcast clients.
    async def go():
        clients = Clients()
        db, s = _session(clients)
        s.cfg.demo = True
        emit = s._make_provider(db.get_chat(s.chat_id)).emit
        await emit("text.delta", {"segment": 0, "text": "Partial ending in plainp"}, False)
        await emit("text.delta", {"segment": 0, "text": "", "reset": True}, False)
        await emit("thinking.delta", {"text": "Retrying..."}, False)
        await emit("text.delta", {"segment": 0, "text": "ass42 is not glued onto the aborted prefix."}, False)
        await emit("message.assistant", {"segment": 0, "text": "ass42 is not glued onto the aborted prefix."}, True)

        deltas = [json.loads(m)["data"] for m in clients.sent if json.loads(m)["event"] == "text.delta"]
        assert deltas == [
            {"segment": 0, "text": "Partial ending in "},
            {"segment": 0, "text": "", "reset": True},
            {"segment": 0, "text": "ass42 is not glued onto the aborted prefix."},
        ]
        events_order = [json.loads(m)["event"] for m in clients.sent]
        reset_idx = next(
            i for i, m in enumerate(clients.sent)
            if json.loads(m)["event"] == "text.delta" and json.loads(m)["data"].get("reset")
        )
        think_idx = events_order.index("thinking.delta")
        assert reset_idx < think_idx

    asyncio.run(go())
