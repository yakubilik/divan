from __future__ import annotations

import json
import os
import sqlite3
import subprocess
from pathlib import Path

from divan import tools, ustabasi
from divan.db import DB


def test_recap_chat_preserves_existing_line_times(tmp_path: Path):
    db = DB(tmp_path / "divan.db")
    chat = db.create_chat(title="Product work")
    cid = chat["id"]

    # Simulate an older row that had `done` written before `done_times` existed.
    with db._lock:
        db._c.execute("UPDATE chats SET done=?, done_times=NULL WHERE id=?", ("Built login\nAdded export", cid))
        db._c.commit()
    assert db.get_chat(cid)["done_times"] is None

    # A recap that keeps old lines and adds one new line stamps only the new line.
    updated = db.recap_chat(cid, "Ship the dashboard", ["Built login", "Added export", "Fixed filters"], now=1000.0)
    assert updated is not None
    assert updated["done"] == "Built login\nAdded export\nFixed filters"
    assert updated["done_times"] == [0.0, 0.0, 1000.0]

    # A later recap keeps 1000.0 on the unchanged line and stamps 2000.0 on a newer one.
    later = db.recap_chat(cid, "Ship the dashboard", ["Added export", "Fixed filters", "Wrote docs"], now=2000.0)
    assert later is not None
    assert later["done_times"] == [0.0, 1000.0, 2000.0]


def test_ustabasi_snapshot_carries_depends_status_before_trim(tmp_path: Path, monkeypatch):
    qdb = tmp_path / "ustabasi.db"
    conn = sqlite3.connect(qdb)
    conn.executescript(
        """
        CREATE TABLE tickets (
          id INTEGER PRIMARY KEY,
          slug TEXT NOT NULL,
          title TEXT NOT NULL,
          card TEXT NOT NULL,
          repo TEXT NOT NULL,
          branch TEXT NOT NULL DEFAULT 'topic',
          base_branch TEXT NOT NULL DEFAULT 'main',
          priority INTEGER NOT NULL DEFAULT 5,
          depends_on INTEGER,
          wake_at REAL,
          lane TEXT,
          status TEXT NOT NULL,
          stage TEXT NOT NULL DEFAULT 'worker',
          round INTEGER NOT NULL DEFAULT 1,
          created_at REAL NOT NULL,
          updated_at REAL NOT NULL,
          started_at REAL,
          finished_at REAL,
          escalation TEXT,
          ask TEXT,
          verdict TEXT,
          notes TEXT
        );
        CREATE TABLE events (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          ticket_id INTEGER NOT NULL,
          ts REAL NOT NULL,
          kind TEXT NOT NULL,
          msg TEXT NOT NULL
        );
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
        """
    )
    card = json.dumps({"goal": "Test", "done_criteria": ["ok"]})
    # #1 finished long ago; #2 was cancelled long ago; 32 newer done tickets push both out of default trim.
    conn.execute(
        "INSERT INTO tickets (id, slug, title, card, repo, status, created_at, updated_at, finished_at) "
        "VALUES (1, 'old-done', 'Old done', ?, '/workspace/p', 'done', 10, 20, 20)",
        (card,),
    )
    conn.execute(
        "INSERT INTO tickets (id, slug, title, card, repo, status, created_at, updated_at, finished_at) "
        "VALUES (2, 'old-cancelled', 'Old cancelled', ?, '/workspace/p', 'cancelled', 10, 21, 21)",
        (card,),
    )
    for tid in range(10, 42):
        conn.execute(
            "INSERT INTO tickets (id, slug, title, card, repo, status, created_at, updated_at, finished_at) "
            "VALUES (?, ?, ?, ?, '/workspace/p', 'done', 100, ?, ?)",
            (tid, f"t-{tid}", f"Done {tid}", card, 100 + tid, 100 + tid),
        )
    conn.execute(
        "INSERT INTO tickets (id, slug, title, card, repo, depends_on, status, created_at, updated_at) "
        "VALUES (100, 'ready', 'Ready after #1', ?, '/workspace/p', 1, 'queued', 300, 300)",
        (card,),
    )
    conn.execute(
        "INSERT INTO tickets (id, slug, title, card, repo, depends_on, status, created_at, updated_at) "
        "VALUES (101, 'held-cancel', 'Waits on cancelled #2', ?, '/workspace/p', 2, 'queued', 300, 300)",
        (card,),
    )
    conn.execute(
        "INSERT INTO tickets (id, slug, title, card, repo, depends_on, status, created_at, updated_at) "
        "VALUES (102, 'held-missing', 'Waits on missing #999', ?, '/workspace/p', 999, 'queued', 300, 300)",
        (card,),
    )
    conn.commit()
    conn.close()

    monkeypatch.setattr(ustabasi, "DB_PATH", qdb)
    monkeypatch.setattr(ustabasi, "HEARTBEAT", tmp_path / "heartbeat")
    snap = ustabasi.trim_closed(ustabasi.snapshot(lambda repo: "p", git=False))

    assert snap["closed_total"] == 34
    ids = {t["id"] for t in snap["tickets"]}
    assert 1 not in ids and 2 not in ids
    by_id = {t["id"]: t for t in snap["tickets"]}
    assert by_id[100]["depends_status"] == "done"
    assert by_id[101]["depends_status"] == "cancelled"
    assert by_id[102]["depends_status"] == "missing"


def test_tools_probe_remembers_broken_binary_until_changed_or_forgotten(tmp_path: Path, monkeypatch):
    bad = tmp_path / "codex"
    bad.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    bad.chmod(0o755)
    calls = 0
    real_run = subprocess.run

    def counted_run(argv, *args, **kwargs):
        nonlocal calls
        if argv and argv[0] == str(bad):
            calls += 1
        return real_run(argv, *args, **kwargs)

    monkeypatch.setattr(tools, "_cache", {})
    monkeypatch.setattr(tools, "_versions", {})
    monkeypatch.setattr(tools, "_bad", set())
    monkeypatch.setattr(tools, "_candidates", lambda _p: [str(bad)])
    monkeypatch.setattr(tools.subprocess, "run", counted_run)

    assert tools.find_cli("codex") is None
    assert calls == 1
    assert tools.find_cli("codex") is None
    assert calls == 1

    # Updating the binary on disk invalidates the cached failure automatically.
    st = bad.stat()
    bad.write_text("#!/bin/sh\necho '1.2.3'\n", encoding="utf-8")
    bad.chmod(0o755)
    os.utime(bad, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    assert tools.find_cli("codex") == str(bad)
    assert calls == 2

