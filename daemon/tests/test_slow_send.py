"""A send that does not finish is named; a long message goes in parts (#726).

    .venv312/bin/python -m pytest -q tests/test_slow_send.py

Since 22 Nov 2026 the phone's socket died about 20 s after every connect with
"a client took over 20.0s to accept a message; dropping it" and nothing else:
not which message, not how big, not what had gone before. The message was the
reply to `chat.list` — 1.3 MB in one frame — and the send that waited was
whatever came after it, because a frame is written whole and only the next
send waits for it to drain. So the line now says both, and a client that asks
for parts (`?parts=1`) gets a long message as `part` frames it joins, with the
heartbeat's answer let through between them.

No network: fake sockets, the real writer.
"""
from __future__ import annotations

import asyncio
import json
import logging
from types import SimpleNamespace

from divan import server as servermod
from divan.server import PART_CHARS, Conn, Outbox, Server
from divan.term import Terms
import os
from pathlib import Path
import tempfile
from divan.talk.service import TalkService


class Sock:
    """A client socket. A send whose text contains `stall_on` never finishes."""

    def __init__(self, stall_on: str | None = None):
        self.stall_on = stall_on
        self.got: list[str] = []
        self.closed = False
        self.sent_one = asyncio.Event()

    async def send_text(self, msg: str) -> None:
        if self.stall_on is not None and self.stall_on in msg:
            await asyncio.Event().wait()
        self.got.append(msg)
        self.sent_one.set()
        await asyncio.sleep(0)               # a real send yields to the loop

    async def close(self) -> None:
        self.closed = True


class Writers:
    """Just enough of Server for the queues and their writers."""

    _enqueue = Server._enqueue
    send_to = Server.send_to
    _drop = Server._drop
    _mark_dropped = Server._mark_dropped
    _writer = Server._writer
    broadcast = Server.broadcast

    def __init__(self):
        self.clients: dict = {}
        self.outbox: dict = {}
        self.writers: dict = {}
        self.conns: dict = {}
        self.cfg = SimpleNamespace(office=False)
        self.talk = TalkService(self, Path(tempfile.gettempdir()))   # no calls on it; broadcast tells it
        self.terms = Terms(self.send_to)

    def attach(self, ws: Sock, parts: bool) -> Conn:
        self.clients[ws] = object()
        conn = self.conns[ws] = Conn(None, "192.168.178.88", parts=parts)
        self.outbox[ws] = Outbox()
        self.writers[ws] = asyncio.create_task(self._writer(ws, self.outbox[ws]))
        return conn


def _chat_list(n: int) -> dict:
    """A reply the size of the phone's: many chats, non-ASCII text in them."""
    return {"chats": [{"id": f"{i:012x}", "title": f"Chat {i} \u00fcber café \U0001F680",
                       "last_preview": "x" * 900} for i in range(n)]}


def _bytes(payload: dict) -> int:
    return len(json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8"))


def test_slow_send_line_names_the_stuck_message(monkeypatch, caplog):
    monkeypatch.setattr(servermod, "SEND_TIMEOUT_S", 0.2)
    hello = {"id": 1, "type": "ok", "data": {"host": {"name": "Mac"}}}
    big = {"id": 2, "type": "ok", "data": _chat_list(300)}

    async def run():
        w = Writers()
        ws = Sock(stall_on='"id": 2,')
        conn = w.attach(ws, parts=False)
        await w.send_to(ws, hello, label="hello ok")
        await w.send_to(ws, big, label="chat.list ok")
        await asyncio.wait_for(w.writers[ws], 3)
        return ws, conn

    with caplog.at_level(logging.WARNING, logger="rac.server"):
        ws, conn = asyncio.run(run())
    lines = [r.getMessage() for r in caplog.records if "took over" in r.getMessage()]
    assert len(lines) == 1, lines
    line = lines[0]
    assert "a client took over 0.2s to accept a message; dropping it:" in line
    assert "stuck='chat.list ok'" in line
    assert f"stuck_bytes={_bytes(big)} " in line
    assert f"sent_bytes={_bytes(hello)} sent_msgs=1 " in line
    assert f"last='hello ok' last_bytes={_bytes(hello)}" in line
    assert conn.dropped == "slow_send" and ws.closed
    # The line written when the socket goes carries the same.
    gone = conn.describe(1005, "")
    assert "dropped_by_daemon=slow_send stuck='chat.list ok'" in gone
    assert f"stuck_bytes={_bytes(big)}" in gone


def test_the_send_that_waits_behind_a_long_one_names_it(monkeypatch, caplog):
    """The phone's case: the long reply is accepted, the next send waits."""
    monkeypatch.setattr(servermod, "SEND_TIMEOUT_S", 0.2)
    big = {"id": 2, "type": "ok", "data": _chat_list(300)}

    async def run():
        w = Writers()
        ws = Sock(stall_on='"ts": 1')
        w.attach(ws, parts=False)
        await w.send_to(ws, big, label="chat.list ok")
        await asyncio.wait_for(ws.sent_one.wait(), 2)
        await w.send_to(ws, {"id": 9, "type": "ok", "data": {"ts": 1}}, urgent=True, label="ping ok")
        await asyncio.wait_for(w.writers[ws], 3)

    with caplog.at_level(logging.WARNING, logger="rac.server"):
        asyncio.run(run())
    line = next(r.getMessage() for r in caplog.records if "took over" in r.getMessage())
    assert "stuck='ping ok'" in line
    assert f"last='chat.list ok' last_bytes={_bytes(big)}" in line


def test_event_labels_are_the_event_name(monkeypatch, caplog):
    monkeypatch.setattr(servermod, "SEND_TIMEOUT_S", 0.2)

    async def run():
        w = Writers()
        ws = Sock(stall_on="turn.delta")
        w.attach(ws, parts=False)
        await w.broadcast({"event": "turn.delta", "chat_id": "c", "seq": 4, "data": {}, "ts": 0})
        await asyncio.wait_for(w.writers[ws], 3)

    with caplog.at_level(logging.WARNING, logger="rac.server"):
        asyncio.run(run())
    line = next(r.getMessage() for r in caplog.records if "took over" in r.getMessage())
    assert "stuck='event turn.delta'" in line and "sent_msgs=0 " in line and "last=none" in line


def _join(frames: list[str]) -> tuple[list[str], list[dict]]:
    """What the phone does with what it got: whole messages, parts joined."""
    whole, buf, between = [], [], []
    for f in frames:
        m = json.loads(f)
        if m.get("type") != "part":
            (between if buf else whole).append(f)
            continue
        assert m["part"] == len(buf)
        buf.append(m["data"])
        if m["part"] == m["of"] - 1:
            whole.append("".join(buf))
            buf = []
    assert not buf
    return whole, [json.loads(b) for b in between]


def test_parts_client_gets_a_long_message_in_parts_and_pings_between():
    big = {"id": 2, "type": "ok", "data": _chat_list(400)}
    text = json.dumps(big, ensure_ascii=False, default=str)
    assert len(text) > 4 * PART_CHARS

    async def run():
        w = Writers()
        ws = Sock()
        w.attach(ws, parts=True)
        await w.send_to(ws, big, label="chat.list ok")
        await asyncio.wait_for(ws.sent_one.wait(), 2)          # the first part is out
        await w.send_to(ws, {"id": 9, "type": "ok", "data": {"ts": 1}}, urgent=True, label="ping ok")
        await w.send_to(ws, {"id": 3, "type": "ok", "data": {"after": True}})
        for _ in range(200):
            if len(ws.got) and '"after"' in ws.got[-1]:
                break
            await asyncio.sleep(0.01)
        for t in list(w.writers.values()):
            t.cancel()
        return ws.got

    got = asyncio.run(run())
    parts = [json.loads(f) for f in got if json.loads(f).get("type") == "part"]
    assert len(parts) == -(-len(text) // PART_CHARS) and all(len(p["data"]) <= PART_CHARS for p in parts)
    whole, between = _join(got)
    # Nothing lost or changed: the same text, then the reply queued after it.
    assert whole[0] == text and json.loads(whole[0]) == big
    assert json.loads(whole[-1])["data"] == {"after": True}
    # The heartbeat's answer did not wait for the whole list.
    assert [b["id"] for b in between] == [9]


def test_a_client_that_did_not_ask_for_parts_gets_it_whole():
    big = {"id": 2, "type": "ok", "data": _chat_list(400)}

    async def run():
        w = Writers()
        ws = Sock()
        w.attach(ws, parts=False)
        await w.send_to(ws, big)
        await asyncio.wait_for(ws.sent_one.wait(), 2)
        for t in list(w.writers.values()):
            t.cancel()
        return ws.got

    got = asyncio.run(run())
    assert len(got) == 1 and json.loads(got[0]) == big
