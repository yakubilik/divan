"""Per-message `chat.send_now`: steer when supported, else preempt current turn."""
import asyncio

import pytest

from divan.errors import Err
from divan.providers.base import TurnResult
from test_delivery_review import Provider, chat, rig, send, until  # noqa: F401


def users(events):
    return {e["seq"]: e["data"] for e in events if e["event"] == "message.user"}


class InterruptibleProvider(Provider):
    def __init__(self):
        super().__init__()
        self.interrupted = 0
        self._active_gate: asyncio.Event | None = None
        self._was_interrupted = False

    async def run(self, prompt, attachments=None):
        self.calls.append((prompt, attachments))
        self._was_interrupted = False
        if self.gates:
            gate = self.gates.pop(0)
            self._active_gate = gate
            await gate.wait()
            self._active_gate = None
        if self._was_interrupted:
            return TurnResult(None, None, {}, 1, 1, stop_reason="interrupted")
        return self.results.pop(0) if self.results else TurnResult(None, None, {}, 1, 1)

    async def interrupt(self):
        self.interrupted += 1
        self._was_interrupted = True
        if self._active_gate is not None:
            self._active_gate.set()


@pytest.mark.parametrize("steer_return", [True, "steered-receipt-id"])
def test_send_now_steers_second_queued_message_leaving_first_queued(rig, steer_return):
    async def go():
        host = rig[0]()
        cid = chat(host)
        session = host.sessions.get(cid)
        provider = rig[1][cid] = InterruptibleProvider()
        g1, g2 = asyncio.Event(), asyncio.Event()
        provider.gates = [g1, g2]

        await send(host, cid, "First turn", "m0")
        await until(lambda: len(provider.calls) == 1)

        # Queue the first waiter while steering is unavailable, then turn steering
        # on: send() still queues the second waiter behind the first to preserve FIFO.
        provider.can_steer = False
        ack1 = await send(host, cid, "First queued", "m1")
        provider.can_steer = steer_return
        ack2 = await send(host, cid, "Second queued", "m2")
        assert ack1["queued"] is True and ack2["queued"] is True

        rows = list(users(host.db.events(cid)).items())
        (_, d0), (seq1, d1), (seq2, d2) = rows
        assert [d0["queued"], d1["queued"], d2["queued"]] == [False, True, True]
        assert [s for _, _, s in session.queued] == [seq1, seq2]

        host.broadcast.reset_mock()
        res = await host.h_chat_send_now(None, {"chat_id": cid, "seq": seq2})
        assert res == {"ok": True, "steered": True}
        assert provider.steered == ["Second queued"]
        assert provider.interrupted == 0
        assert [s for _, _, s in session.queued] == [seq1]

        # Live broadcast and cold reload both clear queued on seq2 while seq1 stays queued.
        live = [c.args[0] for c in host.broadcast.call_args_list]
        assert any(
            e["event"] == "message.delivery"
            and e["data"]["deliveries"] == [{"seq": seq2, "state": "running"}]
            for e in live
        )
        reloaded = await host.h_chat_get(None, {"chat_id": cid})
        r_users = users(reloaded["events"])
        assert r_users[seq1]["queued"] is True and r_users[seq1]["delivery_state"] == "pending"
        assert r_users[seq2]["queued"] is False and r_users[seq2]["delivery_state"] == "running"

        # Finishing the running turn completes the steered message with it and then runs seq1.
        g1.set()
        await until(lambda: len(provider.calls) == 2)
        assert provider.calls[1][0] == "First queued"
        g2.set()
        await session.running

        assert [c[0] for c in provider.calls] == ["First turn", "First queued"]
        final = await host.h_chat_get(None, {"chat_id": cid})
        assert all(
            not d["queued"] and d["delivery_state"] == "done"
            for d in users(final["events"]).values()
        )

    asyncio.run(go())


@pytest.mark.parametrize("steer_raises", [False, True])
def test_send_now_without_steer_stops_turn_and_runs_selected_next_preserving_order(rig, steer_raises):
    async def go():
        host = rig[0]()
        cid = host.db.create_chat(cwd="/tmp", title="Codex chat", provider="codex")["id"]
        session = host.sessions.get(cid)
        provider = rig[1][cid] = InterruptibleProvider()
        if steer_raises:
            async def broken_steer(*_args):
                raise RuntimeError("steer unsupported")
            provider.steer = broken_steer

        g_run, g_b, g_a, g_c = [asyncio.Event() for _ in range(4)]
        provider.gates = [g_run, g_b, g_a, g_c]

        await send(host, cid, "Running turn", "m0")
        await until(lambda: len(provider.calls) == 1)

        await send(host, cid, "Queued A", "ma")
        await send(host, cid, "Queued B", "mb")
        await send(host, cid, "Queued C", "mc")
        seqs = list(users(host.db.events(cid)))
        seq0, seq_a, seq_b, seq_c = seqs
        assert [s for _, _, s in session.queued] == [seq_a, seq_b, seq_c]

        res = await host.h_chat_send_now(None, {"chat_id": cid, "seq": seq_b})
        assert res == {"ok": True, "steered": False}
        assert provider.interrupted == 1
        assert all(s != seq_b for _, _, s in session.queued)

        # Current turn was stopped; Queued B runs next while A and C remain queued in order.
        await until(lambda: len(provider.calls) == 2)
        assert provider.calls[1][0] == "Queued B"
        assert [s for _, _, s in session.queued] == [seq_a, seq_c]

        reloaded = await host.h_chat_get(None, {"chat_id": cid})
        r_users = users(reloaded["events"])
        assert [r_users[s]["queued"] for s in (seq0, seq_a, seq_b, seq_c)] == [
            False, True, False, True,
        ]

        g_b.set()
        await until(lambda: len(provider.calls) == 3)
        assert provider.calls[2][0] == "Queued A"
        assert [s for _, _, s in session.queued] == [seq_c]

        g_a.set()
        await until(lambda: len(provider.calls) == 4)
        assert provider.calls[3][0] == "Queued C"

        g_c.set()
        await session.running
        assert [c[0] for c in provider.calls] == [
            "Running turn", "Queued B", "Queued A", "Queued C",
        ]
        final = await host.h_chat_get(None, {"chat_id": cid})
        assert all(
            not d["queued"] and d["delivery_state"] == "done"
            for d in users(final["events"]).values()
        )

    asyncio.run(go())


def test_send_now_for_non_queued_or_unknown_seq_errors_without_side_effects(rig):
    async def go():
        host = rig[0]()
        with pytest.raises(Err) as missing_chat:
            await host.h_chat_send_now(None, {"chat_id": "missing", "seq": 1})
        assert missing_chat.value.code == "no_chat"

        cid = chat(host)
        session = host.sessions.get(cid)
        provider = rig[1][cid] = InterruptibleProvider()
        g1, g2 = asyncio.Event(), asyncio.Event()
        provider.gates = [g1, g2]

        # Idle completed turn: send_now on already-run seq fails cleanly.
        g_idle = asyncio.Event()
        g_idle.set()
        provider.gates = [g_idle, g1, g2]
        await send(host, cid, "Completed turn", "done-msg")
        await session.running
        done_seq = next(iter(users(host.db.events(cid))))

        # Evict in-memory session as well to verify cold lookup changes nothing.
        host.sessions.sessions.pop(cid, None)
        before_cold = host.db.events(cid)
        with pytest.raises(Err) as err_cold:
            await host.h_chat_send_now(None, {"chat_id": cid, "seq": done_seq})
        assert err_cold.value.code == "not_queued"
        assert host.sessions.peek(cid) is None
        assert host.db.events(cid) == before_cold

        # Busy turn with one queued message: running seq, done seq, unknown seq and bad seq all fail.
        session = host.sessions.get(cid)
        rig[1][cid] = provider
        await send(host, cid, "Active turn", "active-msg")
        await until(lambda: len(provider.calls) == 2)
        await send(host, cid, "Still waiting", "wait-msg")
        all_seqs = list(users(host.db.events(cid)))
        _, active_seq, queued_seq = all_seqs

        before_events = host.db.events(cid)
        host.broadcast.reset_mock()
        for bad_seq in (done_seq, active_seq, 99999, 0, -5, "nope", True, None):
            with pytest.raises(Err) as exc:
                await host.h_chat_send_now(None, {"chat_id": cid, "seq": bad_seq})
            assert exc.value.code == "not_queued"

        assert [s for _, _, s in session.queued] == [queued_seq]
        assert provider.interrupted == 0
        assert provider.steered == []
        assert host.broadcast.call_count == 0
        assert host.db.events(cid) == before_events

        # Once sent now, a second send_now for the same seq fails and changes nothing.
        provider.can_steer = True
        await host.h_chat_send_now(None, {"chat_id": cid, "seq": queued_seq})
        after_first = host.db.events(cid)
        with pytest.raises(Err) as repeat:
            await host.h_chat_send_now(None, {"chat_id": cid, "seq": queued_seq})
        assert repeat.value.code == "not_queued"
        assert provider.steered == ["Still waiting"]
        assert host.db.events(cid) == after_first

        g1.set()
        g2.set()
        await session.running

    asyncio.run(go())


def test_stop_still_clears_entire_queue(rig):
    async def go():
        host = rig[0]()
        cid = chat(host)
        session = host.sessions.get(cid)
        provider = rig[1][cid] = InterruptibleProvider()
        # Hold the running turn even across provider.interrupt() briefly to verify Stop
        # clears both ordinary queued items and any pending _send_now handoff.
        hold = asyncio.Event()
        provider.gates = [hold]
        provider.interrupt = Provider.interrupt.__get__(provider, InterruptibleProvider)

        await send(host, cid, "Running", "m0")
        await until(lambda: len(provider.calls) == 1)
        await send(host, cid, "Waiter 1", "m1")
        await send(host, cid, "Waiter 2", "m2")
        seqs = list(users(host.db.events(cid)))
        _, s1, s2 = seqs

        await host.h_chat_send_now(None, {"chat_id": cid, "seq": s2})
        assert len(session._send_now) == 1 and len(session.queued) == 1

        await host.h_chat_interrupt(None, {"chat_id": cid})
        assert session.queued == [] and session._send_now == []
        hold.set()
        await session.running

        assert [c[0] for c in provider.calls] == ["Running"]
        reloaded = await host.h_chat_get(None, {"chat_id": cid})
        assert all(not d["queued"] for d in users(reloaded["events"]).values())

    asyncio.run(go())
