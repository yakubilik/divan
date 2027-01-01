"""Half of a surrogate pair is stored and sent like any other character.

    .venv312/bin/python -m pytest -q tests/test_half_surrogate.py

A tool's output cut in the middle of an emoji reaches the daemon as a JSON
escape for half of the pair, `"\\ud83d"`, and a client can send one too.
SQLite and the socket write text as strict UTF-8, which has no spelling for
it. Here each place such a character arrives — a tool's output, a card's
label, a chat's and a card's title — is stored, read back and sent through
the real socket writer, and the client's frame is JSON it can parse.
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from board_world import run, world  # noqa: E402,F401
from divan import utf8  # noqa: E402
from divan.server import Conn, Outbox, Server  # noqa: E402

HALF = "\ud83d"            # the first half of an emoji, alone
REPLACED = "\ufffd"


class Sock:
    def __init__(self):
        self.got: list[str] = []
        self.closed = False

    async def send_text(self, msg: str) -> None:
        self.got.append(msg)

    async def close(self) -> None:
        self.closed = True


async def sent(srv: Server, payload: dict) -> dict:
    """`payload` through `send_to` and the socket's own writer: the frame the
    client got, parsed. The writer closing the socket instead is a failure."""
    ws = Sock()
    srv.clients[ws] = object()
    srv.conns[ws] = Conn(None, "127.0.0.1")
    srv.outbox[ws] = Outbox()
    srv.writers[ws] = writer = asyncio.create_task(srv._writer(ws, srv.outbox[ws]))
    try:
        await srv.send_to(ws, payload)
        for _ in range(200):
            if ws.got or writer.done():
                break
            await asyncio.sleep(0.01)
        assert ws.got and not ws.closed, "the writer closed the socket instead of sending"
        ws.got[0].encode("utf-8")
        return json.loads(ws.got[0])
    finally:
        writer.cancel()
        await asyncio.gather(writer, return_exceptions=True)
        for d in (srv.clients, srv.conns, srv.outbox, srv.writers):
            d.pop(ws, None)


async def tool_output(w) -> tuple[str, str]:
    db = w.srv.db
    chat = db.create_chat(title="A chat")
    db.append_event(chat["id"], "tool.result", {"id": "t1", "output": f"cut {HALF}"})
    stored = db.events(chat["id"])[-1]["data"]["output"]
    frame = await sent(w.srv, {"type": "event", "event": "tool.result", "data": {"output": stored}})
    return stored, frame["data"]["output"]


async def card_label(w) -> tuple[str, str]:
    project = w.board.create_project("Divan", repos=[str(w.root / "divan")])
    got = await w.call("board.item.create", {"project_id": project["id"], "title": "A card",
                                             "labels": [f"go {HALF}"]})
    assert "error" not in got, got
    snap = await w.call("board.snapshot")
    stored = snap["items"][0]["labels"][0]
    frame = await sent(w.srv, {"id": 1, "type": "ok", "data": snap})
    return stored, frame["data"]["items"][0]["labels"][0]


async def chat_title(w) -> tuple[str, str]:
    db = w.srv.db
    chat = db.create_chat(title="A chat")
    db.update_chat(chat["id"], title=f"plan {HALF}", last_preview=f"said {HALF}")
    stored = db.get_chat(chat["id"])["title"]
    frame = await sent(w.srv, {"id": 1, "type": "ok", "data": {"chats": [db.get_chat(chat["id"])]}})
    return stored, frame["data"]["chats"][0]["title"]


async def card_title(w) -> tuple[str, str]:
    project = w.board.create_project("Divan", repos=[str(w.root / "divan")])
    got = await w.call("board.item.create", {"project_id": project["id"], "title": f"fix {HALF}"})
    assert "error" not in got, got
    snap = await w.call("board.snapshot")
    stored = snap["items"][0]["title"]
    frame = await sent(w.srv, {"id": 1, "type": "ok", "data": snap})
    return stored, frame["data"]["items"][0]["title"]


# What is kept: a tool's output whole, as the tool wrote it (its JSON escape is
# stored and sent); text a person or an agent gives a name or a label to, with
# the half replaced, since a title is read rather than passed on.
@pytest.mark.parametrize("case, kept", [
    (tool_output, f"cut {HALF}"),
    (card_label, f"go {REPLACED}"),
    (chat_title, f"plan {REPLACED}"),
    (card_title, f"fix {REPLACED}"),
])
def test_half_a_pair_is_stored_and_sent(world, case, kept):  # noqa: F811
    stored, received = run(case(world))
    assert stored == kept
    assert received == kept


def test_a_request_with_half_a_pair_reads_as_text():
    assert utf8.loads('{"type": "chat.send", "data": {"text": "hi \\ud83d"}}') == {
        "type": "chat.send", "data": {"text": f"hi {REPLACED}"}}
    # A pair sent as its two escapes is the one character it spells.
    assert utf8.loads('["\\ud83d\\ude00"]') == ["\U0001F600"]
