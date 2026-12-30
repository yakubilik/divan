"""A routine's own limit for one run: the wait it gets, what is refused, the CLI, older databases."""
from __future__ import annotations

import asyncio
import sqlite3
import sys

import pytest

from divan import __main__ as cli, residents, server
from divan.config import Config
from divan.db import DB


class TimingHost(residents.Host):
    def __init__(self) -> None:
        self.waits: list[float] = []

    async def start(self, resident, routine, prompt, opened) -> str:
        opened("chat-1")
        return "chat-1"

    async def wait(self, chat_id, timeout) -> residents.Outcome:
        self.waits.append(timeout)
        return residents.Outcome(text=residents.SILENT_MARKER)

    async def deliver(self, resident, routine, run, text, status) -> None:
        pass


class HoldingHost(TimingHost):
    """Each run stays in flight until the test lets its chat go."""

    def __init__(self) -> None:
        super().__init__()
        self.gates: dict[str, asyncio.Event] = {}
        #: When set to an event: runs end with news, and its delivery waits for the event.
        self.posting: asyncio.Event | None = None

    def gate(self, chat_id: str) -> asyncio.Event:
        return self.gates.setdefault(chat_id, asyncio.Event())

    async def start(self, resident, routine, prompt, opened) -> str:
        chat_id = f"chat-{routine['id']}"
        opened(chat_id)
        return chat_id

    async def wait(self, chat_id, timeout) -> residents.Outcome:
        self.waits.append(timeout)
        await self.gate(chat_id).wait()
        return residents.Outcome(text="News." if self.posting else residents.SILENT_MARKER)

    async def deliver(self, resident, routine, run, text, status) -> None:
        if self.posting:
            await self.posting.wait()


def _world(tmp_path, host=None):
    now = [1_700_000_000.0]
    db = DB(tmp_path / "db.sqlite")
    db.residents.put_resident("user:ops", home_chat_id="home-1", cwd=str(tmp_path), settle_at=now[0])
    host = host or TimingHost()
    sched = residents.Scheduler(db.residents, host, clock=lambda: now[0], settles=False)
    return db, host, sched, now


async def _fire_next(db: DB, sched: residents.Scheduler, rid: str, now: list[float]) -> None:
    now[0] = float(db.residents.routine(rid)["next_run_at"]) + 1.0
    assert len(sched.tick()) == 1
    for task in list(sched.tasks.values()):
        await task


def test_a_run_waits_its_routines_own_limit_and_the_default_without_one(tmp_path):
    db, host, sched, now = _world(tmp_path)
    r = sched.add("user:ops", "Weekly", "Run the whole suite.", "every 10m", max_minutes=240)
    asyncio.run(_fire_next(db, sched, r["id"], now))
    assert host.waits == [240 * 60]

    sched.update(r["id"], max_minutes=0)
    asyncio.run(_fire_next(db, sched, r["id"], now))
    assert host.waits[-1] == residents.RUN_TIMEOUT_S


@pytest.mark.parametrize("bad", [-5, residents.MAX_RUN_MINUTES + 1, "soon", 1.5, True, "9" * 5000])
def test_a_limit_that_is_not_whole_minutes_in_range_is_refused(tmp_path, bad):
    db, _, sched, _ = _world(tmp_path)
    with pytest.raises(residents.ResidentError):
        sched.add("user:ops", "Weekly", "Run the whole suite.", "every 10m", max_minutes=bad)
    r = sched.add("user:ops", "Weekly", "Run the whole suite.", "every 10m", max_minutes=90)
    with pytest.raises(residents.ResidentError):
        sched.update(r["id"], max_minutes=bad)
    assert db.residents.routine(r["id"])["max_minutes"] == 90


def test_runs_with_a_longer_limit_leave_a_place_for_the_others(tmp_path):
    db, host, sched, now = _world(tmp_path, HoldingHost())
    store = db.residents

    async def run():
        long = [sched.add("user:ops", f"Long {i}", "Takes hours.", "every 10m", max_minutes=120)["id"]
                for i in range(residents.MAX_PARALLEL)]
        short = sched.add("user:ops", "Short", "Takes minutes.", "every 10m")["id"]
        now[0] += 601.0
        assert len(sched.tick()) == residents.MAX_PARALLEL
        going = {x["routine_id"] for x in store.running()}
        # The last long one stood aside and the ordinary one behind it took the place.
        assert short in going and len(going & set(long)) == residents.MAX_PARALLEL - 1
        (waiting,) = set(long) - going
        assert store.routine(waiting)["next_run_at"] <= now[0] and store.runs(waiting) == []

        # The ordinary run ends: a place is free, and still not for a third long run.
        (short_run,) = [x["id"] for x in store.running() if x["routine_id"] == short]
        host.gate(f"chat-{short}").set()
        await sched.tasks[short_run]
        assert sched.tick() == []
        with pytest.raises(residents.ResidentError) as refused:
            sched.run_now(waiting)
        assert refused.value.code == "busy" and "longer limit" in str(refused.value)

        # A long run ends: now it starts.
        first = sorted(going & set(long))[0]
        (long_run,) = [x["id"] for x in store.running() if x["routine_id"] == first]
        host.gate(f"chat-{first}").set()
        await sched.tasks[long_run]
        (later,) = sched.tick()
        assert store.runs(waiting)[0]["id"] == later
        assert {x["routine_id"] for x in store.running()} == set(long) - {first}

        for rid in long:
            host.gate(f"chat-{rid}").set()
        await asyncio.gather(*sched.tasks.values())
        assert host.waits.count(120 * 60) == residents.MAX_PARALLEL
        await sched.close()

    asyncio.run(run())


def test_a_long_run_holds_its_place_whatever_becomes_of_its_routine(tmp_path):
    db, host, sched, now = _world(tmp_path, HoldingHost())
    store = db.residents

    async def run():
        a, b = (sched.add("user:ops", f"Long {i}", "Takes hours.", "every 10m", max_minutes=120)["id"]
                for i in "ab")
        now[0] += 601.0
        assert len(sched.tick()) == 2
        # Neither run is any shorter for it: each keeps the limit it started with.
        sched.update(a, max_minutes=0)
        sched.remove(b)
        c = sched.add("user:ops", "Long c", "Takes hours.", "every 10m", max_minutes=120)["id"]
        short = sched.add("user:ops", "Short", "Takes minutes.", "every 10m")["id"]
        now[0] += 601.0
        sched.tick()
        going = {x["routine_id"] for x in store.running()}
        assert c not in going and short in going

        for rid in (a, b, c, short):
            host.gate(f"chat-{rid}").set()
        await asyncio.gather(*sched.tasks.values())
        await sched.close()

    asyncio.run(run())


def test_a_long_run_holds_its_place_until_its_report_is_delivered(tmp_path):
    db, host, sched, now = _world(tmp_path, HoldingHost())
    store = db.residents

    async def run():
        host.posting = asyncio.Event()
        a, b, c = (sched.add("user:ops", f"Long {i}", "Takes hours.", "every 30m", kind="task",
                             max_minutes=120)["id"] for i in "abc")
        now[0] += 1801.0
        started = sched.tick()
        going = {x["routine_id"] for x in store.running()}
        assert len(started) == 2
        (waiting,) = {a, b, c} - going
        first = sorted(going)[0]
        host.gate(f"chat-{first}").set()
        for _ in range(200):
            if all(x["routine_id"] != first for x in store.running()):
                break
            await asyncio.sleep(0)
        # Its report is on its way and its task is not over: the place is still its own.
        assert store.runs(first)[0]["status"] == "reported" and len(sched.tasks) == 2
        assert sched.tick() == [] and store.runs(waiting) == []

        host.posting.set()
        await sched.tasks[started[0] if store.run(started[0])["routine_id"] == first else started[1]]
        (later,) = sched.tick()
        assert store.run(later)["routine_id"] == waiting
        for rid in (a, b, c):
            host.gate(f"chat-{rid}").set()
        await asyncio.gather(*sched.tasks.values())
        await sched.close()

    asyncio.run(run())


def test_a_long_routine_that_waited_past_its_grace_says_what_it_waited_for(tmp_path):
    db, host, sched, now = _world(tmp_path, HoldingHost())
    store = db.residents

    async def run():
        a, b, c = (sched.add("user:ops", f"Long {i}", "Takes hours.", "every 30m", max_minutes=120)["id"]
                   for i in "abc")
        now[0] += 1801.0
        assert len(sched.tick()) == 2
        (waiting,) = {a, b, c} - {x["routine_id"] for x in store.running()}
        now[0] += 1000.0                    # past the grace of a half-hourly routine
        sched.tick()
        skipped = store.runs(waiting)[0]
        assert skipped["status"] == "skipped" and "longer limit" in skipped["note"]

        # Late with no tick in between (the computer slept): nothing passed this one over.
        d = sched.add("user:ops", "Long d", "Takes hours.", "every 30m", max_minutes=120)["id"]
        now[0] += 1801.0 + 1000.0
        sched.tick()
        missed = store.runs(d)[0]
        assert missed["status"] == "skipped" and "asleep" in missed["note"]
        for rid in (a, b, c):
            host.gate(f"chat-{rid}").set()
        await asyncio.gather(*sched.tasks.values())
        await sched.close()

    asyncio.run(run())


def test_an_agent_settling_in_keeps_the_usual_limit(tmp_path):
    db, _, sched, _ = _world(tmp_path)
    with pytest.raises(residents.ResidentError) as refused:
        sched.add("user:ops", "Own", "Look at the queue.", "daily 09:00", created_by="self", max_minutes=600)
    assert refused.value.code == "settling" and db.residents.routines("user:ops") == []
    assert sched.add("user:ops", "Own", "Look at the queue.", "daily 09:00", created_by="self")["max_minutes"] is None


def test_cli_sets_shows_keeps_and_clears_the_limit(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(server, "DB_PATH", tmp_path / "db.sqlite")
    monkeypatch.setattr(server.Server, "_load_accounts", lambda self: None)
    srv = server.Server(Config())
    srv.residents.host = TimingHost()
    srv.residents.settles = False
    try:
        srv.db.residents.put_resident("user:ops", home_chat_id="home-1", cwd=str(tmp_path), settle_at=1.0)
        handlers = {"routine.add": srv.h_routine_add, "routine.update": srv.h_routine_update}

        async def fake_protocol(cfg, typ, data):
            return await handlers[typ](None, data)

        monkeypatch.setattr(cli, "_protocol", fake_protocol)
        monkeypatch.setattr(cli.Config, "load", classmethod(lambda cls: None))
        monkeypatch.delenv("DIVAN_CHAT_ID", raising=False)

        def invoke(*argv: str) -> str:
            monkeypatch.setattr(sys, "argv", ["divan", *argv])
            cli.main()
            return capsys.readouterr().out

        out = invoke("routine", "add", "--agent", "user:ops", "--title", "Weekly",
                     "--schedule", "daily 04:00", "--max-minutes", "240", "Run the whole suite.")
        r = srv.db.residents.routines("user:ops")[0]
        assert r["max_minutes"] == 240
        assert residents.routine_public(r)["max_minutes"] == 240
        assert "up to 240 min" in out

        # An edit that does not name the limit leaves it as it was.
        assert "up to 240 min" in invoke("routine", "edit", r["id"], "--title", "Weekly run")
        assert srv.db.residents.routine(r["id"])["max_minutes"] == 240

        assert "up to" not in invoke("routine", "edit", r["id"], "--max-minutes", "0")
        assert srv.db.residents.routine(r["id"])["max_minutes"] is None
    finally:
        srv.db._c.close()


def test_an_older_database_gains_the_column_and_chats_are_told_the_flag(tmp_path):
    conn = sqlite3.connect(tmp_path / "legacy.sqlite")
    try:
        conn.execute(
            "CREATE TABLE routines (id TEXT PRIMARY KEY, agent_id TEXT NOT NULL, "
            "title TEXT NOT NULL, prompt TEXT NOT NULL, schedule TEXT NOT NULL)"
        )
        residents.migrate(conn)
        assert "max_minutes" in {r[1] for r in conn.execute("PRAGMA table_info(routines)")}
    finally:
        conn.close()
    told = residents.skill_line("python3")
    assert f"A run is stopped after {residents.RUN_TIMEOUT_S // 60} minutes" in told
    assert "`--max-minutes N`" in told
