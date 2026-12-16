"""A chat never stays "running" with no turn behind it.

16 Dec 2026: signing out the account a chat was answering on dropped its
session mid-turn. `close` cancelled the turn's task before it could reach
`_finish`, so the row kept `status='running'`, no `turn.done` was written, and
every screen drew the chat thinking for over an hour; Stop did nothing, since
there was no session left to stop.
"""
import asyncio
import time

from test_delivery_review import chat, rig, send, until  # noqa: F401
from test_send_now import InterruptibleProvider


def ends(host, cid):
    return [e for e in host.db.events(cid) if e["event"] in ("turn.done", "turn.error")]


def test_dropping_a_session_mid_turn_ends_the_turn(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        provider = rig[1][cid] = InterruptibleProvider()
        gate = asyncio.Event()
        provider.gates = [gate]
        # A provider whose interrupt has not landed yet when the task is
        # cancelled, as with a real CLI: the cancel always wins.
        provider.interrupt = lambda: asyncio.sleep(0)
        await send(host, cid, "Long job", "m0")
        await until(lambda: len(provider.calls) == 1)
        assert host.db.get_chat(cid)["status"] == "running"

        await host.sessions.drop(cid)       # what a sign-out or account delete does

        assert host.db.get_chat(cid)["status"] == "idle"
        assert [e["data"].get("stop_reason") for e in ends(host, cid)] == ["interrupted"]
    asyncio.run(go())


def test_stop_ends_a_turn_nothing_runs(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        host.db.update_chat(cid, status="running")
        assert host.sessions.peek(cid) is None

        assert await host.h_chat_interrupt(None, {"chat_id": cid}) == {}

        assert host.db.get_chat(cid)["status"] == "idle"
        assert len(ends(host, cid)) == 1
    asyncio.run(go())


def test_reaper_ends_stale_turns_and_leaves_live_ones(rig):
    async def go():
        host = rig[0]()
        stale, live, fresh = chat(host), chat(host), chat(host)
        archived = chat(host)
        provider = rig[1][live] = InterruptibleProvider()
        gate = asyncio.Event()
        provider.gates = [gate]
        await send(host, live, "Working", "m0")
        await until(lambda: len(provider.calls) == 1)
        for cid in (stale, fresh, archived):
            host.db.update_chat(cid, status="running")
        host.db.update_chat(archived, archived=1)
        old = time.time() - 3600
        with host.db._lock:
            host.db._c.execute("UPDATE chats SET updated_at=? WHERE id IN (?,?,?)",
                               (old, stale, live, archived))
            host.db._c.commit()

        await host.sessions.settle_stale()

        assert host.db.get_chat(stale)["status"] == "idle"
        assert host.db.get_chat(archived)["status"] == "idle"
        assert host.db.get_chat(archived)["archived"]
        # A turn still running, and one only just marked running, are left be.
        assert host.db.get_chat(live)["status"] == "running"
        assert host.db.get_chat(fresh)["status"] == "running"
        assert ends(host, live) == []
        gate.set()
        await host.sessions.get(live).running
        assert host.db.get_chat(live)["status"] == "idle"
    asyncio.run(go())
