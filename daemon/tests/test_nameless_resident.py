"""A resident row with no agent id (NULL or '') is refused, cleaned up and,
should one still exist, kept off the roster without breaking `resident.list`."""
from __future__ import annotations

import asyncio
import logging
import sqlite3
import threading
from types import SimpleNamespace

import pytest

from divan import residents as residentsmod, server
from divan.config import Config


@pytest.fixture
def srv(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "DB_PATH", tmp_path / "db.sqlite")
    monkeypatch.setattr(server.Server, "_load_accounts", lambda self: None)
    s = server.Server(Config())
    yield s
    s.db._c.close()


def _store(tmp_path) -> residentsmod.Store:
    conn = sqlite3.connect(str(tmp_path / "r.sqlite"), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return residentsmod.Store(conn, threading.RLock())


@pytest.mark.parametrize("bad", [None, "", "   ", "\t\n"])
def test_put_resident_refuses_a_missing_agent_id(tmp_path, bad):
    store = _store(tmp_path)
    with pytest.raises(residentsmod.ResidentError):
        store.put_resident(bad, character="avatar-5")
    n = store._c.execute("SELECT COUNT(*) FROM residents").fetchone()[0]
    assert n == 0


def test_migrate_drops_nameless_residents_and_what_hangs_off_them(tmp_path):
    path = tmp_path / "old.sqlite"
    conn = sqlite3.connect(str(path))
    conn.executescript(residentsmod.SCHEMA)
    rows = [("user:alpha", 1.0), (None, 2.0), ("", 3.0), ("  ", 4.0), ("hermes", 5.0)]
    conn.executemany("INSERT INTO residents (agent_id, created_at, updated_at) VALUES (?,?,?)",
                     [(a, t, t) for a, t in rows])
    for rid, aid in (("r-alpha", "user:alpha"), ("r-empty", ""), ("r-blank", "  "), ("r-hermes", "hermes")):
        conn.execute("INSERT INTO routines (id, agent_id, title, prompt, schedule) VALUES (?,?,?,?,?)",
                     (rid, aid, "t", "p", "every 1h"))
        conn.execute("INSERT INTO routine_runs (routine_id, agent_id, slot, status) VALUES (?,?,?,?)",
                     (rid, aid, 1.0, "ok"))
    # A run under a real agent's id but on a nameless agent's routine goes too.
    conn.execute("INSERT INTO routine_runs (routine_id, agent_id, slot, status) VALUES (?,?,?,?)",
                 ("r-empty", "user:alpha", 2.0, "ok"))
    conn.commit()

    residentsmod.migrate(conn)

    assert [r[0] for r in conn.execute("SELECT agent_id FROM residents ORDER BY created_at")] \
        == ["user:alpha", "hermes"]
    assert sorted(r[0] for r in conn.execute("SELECT id FROM routines")) == ["r-alpha", "r-hermes"]
    assert sorted(r[0] for r in conn.execute("SELECT routine_id FROM routine_runs")) \
        == ["r-alpha", "r-hermes"]
    conn.close()


def _insert_raw(srv, agent_id, t):
    srv.db._c.execute("INSERT INTO residents (agent_id, label, created_at, updated_at) VALUES (?,?,?,?)",
                      (agent_id, None, t, t))
    srv.db._c.commit()


def test_resident_list_survives_nameless_rows(srv, caplog):
    srv.db.residents.put_resident("user:alpha", label="Alpha", character="engineer")
    _insert_raw(srv, None, 10.0)
    _insert_raw(srv, "", 11.0)
    dev = SimpleNamespace(name="phone", id="dev-1")
    with caplog.at_level(logging.WARNING):
        out = asyncio.run(srv.h_resident_list(dev, {}))
    assert [r["agent_id"] for r in out["residents"]] == ["user:alpha"]
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []


def test_resident_list_survives_a_nameless_row_past_the_store(srv, caplog, monkeypatch):
    """The server's own guards, should such a row reach them anyway."""
    srv.db.residents.put_resident("user:alpha", label="Alpha", character="engineer")
    _insert_raw(srv, None, 10.0)
    _insert_raw(srv, "", 11.0)
    every = lambda: srv.db.residents._all("SELECT * FROM residents ORDER BY created_at")  # noqa: E731
    monkeypatch.setattr(srv.db.residents, "residents", every)
    assert len(every()) == 3
    dev = SimpleNamespace(name="phone", id="dev-1")
    with caplog.at_level(logging.WARNING):
        out = asyncio.run(srv.h_resident_list(dev, {}))
    assert [r["agent_id"] for r in out["residents"]] == ["user:alpha"]
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []
    assert server._agentless(None) and server._agentless("")
    assert srv._resident_row({"agent_id": None})["label"] == ""
