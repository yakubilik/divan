"""Per-turn Claude cost increments, held-CLI baseline survival, and DB migration."""
from __future__ import annotations

import asyncio
import json
import os
import signal
import sqlite3
import stat
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from divan import held
from divan.config import Config
from divan.db import DB, SCHEMA
from divan.providers.base import ProviderConfig
from divan.providers.claude import ClaudeProvider
from divan.session import ChatSession

FAKE = Path(__file__).with_name("fake_claude.py")


@pytest.fixture()
def fake_cli(monkeypatch, tmp_path):
    FAKE.chmod(FAKE.stat().st_mode | stat.S_IXUSR)
    logf = tmp_path / "cli.jsonl"
    monkeypatch.setenv("DIVAN_CLAUDE_CLI", str(FAKE))
    monkeypatch.setenv("CLAUDE_AGENT_SDK_SKIP_VERSION_CHECK", "1")
    monkeypatch.setenv("FAKE_LOG", str(logf))
    yield logf
    held.clear_detaching()


def _make_session(db: DB, chat: dict, cwd: Path) -> ChatSession:
    cfg = Config(allowed_roots=[str(cwd)])
    session = ChatSession(chat, db, cfg, AsyncMock(), AsyncMock())
    for name in ("_recap_now", "_rename_if_due", "_review_if_due", "_note_skills"):
        setattr(session, name, Mock())
    return session


def _turn_dones(db: DB, chat_id: str) -> list[dict]:
    return [e["data"] for e in db.events(chat_id) if e["event"] == "turn.done"]


def _cli_pids(logf: Path) -> set[int]:
    return {
        json.loads(line)["pid"]
        for line in logf.read_text().splitlines()
        if line.strip()
    }


def test_three_turns_of_one_cli_process_emit_increments_and_raw_totals(fake_cli, tmp_path):
    db = DB(tmp_path / "db.sqlite")
    work = tmp_path / "work"
    work.mkdir()
    chat = db.create_chat(cwd=str(work), provider="claude", model="opus", perm_mode="bypass")
    cid = chat["id"]
    session = _make_session(db, chat, work)

    async def go():
        try:
            for idx, running_total in enumerate((1.0, 1.5, 2.25), 1):
                await session.send(f"FAST turn {idx} COST={running_total}", [], client_id=f"t-{idx}")
                await asyncio.wait_for(session.running, 30)
        finally:
            await session.close()
            await held.stop(cid)

    try:
        asyncio.run(go())
        assert len(_cli_pids(fake_cli)) == 1
        dones = _turn_dones(db, cid)
        assert [d["cost_usd"] for d in dones] == [1.0, 0.5, 0.75]
        assert [d["cost_total_usd"] for d in dones] == [1.0, 1.5, 2.25]
        assert db.get_chat(cid)["total_cost_usd"] == 2.25
    finally:
        db._c.close()


def test_fresh_cli_after_idle_close_continues_from_stored_total(fake_cli, tmp_path):
    """The real CLI restores a resumed session's running total; an account switch starts it over."""
    db = DB(tmp_path / "db.sqlite")
    work = tmp_path / "work"
    work.mkdir()
    chat = db.create_chat(cwd=str(work), provider="claude", model="opus", perm_mode="bypass")
    cid = chat["id"]

    async def turn(text: str, client_id: str):
        # A new session each time, as after the idle reaper closed the chat's CLI.
        session = _make_session(db, db.get_chat(cid), work)
        try:
            await session.send(text, [], client_id=client_id)
            await asyncio.wait_for(session.running, 30)
        finally:
            await session.close()
            await held.stop(cid)

    async def go():
        await turn("FAST turn 1 COST=2.25", "f-1")
        await turn("FAST turn 2 COST=3.0", "f-2")
        db.append_event(cid, "account.switched", {"from": "a1", "to": "a2", "reason": "limit"})
        await turn("FAST turn 3 COST=0.5", "f-3")
        # A chat sent to a new session (a manual account change, a sign-in
        # again) has nothing to resume: its CLI starts from zero too.
        db.update_chat(cid, provider_session_id=None)
        await turn("FAST turn 4 COST=0.9", "f-4")

    try:
        asyncio.run(go())
        dones = _turn_dones(db, cid)
        assert [d["cost_usd"] for d in dones] == pytest.approx([2.25, 0.75, 0.5, 0.9])
        assert db.get_chat(cid)["total_cost_usd"] == pytest.approx(4.4)
    finally:
        db._c.close()


@pytest.mark.skipif(not held.enabled(), reason="held CLIs are unix-only")
def test_replaced_cli_process_counts_from_zero(fake_cli, tmp_path):
    db = DB(tmp_path / "db.sqlite")
    work = tmp_path / "work"
    work.mkdir()
    chat = db.create_chat(cwd=str(work), provider="claude", model="opus", perm_mode="bypass")
    cid = chat["id"]
    session = _make_session(db, chat, work)

    async def go():
        try:
            for idx, running_total in enumerate((1.0, 1.5, 2.25), 1):
                await session.send(f"FAST turn {idx} COST={running_total}", [], client_id=f"r-{idx}")
                await asyncio.wait_for(session.running, 30)

            first_pid = (held.read_state(cid) or {}).get("cli_pid")
            assert first_pid

            # Kill the underlying CLI process while idle so the next turn starts a new process
            # whose running total drops from 2.25 to 0.4.
            os.kill(first_pid, signal.SIGKILL)
            for _ in range(100):
                if session.provider._reader is not None and session.provider._reader.done():
                    break
                await asyncio.sleep(0.05)

            await session.send("FAST turn 4 COST=0.4", [], client_id="r-4")
            await asyncio.wait_for(session.running, 30)
            second_pid = (held.read_state(cid) or {}).get("cli_pid")
            assert second_pid and second_pid != first_pid

            # A fresh process that resumes the session carries its running total on
            # (0.4 -> 1.2), as the real CLI does: only the 0.8 is new.
            await session.provider.close()
            await session.send("FAST turn 5 COST=1.2", [], client_id="r-5")
            await asyncio.wait_for(session.running, 30)
        finally:
            await session.close()
            await held.stop(cid)

    try:
        asyncio.run(go())
        dones = _turn_dones(db, cid)
        assert [d["cost_usd"] for d in dones] == pytest.approx([1.0, 0.5, 0.75, 0.4, 0.8])
        assert [d["cost_total_usd"] for d in dones] == [1.0, 1.5, 2.25, 0.4, 1.2]
        assert db.get_chat(cid)["total_cost_usd"] == pytest.approx(2.25 + 0.4 + 0.8)
    finally:
        db._c.close()


def test_drop_in_running_total_without_disconnect_resets_baseline(tmp_path):
    """Even within one stream object, a running total lower than baseline means a new process."""
    cfg = ProviderConfig(model="opus", effort=None, perm_mode="bypass", cwd=str(tmp_path), session_id=None)
    provider = ClaudeProvider(cfg, AsyncMock(), AsyncMock())
    assert provider._turn_cost(2.25) == (2.25, 2.25)
    assert provider._turn_cost(0.4) == (0.4, 0.4)


@pytest.mark.skipif(not held.enabled(), reason="held CLIs are unix-only")
def test_held_cli_restart_preserves_baseline_for_new_provider(fake_cli, tmp_path):
    db_path = tmp_path / "db.sqlite"
    work = tmp_path / "work"
    work.mkdir()

    db1 = DB(db_path)
    chat = db1.create_chat(cwd=str(work), provider="claude", model="opus", perm_mode="bypass")
    cid = chat["id"]
    s1 = _make_session(db1, chat, work)

    async def before_restart():
        await s1.send("FAST turn 1 COST=2.25", [], client_id="h-1")
        await asyncio.wait_for(s1.running, 30)
        cli_pid = (held.read_state(cid) or {}).get("cli_pid")
        held.mark_detaching()
        await s1.detach()
        held.clear_detaching()
        return cli_pid

    first_pid = asyncio.run(before_restart())
    assert first_pid
    assert db1.get_chat(cid)["total_cost_usd"] == 2.25
    db1._c.close()

    db2 = DB(db_path)
    s2 = _make_session(db2, db2.get_chat(cid), work)

    async def after_restart():
        try:
            in_turn = await s2.attach(held.read_state(cid))
            assert not in_turn
            await s2.send("FAST turn 2 COST=3.0", [], client_id="h-2")
            await asyncio.wait_for(s2.running, 30)
            return (held.read_state(cid) or {}).get("cli_pid")
        finally:
            await s2.close()
            await held.stop(cid)

    try:
        second_pid = asyncio.run(after_restart())
        assert second_pid == first_pid
        assert len(_cli_pids(fake_cli)) == 1
        dones = _turn_dones(db2, cid)
        assert [d["cost_usd"] for d in dones] == [2.25, 0.75]
        assert [d["cost_total_usd"] for d in dones] == [2.25, 3.0]
        assert db2.get_chat(cid)["total_cost_usd"] == 3.0
    finally:
        db2._c.close()


@pytest.mark.skipif(not held.enabled(), reason="held CLIs are unix-only")
def test_held_cli_mid_turn_restart_preserves_baseline_standalone(fake_cli, tmp_path):
    """A standalone ClaudeProvider attaching mid-turn to a CLI that already reported 2.25 counts 0.75 for 3.0."""
    work = tmp_path / "work"
    work.mkdir()
    cid = "held-cost-midturn"

    def build() -> ClaudeProvider:
        pc = ProviderConfig(
            model="opus", effort=None, perm_mode="bypass", cwd=str(work), session_id=None, chat_id=cid,
        )
        return ClaudeProvider(pc, AsyncMock(), AsyncMock(return_value="allow"))

    async def go():
        p1 = build()
        p2 = None
        try:
            r1 = await asyncio.wait_for(p1.run("FAST turn 1 COST=2.25"), 30)
            assert (r1.cost_usd, r1.cost_total_usd) == (2.25, 2.25)

            p1._turn_active = True
            await p1._ensure_client()
            await p1._client.query("SLOW COST=3.0")
            await asyncio.sleep(1.5)
            held.mark_detaching()
            await p1.close()
            held.clear_detaching()

            p2 = build()
            await p2.attach(True)
            r2 = await asyncio.wait_for(p2.run_continuation(), 30)
            assert not r2.is_error, r2.error
            assert r2.cost_usd == 0.75
            assert r2.cost_total_usd == 3.0
        finally:
            if p2 is not None:
                await p2.close()
            await p1.close()
            await held.stop(cid)

    asyncio.run(go())


def test_turn_costs_migration_rewrites_once_and_preserves_uncosted_events(tmp_path):
    db_path = tmp_path / "legacy.sqlite"
    cid = "e21a95bf9816"
    other = "codexchat0001"
    originals = [3.729, 3.885, 4.642, 6.188, 6.741]

    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(SCHEMA)
        conn.execute(
            "INSERT INTO chats (id, title, provider, model, perm_mode, cwd, status, total_cost_usd, created_at, updated_at) "
            "VALUES (?, 'Claude chat', 'claude', 'opus', 'bypass', ?, 'idle', ?, 100.0, 200.0)",
            (cid, str(tmp_path), 25.19),
        )
        conn.execute(
            "INSERT INTO chats (id, title, provider, model, perm_mode, cwd, status, total_cost_usd, created_at, updated_at) "
            "VALUES (?, 'Codex chat', 'codex', 'gpt-5', 'bypass', ?, 'idle', 0.0, 100.0, 200.0)",
            (other, str(tmp_path)),
        )
        ts = 1000.0
        for val in originals:
            ts += 1.0
            conn.execute(
                "INSERT INTO events (chat_id, type, payload, ts) VALUES (?, 'turn.done', ?, ?)",
                (cid, json.dumps({"cost_usd": val, "duration_ms": 100, "num_turns": 1, "stop_reason": "end_turn"}), ts),
            )
        uncosted_payload = json.dumps({"cost_usd": None, "duration_ms": 50, "num_turns": 1, "stop_reason": "interrupted"})
        conn.execute(
            "INSERT INTO events (chat_id, type, payload, ts) VALUES (?, 'turn.done', ?, ?)",
            (cid, uncosted_payload, ts + 1.0),
        )
        codex_payload = json.dumps({"cost_usd": None, "duration_ms": 80, "num_turns": 1, "stop_reason": "end_turn"})
        conn.execute(
            "INSERT INTO events (chat_id, type, payload, ts) VALUES (?, 'turn.done', ?, ?)",
            (other, codex_payload, ts + 2.0),
        )
        conn.commit()
    finally:
        conn.close()

    db1 = DB(db_path)
    try:
        events1 = [e["data"] for e in db1.events(cid) if e["event"] == "turn.done"]
        priced = events1[:5]
        uncosted = events1[5]

        assert [d["cost_total_usd"] for d in priced] == originals
        increments = [d["cost_usd"] for d in priced]
        assert increments == pytest.approx([3.729, 0.156, 0.757, 1.546, 0.553])
        assert sum(increments) == pytest.approx(6.741)
        assert db1.get_chat(cid)["total_cost_usd"] == pytest.approx(6.741)
        assert db1.get_chat(cid)["updated_at"] == 200.0

        # Events with no cost stay untouched (no cost_total_usd added).
        assert uncosted == {"cost_usd": None, "duration_ms": 50, "num_turns": 1, "stop_reason": "interrupted"}
        assert "cost_total_usd" not in uncosted
        other_done = [e["data"] for e in db1.events(other) if e["event"] == "turn.done"]
        assert other_done == [{"cost_usd": None, "duration_ms": 80, "num_turns": 1, "stop_reason": "end_turn"}]
        assert db1.get_chat(other)["total_cost_usd"] == 0.0

        snapshot_events = [(r["seq"], r["payload"]) for r in db1._all("SELECT seq, payload FROM events ORDER BY seq")]
        snapshot_chats = [(r["id"], r["total_cost_usd"], r["updated_at"])
                          for r in db1._all("SELECT id, total_cost_usd, updated_at FROM chats ORDER BY id")]
    finally:
        db1._c.close()

    # Starting the daemon's database a second time changes nothing.
    db2 = DB(db_path)
    try:
        events2 = [(r["seq"], r["payload"]) for r in db2._all("SELECT seq, payload FROM events ORDER BY seq")]
        chats2 = [(r["id"], r["total_cost_usd"], r["updated_at"])
                  for r in db2._all("SELECT id, total_cost_usd, updated_at FROM chats ORDER BY id")]
        assert events2 == snapshot_events
        assert chats2 == snapshot_chats
    finally:
        db2._c.close()


def test_turn_costs_migration_handles_process_reset_drop(tmp_path):
    db_path = tmp_path / "drop.sqlite"
    cid = "chatdrop0001"
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(SCHEMA)
        conn.execute(
            "INSERT INTO chats (id, title, provider, model, perm_mode, cwd, status, total_cost_usd, created_at, updated_at) "
            "VALUES (?, 'Drop chat', 'claude', 'opus', 'bypass', ?, 'idle', 99.0, 1.0, 2.0)",
            (cid, str(tmp_path)),
        )
        for idx, val in enumerate((1.0, 2.25, 0.4, 1.0), 1):
            conn.execute(
                "INSERT INTO events (chat_id, type, payload, ts) VALUES (?, 'turn.done', ?, ?)",
                (cid, json.dumps({"cost_usd": val}), float(idx)),
            )
        conn.commit()
    finally:
        conn.close()

    db = DB(db_path)
    try:
        dones = _turn_dones(db, cid)
        assert [d["cost_usd"] for d in dones] == [1.0, 1.25, 0.4, 0.6]
        assert [d["cost_total_usd"] for d in dones] == [1.0, 2.25, 0.4, 1.0]
        assert db.get_chat(cid)["total_cost_usd"] == pytest.approx(3.25)
    finally:
        db._c.close()


def test_handover_and_db_fallback_attach_add_only_increments(tmp_path, monkeypatch):
    """Handover mid-turn and DB-backed attach fallback both count only the increment."""
    from claude_agent_sdk.types import AssistantMessage, ResultMessage, TextBlock

    class ScriptedClient:
        def __init__(self, costs: list[float], hold_second: bool = False):
            self.costs = list(costs)
            self.hold_second = hold_second
            self.calls = 0
            self.started = asyncio.Event()
            self.release = asyncio.Event()
            self.frames: asyncio.Queue = asyncio.Queue()
            self.disconnect = AsyncMock()

        async def interrupt(self):
            self.release.set()

        async def query(self, prompt):
            if hasattr(prompt, "__aiter__"):
                async for _ in prompt:
                    pass
            self.calls += 1
            cost = self.costs.pop(0)
            if self.hold_second and self.calls == 2:
                self.started.set()
                await self.release.wait()
            self.frames.put_nowait(AssistantMessage(content=[TextBlock(text="ok")], model="opus"))
            self.frames.put_nowait(ResultMessage(
                subtype="success", duration_ms=5, duration_api_ms=5,
                is_error=False, num_turns=1, session_id="s-1", total_cost_usd=cost, usage={},
            ))

        async def receive_messages(self):
            while True:
                yield await self.frames.get()

    db_path = tmp_path / "handover.sqlite"
    db1 = DB(db_path)
    chat = db1.create_chat(cwd=str(tmp_path), provider="claude", model="opus", perm_mode="bypass", account_id="a1")
    cid = chat["id"]

    # Account a1 runs turn 1 (1.0), then turn 2 is handed over mid-turn at running total 1.4 (increment 0.4)
    # onto account a2, which finishes the turn at 2.25 (total chat spend: 1.0 + 0.4 + 2.25 = 3.65).
    clients = {"a1": ScriptedClient([1.0, 1.4], hold_second=True), "a2": ScriptedClient([2.25])}

    def wire(session: ChatSession, table: dict[str, ScriptedClient]):
        orig = session._build_provider

        def build(c):
            p = orig(c)
            p._connect = AsyncMock(return_value=table[c["account_id"]])
            return p

        session._build_provider = build

    s1 = _make_session(db1, chat, tmp_path)
    s1.resolve_account = lambda c: (None, {})
    wire(s1, clients)

    async def phase1():
        await s1.send("first", [], client_id="c-1")
        await asyncio.wait_for(s1.running, 5)
        await s1.send("second", [], client_id="c-2")
        await asyncio.wait_for(clients["a1"].started.wait(), 5)
        assert await s1.handover("a2")
        await asyncio.wait_for(s1.running, 5)
        await s1.close()

    asyncio.run(phase1())
    assert db1.get_chat(cid)["total_cost_usd"] == pytest.approx(3.65)
    db1._c.close()

    # Simulate attaching to a pre-upgrade holder that has no cost_baseline_usd in held state:
    # DB's last cost_total_usd (2.25 on account a2) serves as the baseline so reporting 3.0 counts 0.75.
    monkeypatch.setattr(held, "read_state", lambda key: {"in_turn": False})
    db2 = DB(db_path)
    s2 = _make_session(db2, db2.get_chat(cid), tmp_path)
    s2.resolve_account = lambda c: (None, {})
    wire(s2, {"a2": ScriptedClient([3.0])})

    async def phase2():
        await s2.attach({"in_turn": False})
        await s2.send("third", [], client_id="c-3")
        await asyncio.wait_for(s2.running, 5)
        await s2.close()

    try:
        asyncio.run(phase2())
        dones = _turn_dones(db2, cid)
        assert [d["cost_usd"] for d in dones] == [1.0, 2.25, 0.75]
        assert [d["cost_total_usd"] for d in dones] == [1.0, 2.25, 3.0]
        assert db2.get_chat(cid)["total_cost_usd"] == pytest.approx(4.4)
    finally:
        db2._c.close()

