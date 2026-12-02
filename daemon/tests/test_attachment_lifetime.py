"""Chat deletion and immutable view ownership, using only temporary fixtures."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from divan import attachments, server
from divan.config import Config
from divan.db import DB
from divan.errors import Err
from divan.session import ChatSession


@pytest.fixture
def store(tmp_path, monkeypatch):
    uploads = tmp_path / "uploads"
    monkeypatch.setattr(attachments, "UPLOAD_DIR", uploads)
    monkeypatch.setattr(attachments, "VIEW_DIR", uploads / "shown")
    monkeypatch.setattr(server, "UPLOAD_DIR", uploads)
    srv = object.__new__(server.Server)
    srv.db = DB(tmp_path / "db.sqlite")
    srv.sessions = SimpleNamespace(drop=AsyncMock())
    srv.broadcast = AsyncMock()
    yield srv
    srv.db._c.close()


def picture(path, color="red"):
    Image.new("RGB", (8, 8), color).save(path)
    return {"path": str(path), "kind": "image", "name": path.name}


def test_missing_chat_has_no_side_effects_and_valid_delete_is_scoped(store):
    chats = [store.db.create_chat(title=title) for title in ("First", "Second")]
    files = []
    for chat in chats:
        directory = attachments.UPLOAD_DIR / chat["id"]
        directory.mkdir(parents=True)
        file = directory / "note.txt"
        file.write_text("dummy attachment")
        files.append(file)
        store.db.append_event(chat["id"], "message.user", {"text": "hello"})

    async def run():
        for request in ({}, {"chat_id": ""}, {"chat_id": "unknown-chat"}, {"chat_id": None}):
            with pytest.raises(Err) as caught:
                await store.h_chat_delete(None, request)
            assert caught.value.code == "no_chat"
        assert all(file.read_text() == "dummy attachment" for file in files)
        assert all(store.db.events(chat["id"]) for chat in chats)
        store.sessions.drop.assert_not_awaited()
        store.broadcast.assert_not_awaited()
        assert await store.h_chat_delete(None, {"chat_id": chats[0]["id"]}) == {}
        assert not files[0].exists() and files[1].exists()
        assert store.db.get_chat(chats[0]["id"]) is None
        assert store.db.events(chats[0]["id"]) == []
        assert store.db.get_chat(chats[1]["id"]) is not None
        store.sessions.drop.assert_awaited_once_with(chats[0]["id"])
        assert store.broadcast.call_args.args[0]["event"] == "chat.deleted"

    asyncio.run(run())


def test_same_source_produces_immutable_atomically_published_views(store, tmp_path, monkeypatch):
    source = tmp_path / "shot.png"
    att = picture(source)
    original = source.read_bytes()
    link = os.link

    def publish(ready, destination):
        assert not destination.exists()
        assert Path(ready).read_bytes() == source.read_bytes()
        link(ready, destination)

    monkeypatch.setattr(attachments.os, "link", publish)
    first = Path(attachments.keep_views([att])[0]["view"])
    assert attachments.keep_views([att])[0]["view"] == str(first)
    stamp = source.stat().st_mtime_ns
    picture(source, "blue")
    os.utime(source, ns=(stamp, stamp))
    second = Path(attachments.keep_views([att])[0]["view"])
    assert second != first
    assert first.read_bytes() == original
    assert second.read_bytes() == source.read_bytes()
    monkeypatch.setattr(attachments, "VIEW_VERSION", "v2")
    third = Path(attachments.keep_views([att])[0]["view"])
    assert third not in (first, second)
    source.unlink()
    assert all(p.is_file() for p in (first, second, third))
    assert not list(attachments.VIEW_DIR.glob(".view-*"))


@pytest.mark.parametrize("convert", [True, False])
def test_conversion_and_fallback_keep_a_complete_snapshot(store, tmp_path, monkeypatch, convert):
    source = tmp_path / "large.png"
    att = picture(source)
    original = source.read_bytes()
    monkeypatch.setattr(attachments, "KEEP_AS_IS", 1)

    def shrink(snapshot, destination):
        assert snapshot.read_bytes() == original
        picture(source, "blue")
        if convert:
            Image.new("RGB", (4, 4), "red").save(destination)
        return convert

    monkeypatch.setattr(attachments, "_shrink", shrink)
    view = Path(attachments.keep_views([att])[0]["view"])
    if convert:
        with Image.open(view) as image:
            assert image.format == "JPEG" and image.size == (4, 4)
    else:
        assert view.read_bytes() == original
    assert not list(attachments.VIEW_DIR.glob(".view-*"))


@pytest.mark.parametrize("legacy", [False, True])
def test_shared_views_survive_until_last_stored_reference_is_deleted(store, tmp_path, legacy):
    source = tmp_path / "shot.png"
    att = picture(source)
    if legacy:
        attachments.VIEW_DIR.mkdir(parents=True)
        view = attachments.VIEW_DIR / "shot-0123456789.png"
        view.write_bytes(source.read_bytes())
    else:
        view = Path(attachments.keep_views([att])[0]["view"])
    first, second = [store.db.create_chat(title=title) for title in ("First", "Second")]
    first_payload = {"attachments": [{**att, "view": str(view)}]}
    # The second chat attaches the copy itself, using an equivalent path.
    alias = view.parent / "unused" / ".." / view.name
    second_payload = {"attachments": [{"path": str(alias), "kind": "image"}]}
    for chat, payload in ((first, first_payload), (second, second_payload)):
        store.db._c.execute("INSERT INTO events (chat_id,type,payload,ts) VALUES (?,?,?,0)",
                            (chat["id"], "message.assistant", json.dumps(payload)))
    store.db._c.commit()
    for _ in range(510):
        store.db.append_event(second["id"], "tool.result", {"text": "dummy"})
    store.db._c.close()
    store.db = DB(tmp_path / "db.sqlite")
    if legacy:
        picture(source, "blue")
        current = Path(attachments.keep_views([att])[0]["view"])
        assert current != view
        assert current.read_bytes() != view.read_bytes()

    async def run():
        await store.h_chat_delete(None, {"chat_id": first["id"]})
        assert view.is_file() and source.is_file()
        await store.h_chat_delete(None, {"chat_id": second["id"]})
        assert not view.exists() and source.is_file()

    asyncio.run(run())


def test_session_persists_view_after_unarchive_broadcast(store, tmp_path):
    source = tmp_path / "shot.png"
    att = picture(source)
    view = Path(attachments.keep_views([att])[0]["view"])
    first = store.db.create_chat(title="First")
    store.db.append_event(first["id"], "message.assistant", {"attachments": [{**att, "view": str(view)}]})
    second = store.db.create_chat(title="Second", cwd=str(tmp_path), archived=1)

    async def broadcast(event):
        if event["event"] == "chat.updated":
            await store.h_chat_delete(None, {"chat_id": first["id"]})
            assert not view.exists()

    session = ChatSession(second, store.db, Config(allowed_roots=[str(tmp_path)]), broadcast, AsyncMock())
    asyncio.run(session.emit("message.assistant", {"text": f"![shot]({source})"}, True))
    saved = store.db.events(second["id"])[0]["data"]["attachments"][0]
    assert Path(saved["view"]).read_bytes() == source.read_bytes()
    asyncio.run(store.h_chat_delete(None, {"chat_id": second["id"]}))
    assert not Path(saved["view"]).exists()


def test_deleted_session_does_not_leave_an_unowned_view(store, tmp_path):
    source = tmp_path / "shot.png"
    picture(source)
    chat = store.db.create_chat(title="Closing", cwd=str(tmp_path), archived=1)

    async def broadcast(event):
        if event["event"] == "chat.updated":
            await store.h_chat_delete(None, {"chat_id": chat["id"]})

    session = ChatSession(chat, store.db, Config(allowed_roots=[str(tmp_path)]), broadcast, AsyncMock())
    asyncio.run(session.emit("message.assistant", {"text": f"![shot]({source})"}, True))
    assert store.db.events(chat["id"]) == []
    assert not attachments.VIEW_DIR.exists()
