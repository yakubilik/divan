"""The office tap speaks pixtuoid's socket protocol both ways (office.py)."""
import asyncio
import os
import shutil
import tempfile
import json
from pathlib import Path

import pytest

from divan.office import SUBSCRIBE, SUBSCRIBED, OfficeTap

LINE = '{"_pixtuoid_source":"claude-code","hook_event_name":"SessionStart","session_id":"s1","cwd":"/tmp"}'


def _sock_dir() -> Path:
    # A unix socket path must stay short, so not pytest's tmp_path.
    d = Path(tempfile.mkdtemp(prefix="px", dir="/tmp"))
    os.chmod(d, 0o700)
    return d


async def _send(path: Path, data: bytes) -> None:
    _, w = await asyncio.open_unix_connection(str(path))
    w.write(data)
    await w.drain()
    w.close()


def test_owns_a_free_socket_keeps_lines_and_relays_them():
    d = _sock_dir()

    async def run():
        tap = OfficeTap(d / "pixtuoid.sock")
        task = asyncio.create_task(tap.run())
        for _ in range(50):
            if tap.mode == "owner":
                break
            await asyncio.sleep(0.02)
        assert tap.mode == "owner"
        # a second pixtuoid subscribes to us
        r, w = await asyncio.open_unix_connection(str(d / "pixtuoid.sock"))
        w.write(SUBSCRIBE)
        await w.drain()
        assert await r.readline() == SUBSCRIBED
        q = tap.watch()
        await _send(d / "pixtuoid.sock", (LINE + "\n").encode())
        t, line = await asyncio.wait_for(q.get(), 2)
        assert line == LINE
        assert (await asyncio.wait_for(r.readline(), 2)).decode().strip() == LINE
        assert [l for _, l in tap.backlog()] == [LINE]
        w.close()
        task.cancel()

    try:
        asyncio.run(run())
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_subscribes_to_a_live_owner():
    d = _sock_dir()
    path = d / "pixtuoid.sock"

    async def run():
        subs: list[asyncio.StreamWriter] = []

        async def owner(r, w):
            if await r.readline() == SUBSCRIBE:
                w.write(SUBSCRIBED)
                await w.drain()
                subs.append(w)

        server = await asyncio.start_unix_server(owner, path=str(path))
        tap = OfficeTap(path)
        task = asyncio.create_task(tap.run())
        for _ in range(50):
            if subs:
                break
            await asyncio.sleep(0.02)
        assert tap.mode == "subscribed"
        q = tap.watch()
        subs[0].write((LINE + "\n").encode())
        await subs[0].drain()
        _, line = await asyncio.wait_for(q.get(), 2)
        assert line == LINE
        task.cancel()
        server.close()

    try:
        asyncio.run(run())
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_divan_chats_become_hook_lines_in_their_rooms():
    import json as _json
    from divan.office import DivanOffice

    class Tap:
        on_line = None
        def backlog(self):
            return []

    chats = [{"id": "abcdef123456", "title": "Fix login", "project": "Babysee", "status": "idle",
              "archived": 0, "created_at": 1000.0, "updated_at": 2000.0}]
    feed = DivanOffice(Tap(), lambda: chats)
    back = feed.backlog()
    assert [(_json.loads(l)["hook_event_name"], r) for _, l, r in back] == [("SessionStart", "Babysee"), ("Stop", "Babysee")]
    assert feed.rooms()["chats"]["abcdef12"]["title"] == "Fix login"

    async def run():
        q = feed.watch()
        feed.observe({"event": "tool.use", "chat_id": "abcdef123456", "data": {"id": "t1", "tool": "Bash", "input": {"command": "ls"}}})
        kind, _, line, room = q.get_nowait()
        body = _json.loads(line)
        assert (kind, body["hook_event_name"], body["tool_name"], body["session_id"], room) == \
            ("line", "PreToolUse", "Bash", "abcdef123456", "Babysee")

    asyncio.run(run())


def test_poll_gives_the_whole_office_first_then_only_what_is_new():
    from divan.office import DivanOffice

    class Tap:
        on_line = None
        def backlog(self):
            return []

    feed = DivanOffice(Tap(), lambda: [{"id": "abcdef123456", "title": "T", "project": "P", "status": "idle",
                                         "archived": 0, "created_at": 1.0, "updated_at": 2.0}])
    first = feed.poll(0)
    assert first["reset"] and len(first["backlog"]) == 2
    assert first["rooms"]["count"] == 1
    assert first["rooms"]["chats"]["abcdef12"]["id"] == "abcdef123456"
    assert first["rooms"]["chats"]["abcdef12"]["room"] == first["backlog"][0][2]
    feed.observe({"event": "turn.started", "chat_id": "abcdef123456", "data": {}})
    nxt = feed.poll(first["seq"])
    assert [i[0] for i in nxt["items"]] == ["line"] and nxt["seq"] == first["seq"] + 1
    assert feed.poll(nxt["seq"])["items"] == []


def test_archived_chats_have_no_desk_even_when_recent():
    import time as _time
    from divan.office import DivanOffice

    now = _time.time()
    chats = [{"id": "open00000000", "title": "Open", "project": "P", "status": "idle",
              "archived": 0, "created_at": now - 60, "updated_at": now - 30},
             {"id": "gone00000000", "title": "Gone", "project": "P", "status": "idle",
              "archived": 1, "created_at": now - 60, "updated_at": now - 5}]
    feed = DivanOffice(OfficeTap(Path("unused.sock")), lambda: chats)
    feed.backlog()
    assert set(feed.rooms()["chats"]) == {"open0000"}
    feed.observe({"event": "chat.updated", "chat_id": "open00000000",
                  "data": {**chats[0], "archived": 1, "updated_at": _time.time()}})
    assert feed.rooms()["count"] == 0


@pytest.mark.parametrize("kind", ["chat.deleted", "chat.updated"])
def test_removing_a_chat_updates_poll_and_snapshot_and_handles_aliases(kind):
    from divan.office import DivanOffice
    chat = {"id": "abcdef123456", "project": "Fixture", "provider_session_id": "current",
            "session_ids": json.dumps({"claude:a": "previous"})}
    archived_boot = {"id": "arch00000000", "project": "Fixture", "archived": True,
                     "provider_session_id": "arch-sid",
                     "session_ids": json.dumps({"claude:b": "arch-old"})}
    feed = DivanOffice(OfficeTap(Path("unused.sock")), lambda: [chat, archived_boot])
    first = feed.poll(0)
    assert feed.sessions == {
        "current": chat["id"], "previous": chat["id"],
        "arch-sid": archived_boot["id"], "arch-old": archived_boot["id"],
    }
    for sid in ("current", "previous", chat["id"], "arch-sid", "arch-old", archived_boot["id"]):
        feed.tap._land(json.dumps({"session_id": sid, "hook_event_name": "SessionStart"}))
    feed.observe({"event": kind, "chat_id": chat["id"], "data": {**chat, "archived": True}})
    update = feed.poll(first["seq"])
    assert json.loads(update["items"][0][2])["hook_event_name"] == "SessionEnd"
    assert update["items"][1] == ["rooms", feed.rooms()]
    assert feed.rooms()["count"] == 0
    if kind == "chat.deleted":
        assert chat["id"] not in feed.sessions.values()
    else:
        assert feed.sessions["current"] == chat["id"] and feed.sessions["previous"] == chat["id"]
        # Later hooks from a still-running archived chat stay out of Terminal.
        after_archive = feed.seq
        feed.tap._land(json.dumps({"session_id": "current", "hook_event_name": "PreToolUse"}))
        assert feed.poll(after_archive)["items"] == []
    assert feed.poll(0)["backlog"] == []
    feed.observe({"event": kind, "chat_id": chat["id"], "data": {**chat, "archived": True}})
    assert feed.poll(update["seq"])["items"] == []


def test_new_or_switched_chat_session_is_cleared_from_terminal_once_learned():
    from divan.office import TERMINAL_ROOM, DivanOffice
    existing = {"id": "held00000000", "title": "Held", "project": "App", "status": "running",
                "archived": 0, "provider_session_id": "held-sid", "created_at": 1.0, "updated_at": 2.0}
    feed = DivanOffice(OfficeTap(Path("unused.sock")), lambda: [existing])
    # Hook arriving before the first observe/poll loads known chats first.
    feed.tap._land(json.dumps({"_pixtuoid_source": "claude-code", "session_id": "held-sid",
                               "hook_event_name": "PreToolUse"}))
    snap = feed.poll(0)
    assert all(r != TERMINAL_ROOM for _, _, r in snap["backlog"])

    # First turn of a new or account-switched chat: its CLI session arrives before chat.updated.
    feed.tap._land(json.dumps({"_pixtuoid_source": "codex", "session_id": "fresh-sid",
                               "hook_event_name": "SessionStart", "cwd": "/tmp/work"}))
    initial = feed.poll(snap["seq"])
    assert len(initial["items"]) == 1 and initial["items"][0][3] == TERMINAL_ROOM

    feed.observe({"event": "chat.updated", "chat_id": "newchat00000", "data": {
        "id": "newchat00000", "title": "New", "project": "App", "status": "idle",
        "archived": 0, "provider_session_id": "fresh-sid", "created_at": 3.0, "updated_at": 4.0,
    }})
    cleaned = feed.poll(initial["seq"])
    ended = [json.loads(i[2]) for i in cleaned["items"] if i[0] == "line" and i[3] == TERMINAL_ROOM]
    assert len(ended) == 1
    assert ended[0]["hook_event_name"] == "SessionEnd"
    assert ended[0]["session_id"] == "fresh-sid" and ended[0]["_pixtuoid_source"] == "codex"
    assert all(r != TERMINAL_ROOM for _, _, r in feed.backlog())
