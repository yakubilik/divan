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


def _world(tmp_path):
    now = [1_700_000_000.0]
    db = DB(tmp_path / "db.sqlite")
    db.residents.put_resident("user:ops", home_chat_id="home-1", cwd=str(tmp_path), settle_at=now[0])
    host = TimingHost()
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
