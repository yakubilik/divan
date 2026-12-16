"""A chat never stays "running" with no turn behind it.

16 Dec 2026: signing out the account a chat was answering on dropped its
session mid-turn. `close` cancelled the turn's task before it could reach
`_finish`, so the row kept `status='running'`, no `turn.done` was written, and
every screen drew the chat thinking for over an hour; Stop did nothing, since
there was no session left to stop.
"""
import asyncio
import time

import pytest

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
        host.db.append_event(cid, "tool.use", {"id": "t1", "tool": "Bash", "input": {}})

        await host.sessions.drop(cid)       # what a sign-out or account delete does

        assert host.db.get_chat(cid)["status"] == "idle"
        assert [e["data"].get("stop_reason") for e in ends(host, cid)] == ["interrupted"]
        # No call is left drawn running with nothing to finish it.
        assert [e["data"]["id"] for e in host.db.events(cid) if e["event"] == "tool.result"] == ["t1"]
    asyncio.run(go())


def test_a_cli_that_fails_to_close_still_ends_the_cut_turn(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        provider = rig[1][cid] = InterruptibleProvider()
        provider.gates = [asyncio.Event()]
        provider.interrupt = lambda: asyncio.sleep(0)

        async def broken_close():
            raise RuntimeError("Dummy disconnect failure")
        provider.close = broken_close
        await send(host, cid, "Long job", "m0")
        await until(lambda: len(provider.calls) == 1)

        with pytest.raises(RuntimeError):
            await host.sessions.drop(cid)

        assert host.db.get_chat(cid)["status"] == "idle"
        assert [e["data"].get("stop_reason") for e in ends(host, cid)] == ["interrupted"]
    asyncio.run(go())


def test_a_send_while_the_session_closes_keeps_its_turn(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        provider = rig[1][cid] = InterruptibleProvider()
        first, second = asyncio.Event(), asyncio.Event()
        provider.gates = [first, second]
        provider.interrupt = lambda: asyncio.sleep(0)
        await send(host, cid, "Long job", "m0")
        await until(lambda: len(provider.calls) == 1)

        dropping = asyncio.create_task(host.sessions.drop(cid))
        await asyncio.sleep(0)
        await send(host, cid, "Next one", "m1")
        await dropping

        session = host.sessions.peek(cid)
        assert session is not None and session.is_busy()
        assert host.db.get_chat(cid)["status"] == "running"
        second.set()
        await session.running
        assert host.db.get_chat(cid)["status"] == "idle"
    asyncio.run(go())


def test_stop_ends_a_turn_nothing_runs(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        host.db.update_chat(cid, status="running")
        host.db.append_event(cid, "message.user", {"text": "Dummy request"}, turn_id="lost")
        assert host.sessions.peek(cid) is None

        assert await host.h_chat_interrupt(None, {"chat_id": cid}) == {}

        assert host.db.get_chat(cid)["status"] == "idle"
        assert len(ends(host, cid)) == 1
        # Stopped means stopped: a restart does not run that message again.
        assert host.db.deliveries(cid, ("running", "pending")) == []
    asyncio.run(go())


def test_nothing_is_settled_once_the_daemon_lets_go_for_a_restart(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        host.db.update_chat(cid, status="running")
        await host.sessions.detach_all()

        await host.sessions.settle(cid)

        assert host.db.get_chat(cid)["status"] == "running"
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


def test_an_open_question_after_the_turn_is_not_a_stuck_turn(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        session = host.sessions.get(cid)
        # A helper left running after the turn asks for approval: no turn task.
        asking = asyncio.create_task(session._approval("Bash", {"command": "ls"}, None))
        await until(lambda: session.pending)
        assert host.db.get_chat(cid)["status"] == "awaiting_approval"
        with host.db._lock:
            host.db._c.execute("UPDATE chats SET updated_at=? WHERE id=?", (time.time() - 3600, cid))
            host.db._c.commit()

        await host.sessions.settle_stale()
        assert host.db.get_chat(cid)["status"] == "awaiting_approval"

        assert session.respond(next(iter(session.pending)), "allow")
        await asking
        assert host.db.get_chat(cid)["status"] == "idle"
    asyncio.run(go())


def test_a_question_asked_while_closing_does_not_hide_the_cut_turn(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        provider = rig[1][cid] = InterruptibleProvider()
        provider.gates = [asyncio.Event()]
        session = host.sessions.get(cid)
        late = []

        async def interrupt():
            # The CLI asks once more on its way down; closing it cancels the ask.
            late.append(asyncio.create_task(session._approval("Bash", {"command": "ls"}, None)))
            await asyncio.sleep(0)

        async def close():
            for task in late:
                task.cancel()
            await asyncio.gather(*late, return_exceptions=True)

        provider.interrupt, provider.close = interrupt, close
        await send(host, cid, "Long job", "m0")
        await until(lambda: len(provider.calls) == 1)

        await host.sessions.drop(cid)

        assert late and host.db.get_chat(cid)["status"] == "idle"
        assert [e["data"].get("stop_reason") for e in ends(host, cid)] == ["interrupted"]
    asyncio.run(go())


def test_closing_a_chat_with_no_turn_writes_no_turn(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        session = host.sessions.get(cid)
        # A helper's question is open after the turn ended; then the account goes.
        asking = asyncio.create_task(session._approval("Bash", {"command": "ls"}, None))
        await until(lambda: session.pending)

        await host.sessions.drop(cid)
        await asyncio.gather(asking, return_exceptions=True)

        assert host.db.get_chat(cid)["status"] == "idle"
        assert ends(host, cid) == []
    asyncio.run(go())


def test_a_send_that_waited_through_a_drop_runs_on_the_live_session(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        provider = rig[1][cid] = InterruptibleProvider()
        gate = asyncio.Event()
        provider.gates = [gate]
        entered, release = asyncio.Event(), asyncio.Event()

        async def route(*_):
            entered.set()
            await release.wait()
        host._route_first = route
        old = host.sessions.get(cid)
        sending = asyncio.create_task(send(host, cid, "First", "m0"))
        await entered.wait()
        await host.sessions.drop(cid)       # the account goes while the send waits
        release.set()
        await sending

        live = host.sessions.peek(cid)
        assert live is not None and live is not old and live.is_busy()
        gate.set()
        await live.running
        assert host.db.get_chat(cid)["status"] == "idle"
    asyncio.run(go())


def test_a_cancelled_close_still_closes_the_cli(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        provider = rig[1][cid] = InterruptibleProvider()
        provider.gates = [asyncio.Event()]
        provider.interrupt = lambda: asyncio.sleep(0)
        closed = []

        async def close():
            closed.append(True)
        provider.close = close
        await send(host, cid, "Long job", "m0")
        await until(lambda: len(provider.calls) == 1)

        dropping = asyncio.create_task(host.sessions.drop(cid))
        await asyncio.sleep(0)
        dropping.cancel()
        await asyncio.gather(dropping, return_exceptions=True)

        assert closed == [True]
    asyncio.run(go())
