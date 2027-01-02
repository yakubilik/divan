"""SQLite persistence: groups, chats, events (the timeline), plan limits, and
the handful of facts that have to outlive the process.

The Divan board — projects, branches, cards, the two faces — is in the same
file and on the same connection, but its tables, its reads and its writes are
`divan.py`'s. One process needs one writer, and a board is not a chat.
"""
from __future__ import annotations

import json
import asyncio
import logging
import os
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from . import divan as divanmod
from . import residents as residentsmod
from . import lang
from .providers.base import DROPPED_NOTE, EXPIRED
from . import attachments, config, filing, secret_values, utf8

log = logging.getLogger("rac.db")

# The chat row's own text, shown in every list: a known keychain value is
# blanked in it before it is written (`secret_values`), as in an event, and
# half of a surrogate pair, which SQLite cannot write, is replaced (`utf8`).
ROW_TEXT = ("title", "last_preview")


def _scrubbed(fields: dict, keys) -> dict:
    return {k: utf8.text(secret_values.scrub(fields[k])) for k in keys if isinstance(fields.get(k), str)}


SCHEMA = """
CREATE TABLE IF NOT EXISTS groups (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, sort INTEGER DEFAULT 0, created_at REAL
);
CREATE TABLE IF NOT EXISTS chats (
  id TEXT PRIMARY KEY,
  group_id TEXT,
  title TEXT NOT NULL,
  provider TEXT NOT NULL,
  model TEXT NOT NULL,
  effort TEXT,
  perm_mode TEXT NOT NULL,
  cwd TEXT NOT NULL,
  provider_session_id TEXT,
  account_id TEXT,
  status TEXT DEFAULT 'idle',
  last_preview TEXT DEFAULT '',
  max_turns INTEGER,
  max_budget_usd REAL,
  total_cost_usd REAL DEFAULT 0,
  pinned INTEGER DEFAULT 0,
  archived INTEGER DEFAULT 0,
  handoff_note TEXT,
  created_at REAL, updated_at REAL
);
CREATE TABLE IF NOT EXISTS events (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  chat_id TEXT NOT NULL,
  type TEXT NOT NULL,
  payload TEXT NOT NULL,
  ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_chat ON events(chat_id, seq);
CREATE INDEX IF NOT EXISTS idx_events_chat_type ON events(chat_id, type, seq);
CREATE TABLE IF NOT EXISTS limits (
  account_key TEXT NOT NULL,
  window TEXT NOT NULL,
  payload TEXT NOT NULL,
  at REAL NOT NULL,
  PRIMARY KEY (account_key, window)
);
-- Small, rare, and nothing to do with chats: when this daemon last started,
-- how many times it has, what the last update did. Each of them describes a
-- process that has already ended, so none of them can be kept in memory.
CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY, value TEXT NOT NULL, at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS deliveries (
  seq INTEGER PRIMARY KEY,
  chat_id TEXT NOT NULL,
  client_id TEXT,
  state TEXT NOT NULL,
  turn_id TEXT,
  attempts INTEGER NOT NULL DEFAULT 0,
  ack TEXT,
  UNIQUE(chat_id, client_id)
);
CREATE INDEX IF NOT EXISTS idx_deliveries_pending ON deliveries(chat_id, state, seq);
"""


def _private(path: Path) -> None:
    """The database, readable and writable by this user alone whatever the
    umask: every chat's text is in it. Made 0600 before SQLite opens it, which
    gives its `-wal` and `-shm` the same mode, and a file from before is set
    to it too. Its folder, when this makes it, is 0700."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600))
    except OSError:
        pass
    for name in (path.name, path.name + "-wal", path.name + "-shm", path.name + "-journal"):
        if (path.parent / name).exists():
            config.owner_only(path.parent / name, 0o600)


# A routine's report is stored once per run however often it is delivered
# (`append_event`). This index finds the run's message among every chat's
# events without reading them all; the lookup names the same WHERE, word for
# word, which is what lets SQLite use it. A payload that is not JSON is left
# out of it rather than failing the write.
ROUTINE_REPORT = ("type='message.assistant' AND json_valid(payload)"
                  " AND json_extract(payload,'$.origin.kind')='routine'")
ROUTINE_INDEX = ("CREATE INDEX IF NOT EXISTS idx_events_routine_run"
                 " ON events(json_extract(payload,'$.origin.run_id')) WHERE " + ROUTINE_REPORT)


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def _chat_row(r: sqlite3.Row) -> dict:
    """A chat as the clients get it: `bg` and `done_times` are stored as JSON."""
    d = dict(r)
    try:
        bg = json.loads(d.get("bg") or "[]")
    except (TypeError, ValueError):
        bg = []
    d["bg"] = bg if isinstance(bg, list) else []
    raw_times = d.get("done_times")
    if raw_times is None:
        d["done_times"] = None
    else:
        try:
            parsed = json.loads(raw_times)
            d["done_times"] = [float(x) for x in parsed] if isinstance(parsed, list) else None
        except (TypeError, ValueError):
            d["done_times"] = None
    return d


class _Cursor:
    """Materialized rows from one locked SQLite statement, so no live
    `sqlite3.Cursor` (or its `__del__` reset) outlives the connection lock."""
    __slots__ = ("_rows", "_i", "lastrowid", "rowcount", "description")

    def __init__(self, rows: list, lastrowid: int | None, rowcount: int, description: Any):
        self._rows = rows
        self._i = 0
        self.lastrowid = lastrowid
        self.rowcount = rowcount
        self.description = description

    def fetchall(self) -> list:
        out = self._rows if self._i == 0 else self._rows[self._i:]
        self._rows = []
        self._i = 0
        return out

    def fetchone(self) -> Any:
        if self._i >= len(self._rows):
            return None
        row = self._rows[self._i]
        self._i += 1
        return row

    def fetchmany(self, size: int = 1) -> list:
        if size <= 0 or self._i >= len(self._rows):
            return []
        out = self._rows[self._i:self._i + size]
        self._i += len(out)
        return out

    def close(self) -> None:
        self._rows = []
        self._i = 0

    def __iter__(self):
        return self

    def __next__(self):
        row = self.fetchone()
        if row is None:
            raise StopIteration
        return row


class _LockedConn(sqlite3.Connection):
    """A `sqlite3.Connection` whose every statement, fetch, commit, rollback
    and transaction block is serialized on one re-entrant lock (`DB._lock`)."""

    def __init__(self, *args: Any, **kw: Any):
        super().__init__(*args, **kw)
        self._lock = threading.RLock()

    def execute(self, sql: str, parameters: Any = ()) -> _Cursor:  # type: ignore[override]
        with self._lock:
            cur = super().execute(sql, parameters)
            try:
                rows = cur.fetchall() if cur.description is not None else []
                return _Cursor(rows, cur.lastrowid, cur.rowcount, cur.description)
            finally:
                cur.close()

    def executemany(self, sql: str, parameters: Any) -> _Cursor:  # type: ignore[override]
        with self._lock:
            cur = super().executemany(sql, parameters)
            try:
                rows = cur.fetchall() if cur.description is not None else []
                return _Cursor(rows, cur.lastrowid, cur.rowcount, cur.description)
            finally:
                cur.close()

    def executescript(self, sql_script: str) -> _Cursor:  # type: ignore[override]
        with self._lock:
            cur = super().executescript(sql_script)
            try:
                return _Cursor([], cur.lastrowid, cur.rowcount, cur.description)
            finally:
                cur.close()

    def commit(self) -> None:
        with self._lock:
            super().commit()

    def rollback(self) -> None:
        with self._lock:
            super().rollback()

    def close(self) -> None:
        with self._lock:
            super().close()

    def __enter__(self):
        self._lock.acquire()
        try:
            super().__enter__()
        except BaseException:
            self._lock.release()
            raise
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        try:
            return super().__exit__(exc_type, exc, tb)
        finally:
            self._lock.release()


class DB:
    def __init__(self, path: Path):
        self.view_lock = asyncio.Lock()
        self._lock = threading.RLock()
        _private(path)
        self._c = sqlite3.connect(str(path), check_same_thread=False, factory=_LockedConn)
        self._lock = self._c._lock
        self._c.row_factory = sqlite3.Row
        self._c.execute("PRAGMA journal_mode=WAL")
        self._c.executescript(SCHEMA)
        try:
            self._c.execute(ROUTINE_INDEX)
        except sqlite3.Error as exc:
            # Without it a report is still stored once; finding the run reads further.
            log.warning("the index of routine reports could not be made: %s", exc)
        self._migrate()
        divanmod.migrate(self._c)
        cols = {r["name"] for r in self._all("PRAGMA table_info(chats)")}
        if "session_ids" not in cols:
            self._c.execute("ALTER TABLE chats ADD COLUMN session_ids TEXT DEFAULT '{}'")
        # Nothing can be running right after start; clear stale states from a
        # crash/restart. Which chats they were is worth keeping for a moment —
        # they are the ones whose turn died mid-sentence.
        self.held_at_start: list[str] = []
        live: set[str] = set()
        interrupted = [r["id"] for r in
                       self._all("SELECT id FROM chats WHERE status!='idle'")]
        interrupted_at_start = set(interrupted)
        # A chat whose CLI a holder kept through the restart was not
        # interrupted at all: the server takes it back (`attach_held`).
        try:
            from . import held
            if held.enabled():
                # Not one keeping a CLI that died unseen: that holder is stopped
                # and its chat resumed as interrupted (6 Dec 2026).
                live = set(held.live_keys())
                # …unless the holder is gone by the time the server looks:
                # `attach_held` plans a resume for each of these it could not reach.
                # Only one still in its turn: a turn the CLI finished meanwhile
                # must not run twice.
                self.held_at_start = [c for c in interrupted if c in live
                                      and (held.read_state(c) or {}).get("in_turn")]
                interrupted = [c for c in interrupted if c not in live]
        except Exception:
            pass
        self.live_at_start = live
        self._c.execute("UPDATE chats SET status='idle' WHERE status!='idle'")
        # Background work is a child of the CLI: it lives on only where a holder
        # kept the CLI (`ChatSession.attach` takes it back with it).
        self._c.executemany("UPDATE chats SET bg='[]' WHERE id=?", [
            (r[0],) for r in self._c.execute("SELECT id FROM chats WHERE bg IS NOT NULL AND bg!='[]'").fetchall()
            if r[0] not in live])
        self._c.commit()
        # The board, on this connection and behind this lock. Built here rather
        # than by the server so that anything holding a DB — a test, a script —
        # has the board too, and so that there is only ever one of it.
        self.divan = divanmod.Board(self._c, self._lock)
        # Resident agents, their routines and runs (`residents.py`), the same way.
        self.residents = residentsmod.Store(self._c, self._lock)
        self._file_unfiled()
        self._expire_orphan_approvals()
        self._drop_orphan_handovers()
        self._migrate_deliveries(interrupted_at_start)
        self._migrate_turn_costs()
        # What the last process was doing when it stopped, and whether this one
        # can carry on with it. Decided here, before anything else runs: the
        # answer needs the attempt count on disk, and writing that down before
        # the turn starts again is what stops a turn that kills the daemon from
        # being retried for ever.
        unfinished = [r[0] for r in self._all(
            "SELECT DISTINCT chat_id FROM deliveries WHERE state='running'")]
        interrupted = list(dict.fromkeys(interrupted + [c for c in unfinished if c not in live]))
        pending = [r[0] for r in self._all(
            "SELECT DISTINCT chat_id FROM deliveries WHERE state='pending'")]
        self.to_resume = self._plan_resumes(interrupted)
        self.to_resume += self._plan_resumes([c for c in pending if c not in interrupted], running=False)

    def _one(self, sql: str, args: Any = ()) -> sqlite3.Row | None:
        with self._lock:
            cur = self._c.execute(sql, args)
            try:
                return cur.fetchone()
            finally:
                cur.close()

    def _all(self, sql: str, args: Any = ()) -> list[sqlite3.Row]:
        with self._lock:
            cur = self._c.execute(sql, args)
            try:
                return cur.fetchall()
            finally:
                cur.close()

    # A turn is picked up again once. Twice would let a turn that stops the
    # daemon stop it on every start, and a crash loop is worse than a question
    # left unanswered.
    RESUME_TRIES = 1

    def _plan_resumes(self, chat_ids: list[str], running: bool = True) -> list[dict]:
        """For each chat whose turn died with the last process: carry on, or say so.

        `text.delta` is not durable and the answer is only written down as
        `message.assistant` once it is whole, so an interrupted turn shows up in
        the timeline as a question with silence after it. But the question is on
        disk, and the provider session it was asked in can be resumed — so the
        work can simply start again, and nobody has to be told to send anything
        twice. Only a chat this process will not pick up gets the note, and this
        is the only place it can be written: the process that would have
        reported it is the one that ended.
        """
        plans = []
        for cid in chat_ids:
            if running:
                self.close_open_tools(cid)
            msgs = self._unanswered_messages(cid) if running else self.deliveries(cid, ("pending",))
            if not msgs:
                # A self-started turn has no delivery row; keep its separate
                # retry guard while ordinary messages use their ledger attempts.
                chat = self.get_chat(cid) or {}
                end = self._last_turn_end(cid)
                if not running or not chat.get("provider_session_id") or not self._one(
                        "SELECT 1 FROM events WHERE chat_id=? AND seq>? AND type IN "
                        "('tool.use', 'message.assistant') LIMIT 1", (cid, end)):
                    self.close_interrupted_turn(cid)
                    continue
                tries = self.meta_get("resume_tries", {}) or {}
                prev = tries.get(cid) or {}
                n = int(prev.get("tries", 0)) if prev.get("seq") == -end else 0
                if n >= self.RESUME_TRIES:
                    self.close_interrupted_turn(cid, again=True)
                    continue
                tries[cid] = {"seq": -end, "tries": n + 1}
                self.meta_set("resume_tries", tries)
                plans.append({"chat_id": cid, "messages": [(self.CARRY_ON, [], None)]})
                continue
            retryable = []
            for m in msgs:
                if m["attempts"] > self.RESUME_TRIES:
                    self.delivery_state(m["seq"], "cancelled")
                    self.close_interrupted_turn(cid, again=True)
                else:
                    retryable.append(m)
            if not retryable:
                continue
            plans.append({"chat_id": cid,
                          "messages": [(m["text"], m["attachments"], m["seq"]) for m in retryable]})
        return plans

    CARRY_ON = ("Divan restarted while you were working on this, so the last tool call "
                "may not have finished. Check where things stand and carry on.")

    def _last_turn_end(self, chat_id: str) -> int:
        row = self._one(
            "SELECT MAX(seq) FROM events WHERE chat_id=? AND type IN ('turn.done', 'turn.error')",
            (chat_id,))
        return int(row[0] or 0) if row else 0

    def close_open_tools(self, chat_id: str,
                         output: str = "Stopped: the daemon restarted while this was running.") -> list[dict]:
        """End the calls the dead turn left open. Their CLI is gone, so no
        result is coming; without one a client draws the row as running for
        as long as the chat is open (27 Nov 2026: "looking at files… 39m").
        Returns the results written, for a caller that has clients to tell."""
        rows = self._all(
            "SELECT type, payload FROM events WHERE chat_id=? ORDER BY seq DESC LIMIT 400",
            (chat_id,))
        done: set = set()
        open_ids: list = []
        for r in rows:
            if r["type"] in ("turn.done", "turn.error"):
                break
            if r["type"] not in ("tool.use", "tool.result"):
                continue
            try:
                tid = json.loads(r["payload"]).get("id")
            except Exception:
                continue
            if r["type"] == "tool.result":
                done.add(tid)
            elif tid and tid not in done:
                open_ids.append(tid)
        return [self.append_event(chat_id, "tool.result", {"id": tid, "output": output, "is_error": True})
                for tid in reversed(open_ids)]

    def _unanswered_messages(self, chat_id: str) -> list[dict]:
        """Unfinished deliveries, independent of the timeline's size or ordering."""
        return self.deliveries(chat_id, ("pending", "running"))

    def deliveries(self, chat_id: str | None = None,
                   states: tuple[str, ...] = ("held",)) -> list[dict]:
        holes = ",".join("?" for _ in states)
        rows = self._all(
            f"SELECT d.*, e.payload FROM deliveries d JOIN events e ON e.seq=d.seq "
            f"WHERE d.state IN ({holes})" + (" AND d.chat_id=?" if chat_id else "") +
            " ORDER BY d.seq", (*states, *((chat_id,) if chat_id else ())))
        return [{"attachments": [], **json.loads(r["payload"]), **dict(r)} for r in rows]

    def delivery(self, chat_id: str, client_id: str) -> dict | None:
        row = self._one(
            "SELECT d.*, e.payload FROM deliveries d JOIN events e ON e.seq=d.seq "
            "WHERE d.chat_id=? AND d.client_id=?", (chat_id, client_id))
        return {"attachments": [], **json.loads(row["payload"]), **dict(row)} if row else None

    def chat_of_client(self, client_id: str) -> str | None:
        """The chat a client's message id was delivered to, whichever it is."""
        row = self._one("SELECT chat_id FROM deliveries WHERE client_id=?", (client_id,))
        return row[0] if row else None

    def finish_voice(self, chat_id: str, seq: int, text: str, files: list[dict]) -> dict | None:
        """Update history and append the change for readers past the receipt,
        in one transaction. A stopped or deleted message stays stopped."""
        with self._lock, self._c:
            row = self._one("SELECT e.payload FROM events e JOIN deliveries d ON e.seq=d.seq "
                            "WHERE e.chat_id=? AND e.seq=? AND d.state IN ('pending','held')", (chat_id, seq))
            if not row:
                return None
            change = secret_values.scrub_obj({"text": text, "attachments": files})
            self._c.execute("UPDATE events SET payload=? WHERE seq=?",
                            (utf8.dumps({**json.loads(row["payload"]), **change}), seq))
            return self.append_event(chat_id, "message.transcribed", {"seq": seq, **change})

    def first_message(self, chat_id: str) -> int | None:
        row = self._one("SELECT MIN(seq) FROM events WHERE chat_id=? AND type='message.user'", (chat_id,))
        return row[0] if row else None

    def delivery_state(self, seq: int, state: str, turn_id: str | None = None) -> dict | None:
        with self._lock, self._c:
            changed = self._c.execute("UPDATE deliveries SET state=?, turn_id=?, "
                            "attempts=attempts+CASE WHEN ?='running' THEN 1 ELSE 0 END "
                            "WHERE seq=? AND state IN ('pending', 'held', 'running')",
                            (state, turn_id, state, seq))
            if not changed.rowcount:
                return None
            row = self._one("SELECT chat_id FROM deliveries WHERE seq=?", (seq,))
            return self._delivery_event(row["chat_id"], [{"seq": seq, "state": state}]) if row else None

    def delivery_ack(self, chat_id: str, client_id: str, ack: dict) -> None:
        with self._lock, self._c:
            self._c.execute("UPDATE deliveries SET ack=? WHERE chat_id=? AND client_id=?",
                            (json.dumps(ack), chat_id, client_id))

    def delivery_turn(self, chat_id: str, previous: str | None, turn_id: str) -> None:
        """Bind the current deliveries to one concrete provider request."""
        with self._lock, self._c:
            self._c.execute("UPDATE deliveries SET turn_id=? WHERE chat_id=? "
                            "AND turn_id=? AND state='running'", (turn_id, chat_id, previous))

    def delivery_unclaimed(self, seq: int) -> dict | None:
        """A surviving holder proves this request never reached its CLI."""
        with self._lock, self._c:
            self._c.execute("UPDATE deliveries SET state='pending', turn_id=NULL, "
                            "attempts=MAX(0, attempts-1) WHERE seq=? AND state='running'", (seq,))
            row = self._one("SELECT chat_id,state FROM deliveries WHERE seq=?", (seq,))
            return self._delivery_event(row["chat_id"], [{"seq": seq, "state": row["state"]}]) if row else None

    def cancel_deliveries(self, chat_id: str,
                          states: tuple[str, ...] = ("pending", "running", "held")) -> dict | None:
        holes = ",".join("?" for _ in states)
        with self._lock, self._c:
            rows = self._all(f"SELECT seq FROM deliveries WHERE chat_id=? AND state IN ({holes}) ORDER BY seq",
                             (chat_id, *states))
            self._c.execute("UPDATE deliveries SET state='cancelled' WHERE chat_id=? "
                            f"AND state IN ({holes})", (chat_id, *states))
            return self._delivery_event(chat_id, [{"seq": r["seq"], "state": "cancelled"} for r in rows])

    def _delivery_event(self, chat_id: str, rows: list[dict]) -> dict | None:
        if not rows:
            return None
        ts = time.time()
        payload = {"deliveries": rows}
        with self._lock:
            cur = self._c.execute("INSERT INTO events(chat_id,type,payload,ts) VALUES(?,?,?,?)",
                                  (chat_id, "message.delivery", json.dumps(payload), ts))
            try:
                seq = cur.lastrowid
            finally:
                cur.close()
        return {"seq": seq, "chat_id": chat_id, "event": "message.delivery",
                "data": payload, "ts": ts}

    def _migrate_deliveries(self, interrupted: set[str]) -> None:
        """Import the old timeline/held list once, without replaying completed work."""
        if self.meta_get("deliveries_migrated"):
            return
        active, queued = {}, {}
        with self._lock, self._c:
            for r in self._c.execute("SELECT * FROM events WHERE type IN "
                                     "('message.user','turn.done','turn.error') ORDER BY seq").fetchall():
                cid, seq = r["chat_id"], r["seq"]
                if r["type"] == "message.user":
                    p = json.loads(r["payload"])
                    state = "pending" if p.get("queued") and active.get(cid) else "running"
                    self._c.execute("INSERT OR IGNORE INTO deliveries(seq,chat_id,client_id,state,attempts) "
                                    "VALUES(?,?,?,?,?)", (seq, cid, p.get("client_id"), state,
                                                         int(state == "running")))
                    if state == "pending":
                        queued.setdefault(cid, []).append(seq)
                    elif state == "running":
                        active.setdefault(cid, []).append(seq)
                else:
                    if json.loads(r["payload"]).get("stop_reason") == "interrupted":
                        active.setdefault(cid, []).extend(queued.pop(cid, []))
                    for mid in active.pop(cid, []):
                        self._c.execute("UPDATE deliveries SET state='done' WHERE seq=?", (mid,))
                    if queued.get(cid):
                        mid = queued[cid].pop(0)
                        active[cid] = [mid]
                        self._c.execute("UPDATE deliveries SET state='running', attempts=1 WHERE seq=?", (mid,))
            # Old versions did not record every cancellation. Only chats
            # left busy can have interrupted work; the held list below is
            # the explicit exception for messages accepted without a turn.
            for cid in set(active) | set(queued):
                if cid not in interrupted:
                    self._c.execute("UPDATE deliveries SET state='done' WHERE chat_id=?", (cid,))
            self._c.execute("UPDATE deliveries SET turn_id='legacy:' || chat_id "
                            "WHERE state='running' AND turn_id IS NULL")
            # A detached queue from the old version can precede a completed
            # turn. Match each entry once; identical texts are distinct sends.
            used = set()
            for m in self.meta_get("held_sends", []) or []:
                candidates = self._c.execute(
                    "SELECT d.seq,e.payload FROM deliveries d JOIN events e ON e.seq=d.seq "
                    "WHERE d.chat_id=? ORDER BY d.seq DESC", (m["chat_id"],)).fetchall()
                for r in candidates:
                    p = json.loads(r["payload"])
                    if r["seq"] not in used and p.get("text") == m["text"] and \
                            (p.get("attachments") or []) == (m.get("attachments") or []):
                        used.add(r["seq"])
                        self._c.execute("UPDATE deliveries SET state='held', attempts=0 WHERE seq=?", (r["seq"],))
                        break
            self._c.execute("DELETE FROM meta WHERE key='held_sends'")
            self._c.execute("INSERT OR REPLACE INTO meta(key,value,at) VALUES(?,?,?)",
                            ("deliveries_migrated", "true", time.time()))

    def _migrate_turn_costs(self) -> None:
        """Rewrite historical `turn.done` running totals into per-turn increments once."""
        if self.meta_get("turn_costs_migrated"):
            return
        with self._lock, self._c:
            cids = {r["id"] for r in self._c.execute("SELECT id FROM chats").fetchall()}
            cids.update(r["chat_id"] for r in self._c.execute(
                "SELECT DISTINCT chat_id FROM events WHERE type='turn.done'").fetchall())
            for cid in cids:
                prev: float | None = None
                total = 0.0
                rows = self._c.execute(
                    "SELECT seq, payload FROM events WHERE chat_id=? AND type='turn.done' ORDER BY seq",
                    (cid,),
                ).fetchall()
                for r in rows:
                    data = json.loads(r["payload"])
                    val = data.get("cost_usd")
                    if val is None or isinstance(val, bool) or not isinstance(val, (int, float)):
                        continue
                    raw = float(val)
                    inc = raw - prev if (prev is not None and raw >= prev) else raw
                    prev = raw
                    total += inc
                    data["cost_usd"] = inc
                    data["cost_total_usd"] = raw
                    self._c.execute(
                        "UPDATE events SET payload=? WHERE seq=?",
                        (utf8.dumps(data), r["seq"]),
                    )
                self._c.execute("UPDATE chats SET total_cost_usd=? WHERE id=?", (total, cid))
            self._c.execute(
                "INSERT OR REPLACE INTO meta(key,value,at) VALUES(?,?,?)",
                ("turn_costs_migrated", "true", time.time()),
            )

    def close_interrupted_turn(self, chat_id: str, again: bool = False) -> None:
        """Say in the timeline that a turn ended with the process running it."""
        self.append_event(chat_id, "turn.error", {
            "message": ("The daemon stopped again while this turn was being picked up, "
                        "so it was left alone. Send again to retry."
                        if again else
                        "The daemon stopped while this turn was running, "
                        "so it never finished. Send again to pick it up."),
            "code": "daemon_stopped",
        })

    def _expire_orphan_approvals(self) -> None:
        """Approval requests whose waiting coroutine died with the old process can never
        be answered; mark them expired so the phone stops showing Allow/Deny.

        Each one says so under the request, in words: a request that only
        greys out reads like one nobody cared about, and an Allow pressed on
        it later has to be able to say why it went nowhere (15 Oct 2026).
        """
        rows = self._all(
            "SELECT chat_id, payload FROM events WHERE type='approval.request' ORDER BY seq")
        resolved = {json.loads(r["payload"]).get("request_id") for r in self._all(
            "SELECT payload FROM events WHERE type='approval.resolved'")}
        for r in rows:
            rid = json.loads(r["payload"]).get("request_id")
            if rid and rid not in resolved:
                self.append_event(r["chat_id"], "approval.resolved", {
                    "request_id": rid, "decision": EXPIRED, "why": "restart", "note": DROPPED_NOTE})

    def _drop_orphan_handovers(self) -> None:
        """A handover (captcha.py: a captcha, a sign-in, a code) lives in the
        process that holds the browser for it. One still open when that
        process ended is over — the agent's command lost its answer with it —
        so the card is closed as `dropped` rather than left asking for hands
        nothing is waiting on."""
        closed = {json.loads(r["payload"]).get("handover_id") for r in self._all(
            "SELECT payload FROM events WHERE type='handover.closed'")}
        for r in self._all(
                "SELECT chat_id, payload FROM events WHERE type='handover.open' ORDER BY seq"):
            data = json.loads(r["payload"])
            hid = data.get("handover_id")
            if hid and hid not in closed:
                closed.add(hid)
                self.append_event(r["chat_id"], "handover.closed", {
                    "handover_id": hid, "reason": data.get("reason") or "captcha", "state": "dropped"})

    def approval_outcome(self, chat_id: str, request_id: str) -> dict | None:
        """How an approval request ended, or None if it never did (or never was)."""
        for r in self._all(
                "SELECT payload FROM events WHERE chat_id=? AND type='approval.resolved' ORDER BY seq DESC",
                (chat_id,)):
            data = json.loads(r["payload"])
            if data.get("request_id") == request_id:
                return data
        return None

    def _migrate(self) -> None:
        """Additive column migrations for databases created by older versions."""
        with self._lock:
            have = {r[1] for r in self._all("PRAGMA table_info(chats)")}
            for col, decl in (("account_id", "TEXT"), ("agent_id", "TEXT"),
                              ("pool_pinned", "INTEGER DEFAULT 0"), ("project_id", "TEXT"),
                              ("project_set", "INTEGER DEFAULT 0"), ("owner", "TEXT"),
                              # who the title is by ('user' once a person renamed it) and how
                              # many messages had been sent when it was last looked at (`naming`)
                              ("title_by", "TEXT"), ("named_at", "INTEGER DEFAULT 0"),
                              # what the chat is working on, in a line, and what has
                              # been done in it, a line each (`recap`), with when each first appeared
                              ("task", "TEXT"), ("done", "TEXT"), ("done_times", "TEXT"),
                              # the list's lights (`mark_chat`): when a turn last
                              # ended and whether it failed, when somebody last
                              # looked, and what the chat left running in the
                              # background after its turn ended
                              ("done_at", "REAL"), ("done_failed", "INTEGER DEFAULT 0"),
                              ("seen_at", "REAL"), ("bg", "TEXT DEFAULT '[]'"),
                              # what filed the chat (`file_chat`): 'work' or 'folder'
                              ("project_by", "TEXT"),
                              # a job's own chat, kept out of sight (`BACKGROUND_OPENERS`)
                              ("background", "INTEGER DEFAULT 0"),
                              ("handoff_note", "TEXT")):
                if col not in have:
                    self._c.execute(f"ALTER TABLE chats ADD COLUMN {col} {decl}")
            if "project_by" not in have:
                # Filed before anybody wrote down what by; `_file_unfiled` sorts out which.
                self._c.execute("UPDATE chats SET project_by='before' "
                                "WHERE project_set=0 AND project_id IS NOT NULL AND project_id!=''")
            if "background" not in have:
                # Opened by a job before jobs said so: known by the first message the job sends.
                like = " OR ".join("json_extract(e.payload, '$.text') LIKE ?" for _ in self.BACKGROUND_OPENERS)
                self._c.execute(
                    "UPDATE chats SET background=1 WHERE archived=1 AND id IN ("
                    " SELECT e.chat_id FROM events e JOIN (SELECT chat_id, MIN(seq) s FROM events"
                    f" WHERE type='message.user' GROUP BY chat_id) f ON e.seq=f.s WHERE {like})",
                    [p + "%" for p in self.BACKGROUND_OPENERS])
            self._c.commit()

    # How the jobs that run out of sight (posting agents, their repairs, the
    # daily Vice runs, the job watch) opened their chats before `background`
    # existed (26 Nov 2026). Their chats stay archived on purpose, and the
    # lists keep them apart from the ones a person archived or let go quiet.
    # The jobs that opened in Turkish are named by the language pack.
    BACKGROUND_OPENERS = (
        "This is the owner's explicitly authorized automatic publicat",
        "Schedule this approved reel in Meta Business Suite",
        "This reel was scheduled in Meta Business Suite",
        "Job watch: scheduled jobs on this Mac broke",
    ) + tuple(str(x) for x in lang.load("tr", "daemon/db").get("background_openers") or ())

    # ── groups ─────────────────────────────────────────────────────────────
    def list_groups(self) -> list[dict]:
        rows = self._all("SELECT * FROM groups ORDER BY sort, created_at")
        return [dict(r) for r in rows]

    def create_group(self, name: str) -> dict:
        with self._lock:
            if any(g["name"].strip().lower() == name.strip().lower() for g in self.list_groups()):
                raise ValueError("a group with that name already exists")
            g = {"id": new_id(), "name": name, "sort": 0, "created_at": time.time()}
            self._c.execute("INSERT INTO groups VALUES (:id,:name,:sort,:created_at)", g)
            self._c.commit()
        return g

    def rename_group(self, gid: str, name: str) -> None:
        with self._lock:
            self._c.execute("UPDATE groups SET name=? WHERE id=?", (name, gid))
            self._c.commit()

    def delete_group(self, gid: str) -> None:
        with self._lock:
            self._c.execute("UPDATE chats SET group_id=NULL WHERE group_id=?", (gid,))
            self._c.execute("DELETE FROM groups WHERE id=?", (gid,))
            self._c.commit()

    # ── chats ──────────────────────────────────────────────────────────────
    # A chat carries the product it is filed under by id, and is handed out
    # with that product's name beside it: the name is what a list draws, and a
    # product renamed on the board is renamed in every list without a write.
    # Not the name of a company product this daemon has stopped being told of
    # (`Board.adopt_company` archives it): its chats keep the id, so they come
    # back under it if the admin says it again, and meanwhile read as unfiled.
    _CHATS = ("SELECT chats.*, projects.name AS project FROM chats "
              "LEFT JOIN projects ON projects.id = chats.project_id "
              "AND NOT (projects.company = 1 AND projects.archived = 1)")

    def list_chats(self, include_archived: bool = False,
                   archived_limit: int | None = None) -> list[dict]:
        """Every chat in the list, and the archived ones too when asked.

        `archived_limit` keeps only the newest that many archived chats; the
        ones in the list are never cut.
        """
        order = " ORDER BY chats.pinned DESC, chats.updated_at DESC"
        if not include_archived or archived_limit is None:
            q = self._CHATS + ("" if include_archived else " WHERE chats.archived=0") + order
            return [_chat_row(r) for r in self._all(q)]
        q = (self._CHATS + " WHERE chats.archived=0 OR chats.id IN (SELECT id FROM chats"
             " WHERE archived=1 ORDER BY updated_at DESC LIMIT ?)" + order)
        return [_chat_row(r) for r in self._all(q, (max(0, int(archived_limit)),))]

    def archived_page(self, before: float | None, limit: int) -> list[dict]:
        """Archived chats, newest first, older than `before` (updated_at)."""
        q = self._CHATS + " WHERE chats.archived=1"
        args: list[Any] = []
        if before is not None:
            q += " AND chats.updated_at < ?"
            args.append(float(before))
        q += " ORDER BY chats.updated_at DESC LIMIT ?"
        args.append(max(1, int(limit)))
        return [_chat_row(r) for r in self._all(q, args)]

    def get_chat(self, cid: str) -> dict | None:
        r = self._one(self._CHATS + " WHERE chats.id=?", (cid,))
        return _chat_row(r) if r else None

    def chat_totals(self) -> tuple[int, float]:
        """(chat_count, total_cost_usd) across every chat, archived or not."""
        r = self._one("SELECT COUNT(*) AS n, COALESCE(SUM(total_cost_usd), 0.0) AS cost FROM chats")
        return (int(r["n"]), float(r["cost"] or 0.0)) if r else (0, 0.0)

    def file_chat(self, cid: str) -> None:
        """Put a chat under the product it is work on (`filing`).

        Written without touching `updated_at`: that is when the chat last
        moved, lists sort and age by it, and being looked at is not moving.
        `''` is "looked, and nothing claims it", which is not the same as
        never having been looked at.

        A chat is filed once by its work: a product its tool calls gave it is
        never taken away by later work, and one a person put it under
        (`project_set`, Unfiled included) is never the computer's to change.
        A product it got only from the folder it was opened in is a guess
        (`project_by = 'folder'`), and the first turn that works somewhere
        replaces it — or a chat opened in the Divan repo is a Divan chat for
        good, whatever it turns out to be about.
        """
        with self._lock:
            chat = self._one("SELECT cwd, project_id, project_set, project_by FROM chats "
                             "WHERE id=?", (cid,))
            if (not chat or chat["project_set"]
                    or (chat["project_id"] and chat["project_by"] != "folder")):
                return
            repos = [(r["path"], r["project_id"])
                     for r in self._all("SELECT project_id, path FROM project_repos")]
            inputs = [r["payload"] for r in self._all(
                "SELECT payload FROM events WHERE chat_id=? AND type='tool.use' "
                "ORDER BY seq DESC LIMIT ?", (cid, filing.WINDOW))]
        pid, by = filing.decide(inputs, chat["cwd"], filing.matcher(repos))
        with self._lock:
            self._c.execute("UPDATE chats SET project_id=?, project_by=? "
                            "WHERE id=? AND project_set=0", (pid, by, cid))
            self._c.commit()

    def set_project(self, cid: str, pid: str | None) -> dict | None:
        """A person files the chat under `pid` (None/'' = Unfiled), for good."""
        pid = pid or ""
        with self._lock:
            if pid and not self._one("SELECT 1 FROM projects WHERE id=?", (pid,)):
                raise ValueError("no such project")
            self._c.execute("UPDATE chats SET project_id=?, project_set=1, updated_at=? WHERE id=?",
                            (pid, time.time(), cid))
            self._c.commit()
            return self.get_chat(cid)

    def _file_unfiled(self) -> None:
        """File every chat whose product is still a guess: the ones from before
        chats were filed at all, and the ones only their folder filed. At start,
        and when the company's products or their folders changed
        (`Server.sync_company`)."""
        before = self._all("SELECT id, cwd, project_id FROM chats "
                           "WHERE project_by='before'")
        if before:
            # Filed before what filed it was written down. One whose product is
            # its folder's was most likely filed by that folder and never looked
            # at again; any other was filed by its work.
            repos = [(r["path"], r["project_id"])
                     for r in self._all("SELECT project_id, path FROM project_repos")]
            found = filing.matcher(repos)
            with self._lock:
                for r in before:
                    by = "folder" if r["project_id"] in found(r["cwd"] or "") else "work"
                    self._c.execute("UPDATE chats SET project_by=? WHERE id=?", (by, r["id"]))
                self._c.commit()
        for r in self._all("SELECT id FROM chats WHERE project_set=0 AND "
                           "(project_id IS NULL OR project_by='folder')"):
            self.file_chat(r["id"])

    def create_chat(self, **kw: Any) -> dict:
        now = time.time()
        chat = {
            "id": new_id(), "group_id": None, "title": "New chat",
            "provider": "claude", "model": "opus", "effort": "high",
            "perm_mode": "ask", "cwd": "", "provider_session_id": None, "account_id": None,
            "agent_id": None, "pool_pinned": 0, "project_set": 0, "owner": None,
            "status": "idle", "last_preview": "", "max_turns": None,
            "max_budget_usd": None, "total_cost_usd": 0.0, "pinned": 0,
            "archived": 0, "background": 0, "handoff_note": None,
            "created_at": now, "updated_at": now, "session_ids": "{}",
        }
        chat.update({k: v for k, v in kw.items() if k in chat})
        chat.update(_scrubbed(chat, ROW_TEXT))
        cols = ",".join(chat.keys())
        vals = ",".join(":" + k for k in chat.keys())
        with self._lock:
            self._c.execute(f"INSERT INTO chats ({cols}) VALUES ({vals})", chat)
            self._c.commit()
        # It has run nothing yet, so it is filed by the folder it was opened in.
        self.file_chat(chat["id"])
        return {**chat, **(self.get_chat(chat["id"]) or {})}

    def update_chat(self, cid: str, **fields: Any) -> dict | None:
        allowed = {"group_id", "title", "provider", "model", "effort", "perm_mode", "cwd",
                   "provider_session_id", "status", "last_preview", "max_turns",
                   "max_budget_usd", "total_cost_usd", "pinned", "archived", "session_ids",
                   "account_id", "agent_id", "pool_pinned", "owner", "title_by", "named_at",
                   "background", "handoff_note"}
        fields = {k: v for k, v in fields.items() if k in allowed}
        fields.update(_scrubbed(fields, ROW_TEXT))
        if "archived" in fields and not fields["archived"]:
            # Back in the list — a job handing it over, or a person taking it
            # back — is no longer out of sight once it goes quiet again.
            fields["background"] = 0
        if not fields:
            return self.get_chat(cid)
        fields["updated_at"] = time.time()
        sets = ",".join(f"{k}=:{k}" for k in fields)
        fields["id"] = cid
        with self._lock:
            self._c.execute(f"UPDATE chats SET {sets} WHERE id=:id", fields)
            self._c.commit()
        return self.get_chat(cid)

    def mark_chat(self, cid: str, **fields: Any) -> dict | None:
        """Set the fields the list's lights are drawn from, and nothing else.

        Not `update_chat`: that moves `updated_at`, which is what the lists
        sort by and the time a row shows. Opening a chat, or a helper
        finishing in it, is not news, and must not float it to the top.
        """
        allowed = {"done_at", "done_failed", "seen_at", "bg"}
        fields = {k: v for k, v in fields.items() if k in allowed}
        if not fields:
            return self.get_chat(cid)
        sets = ",".join(f"{k}=:{k}" for k in fields)
        fields["id"] = cid
        with self._lock:
            self._c.execute(f"UPDATE chats SET {sets} WHERE id=:id", fields)
            self._c.commit()
        return self.get_chat(cid)

    def set_sessions(self, cid: str, **fields: Any) -> dict | None:
        """Write which account and provider sessions a chat uses, and nothing else.

        Without touching `updated_at`, for the reason `mark_chat` gives: an
        account signing in again or signing out updates these on every chat
        bound to it, and that bookkeeping is not news for the lists.
        """
        allowed = {"account_id", "session_ids", "provider_session_id", "handoff_note"}
        fields = {k: v for k, v in fields.items() if k in allowed}
        if not fields:
            return self.get_chat(cid)
        sets = ",".join(f"{k}=:{k}" for k in fields)
        fields["id"] = cid
        with self._lock:
            self._c.execute(f"UPDATE chats SET {sets} WHERE id=:id", fields)
            self._c.commit()
        return self.get_chat(cid)

    def recap_chat(self, cid: str, task: str, done: list[str],
                   *, now: float | None = None) -> dict | None:
        """Write down what a chat is for and what came of it (`recap`).

        Without touching `updated_at`, for the reason `file_chat` gives: being
        summed up is not moving.
        """
        task = utf8.text(secret_values.scrub(task))
        done = [utf8.text(secret_values.scrub(d)) for d in done]
        with self._lock:
            # Unchanged lines keep the timestamp they first appeared at; lines
            # from before timestamps existed keep 0.0.
            stamp = time.time() if now is None else float(now)
            row = self._one("SELECT done, done_times FROM chats WHERE id=?", (cid,))
            had_times: dict[str, float] = {}
            if row is not None:
                old_lines = [l.strip() for l in (row["done"] or "").split("\n") if l.strip()]
                old_raw = row["done_times"]
                old_list: list[float] | None = None
                if old_raw is not None:
                    try:
                        parsed = json.loads(old_raw)
                        if isinstance(parsed, list):
                            old_list = [float(x) for x in parsed]
                    except (TypeError, ValueError):
                        old_list = None
                for idx, line in enumerate(old_lines):
                    if line not in had_times:
                        had_times[line] = old_list[idx] if old_list is not None and idx < len(old_list) else 0.0
            times = [had_times.get(d.strip(), stamp) for d in done]
            self._c.execute("UPDATE chats SET task=?, done=?, done_times=? WHERE id=?",
                            (task, "\n".join(done), json.dumps(times), cid))
            self._c.commit()
        return self.get_chat(cid)

    # A chat in either of these is in the middle of something, and is never
    # archived however long it has been at it.
    BUSY_STATUSES = ("running", "awaiting_approval")

    def unsettled_chats(self, before: float) -> list[str]:
        """Chats that have said they are working since before `before`."""
        return [r["id"] for r in self._all(
            "SELECT id FROM chats WHERE status!='idle' AND COALESCE(updated_at, 0) < ?", (before,))]

    def archive_stale(self, before: float, skip: set[str] | frozenset = frozenset()) -> list[dict]:
        """Archive every chat that has not moved since `before`, and return them.

        Pinned chats and busy ones (`BUSY_STATUSES`, or an id in `skip`) are
        left alone, and so is one whose last turn nobody has looked at yet
        (`done_at` after `seen_at`): an unread result waits in the list for
        its reader (2 Dec 2026); a job's own chat is out of sight and exempt.
        Written without touching `updated_at`, for the reason `file_chat`
        gives: going quiet is not moving, and the archive should still say
        when the chat last did.
        """
        busy = ",".join("?" for _ in self.BUSY_STATUSES)
        with self._lock:
            ids = [r["id"] for r in self._c.execute(
                f"SELECT id FROM chats WHERE archived=0 AND pinned=0 AND status NOT IN ({busy}) "
                "AND updated_at IS NOT NULL AND updated_at < ? "
                "AND (background=1 OR COALESCE(done_at, 0) <= COALESCE(seen_at, 0))",
                (*self.BUSY_STATUSES, before)).fetchall() if r["id"] not in skip]
            for cid in ids:
                self._c.execute("UPDATE chats SET archived=1 WHERE id=?", (cid,))
            self._c.commit()
        return [c for c in (self.get_chat(cid) for cid in ids) if c]

    def unarchive(self, cid: str) -> dict | None:
        """Bring an archived chat back, because something happened in it.

        Returns the chat when it was archived, None when there was nothing to do
        — the common case, and one that costs a single UPDATE that matches no row.
        """
        with self._lock:
            cur = self._c.execute("UPDATE chats SET archived=0, updated_at=? WHERE id=? AND archived!=0",
                                  (time.time(), cid))
            self._c.commit()
        return self.get_chat(cid) if cur.rowcount else None

    def touch_chat(self, cid: str, preview: str | None = None) -> None:
        if preview is not None:
            self.update_chat(cid, last_preview=preview[:200])
        else:
            self.update_chat(cid, status=self.get_chat(cid)["status"])

    def empty_chats(self, before: float, skip: set[str] | frozenset = frozenset()) -> list[str]:
        """The chats opened before `before` that nobody ever wrote in.

        A New chat is made the moment the pen is pressed, so a pen pressed and
        put down leaves a chat with nothing in it. Empty means no message from
        the person, no preview, and idle — a chat a call or an agent started
        has a preview from its first turn and is never one of these. Busy ones
        (an id in `skip`) are left alone.
        """
        with self._lock:
            rows = self._c.execute(
                "SELECT id FROM chats c WHERE status='idle' AND COALESCE(last_preview,'')='' "
                "AND pinned=0 AND COALESCE(created_at, 0) < ? "
                "AND NOT EXISTS (SELECT 1 FROM events e WHERE e.chat_id=c.id AND e.type='message.user')",
                (before,)).fetchall()
        return [r["id"] for r in rows if r["id"] not in skip]

    def _view_paths(self, cid: str | None = None) -> set[Path]:
        # Events are the ownership record, including events written before
        # views became immutable. Do not limit this to a page of history.
        query = "SELECT payload FROM events WHERE json_type(payload, '$.attachments')='array'"
        args = () if cid is None else (cid,)
        if cid is not None:
            query += " AND chat_id=?"
        return {p for row in self._all(query, args)
                for p in attachments.view_paths(json.loads(row["payload"]))}

    def chat_showed(self, cid: str, path: str) -> bool:
        """Whether a message of this chat has an attachment that names this exact path."""
        return self._one(
            "SELECT 1 FROM events e, json_each(e.payload, '$.attachments') a "
            "WHERE e.chat_id=? AND e.type IN ('message.user', 'message.assistant') "
            "AND json_type(e.payload, '$.attachments')='array' "
            "AND json_extract(a.value, '$.path')=? LIMIT 1", (cid, path)) is not None

    def delete_chat(self, cid: str) -> set[Path]:
        """Delete a confirmed chat and return copies whose last owner went away."""
        with self._lock, self._c:
            if not self._one("SELECT 1 FROM chats WHERE id=?", (cid,)):
                return set()
            owned = self._view_paths(cid)
            self._c.execute("DELETE FROM deliveries WHERE chat_id=?", (cid,))
            self._c.execute("DELETE FROM events WHERE chat_id=?", (cid,))
            self._c.execute("DELETE FROM chats WHERE id=?", (cid,))
            unused = owned - self._view_paths() if owned else set()
        return unused

    # ── events ─────────────────────────────────────────────────────────────
    def append_event(self, chat_id: str, type_: str, payload: dict,
                     turn_id: str | None = None) -> dict:
        ts = time.time()
        # Nothing stored holds the value of a keychain item the daemon knows.
        payload = secret_values.scrub_obj(payload)
        with self._lock:
            with self._c:
                origin = payload.get("origin") or {}
                if type_ == "message.assistant" and origin.get("kind") == "routine" and origin.get("run_id"):
                    previous = self._one(
                        f"SELECT * FROM events WHERE {ROUTINE_REPORT}"
                        " AND json_extract(payload,'$.origin.run_id')=? LIMIT 1", (origin["run_id"],))
                    if previous:
                        return self._event_row(previous)
                if type_ in ("turn.done", "turn.error") and turn_id:
                    rows = self._all("SELECT seq FROM deliveries WHERE chat_id=? "
                                     "AND turn_id=? AND state='running'", (chat_id, turn_id))
                    payload = {**payload, "deliveries": [{"seq": r["seq"], "state": "done"} for r in rows]}
                cur = self._c.execute(
                    "INSERT INTO events (chat_id,type,payload,ts) VALUES (?,?,?,?)",
                    (chat_id, type_, utf8.dumps(payload), ts),
                )
                try:
                    seq = cur.lastrowid
                finally:
                    cur.close()
                if type_ == "message.user":
                    self._c.execute("INSERT INTO deliveries(seq,chat_id,client_id,state,turn_id,attempts) VALUES(?,?,?,?,?,?)",
                                    (seq, chat_id, payload.get("client_id"),
                                     "held" if payload.get("held") else "running" if turn_id else "pending",
                                     turn_id, int(bool(turn_id))))
                elif type_ in ("turn.done", "turn.error") and turn_id:
                    self._c.execute("UPDATE deliveries SET state='done' WHERE chat_id=? "
                                    "AND turn_id=? AND state='running'", (chat_id, turn_id))
            event = {"seq": seq, "chat_id": chat_id, "event": type_, "data": payload, "ts": ts}
            event = self._project_delivery(event)
        if type_ == "message.user":
            event["data"]["queued"] = bool(payload.get("queued"))
        return event

    def events(self, chat_id: str, since_seq: int = 0, limit: int = 500) -> list[dict]:
        with self._lock:
            rows = self._all(
                "SELECT * FROM events WHERE chat_id=? AND seq>? ORDER BY seq LIMIT ?",
                (chat_id, since_seq, limit),
            )
            return self._event_rows(rows)

    def last_phone_message_ts(self, chat_id: str) -> float | None:
        """When a phone last wrote to this chat: a `message.user` marked `phone`."""
        row = self._one("SELECT MAX(ts) FROM events WHERE chat_id=? AND type='message.user'"
                        " AND json_extract(payload, '$.phone')",
                        (chat_id,))
        return row[0] if row else None

    def last_user_text(self, chat_id: str) -> str | None:
        """The text of the person's most recent own message in a chat."""
        row = self._c.execute("SELECT payload FROM events WHERE chat_id=? AND type='message.user'"
                              " ORDER BY seq DESC LIMIT 1", (chat_id,)).fetchone()
        return json.loads(row[0]).get("text") if row else None

    def recent_events(self, chat_id: str, limit: int = 500) -> list[dict]:
        """The last `limit` events of a chat, oldest first.

        `events()` walks forward from a sequence number, which is what a client
        catching up after a reconnect wants. A client opening a chat for the
        first time wants the opposite end: a chat with three thousand events
        answered from the front is answered with its first afternoon, and every
        word said since is missing until the client asks two thousand five
        hundred more times.
        """
        with self._lock:
            rows = self._all(
                "SELECT * FROM (SELECT * FROM events WHERE chat_id=? ORDER BY seq DESC LIMIT ?)"
                " ORDER BY seq",
                (chat_id, limit),
            )
            return self._event_rows(rows)

    def events_before(self, chat_id: str, before_seq: int, limit: int = 500) -> list[dict]:
        """The `limit` events just above a sequence number, oldest first.

        What a client scrolling back wants: it opened on the tail and holds
        everything from `before_seq` on, and asks for the page that sits on
        top of that. Read from the back so the page is the one nearest to what
        is already on screen.
        """
        with self._lock:
            rows = self._all(
                "SELECT * FROM (SELECT * FROM events WHERE chat_id=? AND seq<? ORDER BY seq DESC LIMIT ?)"
                " ORDER BY seq",
                (chat_id, before_seq, limit),
            )
            return self._event_rows(rows)

    def count_events(self, chat_id: str, since_seq: int = 0) -> int:
        row = self._one(
            "SELECT COUNT(*) AS n FROM events WHERE chat_id=? AND seq>?",
            (chat_id, since_seq),
        )
        return int(row["n"]) if row else 0

    def _event_row(self, r) -> dict:
        return self._event_rows([r])[0]

    def _event_rows(self, rows) -> list[dict]:
        return self._project_deliveries([
            {"seq": r["seq"], "chat_id": r["chat_id"], "event": r["type"],
             "data": json.loads(r["payload"]), "ts": r["ts"]} for r in rows])

    def _project_delivery(self, event: dict) -> dict:
        return self._project_deliveries([event])[0]

    def _project_deliveries(self, events: list[dict]) -> list[dict]:
        # Arrival flags are history. Batch current state across the whole page;
        # replaying an old transition must not restore its former queue badge.
        targets = set()
        for event in events:
            if event["event"] == "message.user":
                targets.add(event["seq"])
            elif event["event"] in ("message.delivery", "turn.done", "turn.error"):
                targets.update(d["seq"] for d in event["data"].get("deliveries", []))
        states = {}
        targets = list(targets)
        for offset in range(0, len(targets), 500):
            batch = targets[offset:offset + 500]
            holes = ",".join("?" for _ in batch)
            rows = self._all(f"SELECT seq,chat_id,state FROM deliveries WHERE seq IN ({holes})", batch)
            states.update(((r["chat_id"], r["seq"]), r["state"]) for r in rows)
        for event in events:
            data, cid = event["data"], event["chat_id"]
            if event["event"] == "message.user":
                state = states.get((cid, event["seq"]), "unknown")
                event["data"] = {**data, "delivery_state": state, "queued": state in ("pending", "held")}
            elif event["event"] in ("message.delivery", "turn.done", "turn.error") and "deliveries" in data:
                event["data"] = {**data, "deliveries": [
                    {"seq": d["seq"], "state": states.get((cid, d["seq"]), "unknown")}
                    for d in data["deliveries"]]}
        return events

    def tail_events(self, chat_id: str, types: tuple[str, ...], limit: int = 12) -> list[dict]:
        """The newest events of a few kinds, newest first.

        `events()` walks a chat forward from a sequence number, which is what a
        phone rebuilding a timeline wants. Answering "what is it doing right
        now" wants the opposite: the last handful, and only the kinds that say
        anything about the current state.
        """
        if not types:
            return []
        holes = ",".join("?" * len(types))
        rows = self._all(
            f"SELECT * FROM events WHERE chat_id=? AND type IN ({holes}) "
            "ORDER BY seq DESC LIMIT ?",
            (chat_id, *types, limit),
        )
        return [{"seq": r["seq"], "chat_id": r["chat_id"], "event": r["type"],
                 "data": json.loads(r["payload"]), "ts": r["ts"]} for r in rows]

    def notice_event(self, chat_id: str, key: str) -> dict | None:
        """The notice (`resident.notice`) said in a chat under `key`, if one was."""
        with self._lock:
            row = self._one(
                "SELECT * FROM events WHERE chat_id=? AND type='message.assistant' "
                "AND json_extract(payload,'$.origin.kind')='notice' "
                "AND json_extract(payload,'$.origin.key')=? ORDER BY seq LIMIT 1", (chat_id, key))
            return self._event_row(row) if row else None

    def last_tool_use(self, chat_id: str, tools: tuple[str, ...]) -> int:
        """The seq of the chat's newest call of one of `tools`, 0 for none."""
        if not tools:
            return 0
        holes = ",".join("?" * len(tools))
        row = self._one(
            f"SELECT MAX(seq) FROM events WHERE chat_id=? AND type='tool.use' "
            f"AND json_extract(payload, '$.tool') IN ({holes})", (chat_id, *tools))
        return int(row[0] or 0) if row else 0

    def spoken(self, chat_id: str) -> list[dict]:
        """What was said in a chat, by either side, oldest first: no tool
        calls, no deltas. What `naming` reads."""
        with self._lock:
            rows = self._all(
                "SELECT * FROM events WHERE chat_id=? AND type IN ('message.user','message.assistant') "
                "ORDER BY seq", (chat_id,))
            return self._event_rows(rows)

    def spoken_between(self, since: float, until: float, limit: int = 20000) -> list[dict]:
        """What was said after `since` and up to `until`, by either side, in
        every chat the person said something in then: what the nightly memory
        digest reads (`agent_memory.collect`). A note from another agent's
        chat (`from_chat`) or from the daemon (`notice`, `quiet`) is not the
        person saying something. Oldest first, at most `limit`; the rest is
        for a read that starts where this one ended."""
        with self._lock:
            rows = self._all(
                "SELECT * FROM events WHERE type IN ('message.user','message.assistant') AND ts>? AND ts<=? "
                "AND chat_id IN (SELECT chat_id FROM events WHERE type='message.user' AND ts>? AND ts<=? "
                "AND json_extract(payload, '$.from_chat') IS NULL "
                "AND NOT COALESCE(json_extract(payload, '$.notice'), 0) "
                "AND NOT COALESCE(json_extract(payload, '$.quiet'), 0)) "
                "ORDER BY ts, seq LIMIT ?",
                (float(since), float(until), float(since), float(until), int(limit)))
            return self._event_rows(rows)

    def said_count(self, chat_id: str) -> int:
        r = self._one(
            "SELECT COUNT(*) FROM events WHERE chat_id=? AND type='message.user'", (chat_id,)
        )
        return int(r[0]) if r else 0

    def brief_spoken(self, chat_id: str, first: int, last: int, replies: int) -> list[dict]:
        """Only the opening and latest text that the title/recap can use.

        Leave a gap marker for the brief formatter. Payloads for the middle
        of a long conversation are never loaded or decoded in Python.
        """
        def page(kind: str, count: int, direction: str) -> list[dict]:
            rows = self._all(
                "SELECT seq, type, ts, substr(json_extract(payload, '$.text'), 1, 8192) AS text "
                "FROM events WHERE chat_id=? AND type=? "
                "AND length(trim(COALESCE(json_extract(payload, '$.text'), ''), char(9,10,13,32))) > 0 "
                f"ORDER BY seq {direction} LIMIT ?", (chat_id, kind, count))
            return [{"seq": r["seq"], "event": r["type"], "ts": r["ts"],
                     "chat_id": chat_id, "data": {"text": r["text"]}} for r in rows]

        with self._lock:
            head = page("message.user", first, "ASC")
            tail = page("message.user", last + 1, "DESC")
            kept = {e["seq"]: e for e in head + tail[:last] + page("message.assistant", replies, "DESC")}
        if len(tail) > last and head and tail[-1]["seq"] > head[-1]["seq"]:
            e = tail[-1]
            kept[e["seq"]] = {**e, "data": {"text": "[…]"}}
        return [kept[seq] for seq in sorted(kept)]

    def last_spoken(self, chat_id: str, limit: int) -> list[dict]:
        """The last `limit` things said in a chat, by either side, oldest first.

        What a recap replays. `seq` is one counter shared by every chat, so a
        window of sequence numbers says nothing about how much of this chat it
        holds: a chat that sat quiet while others worked has none of its own
        rows in the last few hundred. And a chat's own tool calls outnumber its
        messages, so the chat's last N events of any kind are mostly tools.
        This walks idx_events_chat (chat_id, seq) backwards from the newest row
        and stops at the `limit`-th message.
        """
        with self._lock:
            rows = self._all(
                "SELECT * FROM (SELECT * FROM events WHERE chat_id=?"
                " AND type IN ('message.user','message.assistant')"
                " ORDER BY seq DESC LIMIT ?) ORDER BY seq",
                (chat_id, limit),
            )
            return self._event_rows(rows)

    def last_event_ts(self) -> float | None:
        """When anything last happened in any chat."""
        r = self._one("SELECT ts FROM events ORDER BY seq DESC LIMIT 1")
        return float(r[0]) if r else None

    def last_seq(self, chat_id: str) -> int:
        r = self._one("SELECT MAX(seq) FROM events WHERE chat_id=?", (chat_id,))
        return int(r[0] or 0) if r else 0

    def last_cost_total(self, chat_id: str) -> tuple[float, str | None]:
        """The CLI running total the chat last recorded, and the session it was in.

        A CLI resuming that session restores the total, so it is where the next
        process starts from. After an account switch the new account's CLI
        starts from zero (every switch in this Mac's history dropped it):
        `(0.0, None)`. Events written before the session was recorded give None.
        """
        for r in self._all(
            "SELECT type, payload FROM events WHERE chat_id=? "
            "AND type IN ('turn.done', 'turn.error', 'account.switched') ORDER BY seq DESC LIMIT 50",
            (chat_id,),
        ):
            if r["type"] == "account.switched":
                return 0.0, None
            data = json.loads(r["payload"])
            raw = data.get("cost_total_usd")
            if isinstance(raw, (int, float)) and not isinstance(raw, bool):
                sid = data.get("session_id")
                return float(raw), sid if isinstance(sid, str) and sid else None
        return 0.0, None

    # ── plan limits ────────────────────────────────────────────────────────
    # The tool reports what is left of the plan only while a turn is running.
    # Keeping the last word on disk is what lets the ring show a number right
    # after a restart, instead of going blank until someone sends a message.

    def quota_generation(self, account_key: str) -> int:
        return self.meta_get("quota_generation:" + account_key, 0)

    def replace_quota(self, account_key: str, *, clear: bool) -> None:
        """Fence old usage requests and retire a replaced identity's rows together."""
        with self._lock, self._c:
            generation = self.quota_generation(account_key) + 1
            self._c.execute(
                "INSERT INTO meta (key, value, at) VALUES (?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, at=excluded.at",
                ("quota_generation:" + account_key, json.dumps(generation), time.time()))
            if clear:
                self._c.execute("DELETE FROM limits WHERE account_key=?", (account_key,))

    def save_limits(self, account_key: str, windows: list[dict], at: float,
                    complete: bool = False) -> None:
        """Write down what the tool just said about one account's plan.

        `complete` is the difference between adding to a picture and replacing
        it. A complete report is every window the plan has right now, so one
        that is missing from it has gone — an account whose overage allowance
        was spent stops being told about that window at all, and upserting
        forever left it pinned at the last number anybody saw. Forty hours
        later the phone was still drawing a full ring from it.
        """
        names = [str(w.get("window")) for w in windows]
        with self._lock:
            if complete and names:
                q = ",".join("?" * len(names))
                self._c.execute(
                    f"DELETE FROM limits WHERE account_key=? AND window NOT IN ({q})",
                    (account_key, *names))
            self._c.executemany(
                "INSERT INTO limits (account_key, window, payload, at) VALUES (?,?,?,?) "
                "ON CONFLICT(account_key, window) DO UPDATE SET payload=excluded.payload, at=excluded.at",
                [(account_key, n, json.dumps(w), at) for n, w in zip(names, windows)],
            )
            self._c.commit()

    # ── meta ───────────────────────────────────────────────────────────────
    # JSON in, JSON out, so a caller can store a record rather than a string
    # and a reader never has to know which of the two a key holds.

    def last_said(self, chat_id: str, *needles: str) -> float | None:
        """When an assistant message of this chat last contained one of `needles`, or None.

        A shared key's clock (`secret_share`): the agent's own words in the
        timeline are the record, so the phone cannot claim a share that was
        never made, nor an hour that has already run out. The latest one
        counts: an agent asked to share a key again starts a new hour."""
        if not needles:
            return None

        def like(n: str) -> str:
            return "%" + n.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        r = self._one(
            "SELECT ts FROM events WHERE chat_id=? AND type='message.assistant' AND ("
            + " OR ".join(["payload LIKE ? ESCAPE '\\'"] * len(needles)) + ") ORDER BY seq DESC LIMIT 1",
            (chat_id, *[like(n) for n in needles]))
        return float(r["ts"]) if r else None

    def shared_services(self, limit: int = 256) -> list[str]:
        """The keychain items this daemon's chats have shared, newest first: the
        `[secret-share …]` tokens in assistant messages, and in tool results
        (what `divan secret put` prints). At start-up, so a restart keeps
        blanking their values (`secret_values`). Names only; once, off the loop."""
        from . import secret_share
        found: list[str] = []
        rows = self._all(
            "SELECT payload FROM events WHERE type IN ('message.assistant', 'tool.result') "
            "AND payload LIKE '%[secret-share rac-secret-%' ORDER BY seq DESC")
        for r in rows:
            for m in secret_share.TOKEN.finditer(r["payload"]):
                if m.group(1) not in found:
                    found.append(m.group(1))
                    if len(found) >= limit:
                        return found
        return found

    def meta_get(self, key: str, default: Any = None) -> Any:
        r = self._one("SELECT value FROM meta WHERE key=?", (key,))
        if r is None:
            return default
        try:
            return json.loads(r["value"])
        except Exception:
            return default

    def meta_set(self, key: str, value: Any) -> None:
        with self._lock:
            self._c.execute(
                "INSERT INTO meta (key, value, at) VALUES (?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, at=excluded.at",
                (key, json.dumps(value), time.time()),
            )
            self._c.commit()

    def load_limits(self) -> dict[str, dict[str, dict]]:
        """Every window still on record, exactly as it was left.

        Nothing is judged stale here on purpose. It is tempting: all the
        windows of one report share an instant, so a row lagging the newest one
        looks abandoned. But a report that carried only the headline window
        leaves its siblings behind legitimately, and there is no way to tell
        the two apart from the timestamps alone — which is the whole reason
        `save_limits` is told `complete` instead of working it out. A window
        dies where that is known, and a complete report arrives on the first
        turn of any chat, so a row that should go does not last long.
        """
        out: dict[str, dict[str, dict]] = {}
        for r in self._all("SELECT * FROM limits"):
            try:
                d = json.loads(r["payload"])
            except Exception:
                continue
            d["at"] = r["at"]
            out.setdefault(r["account_key"], {})[r["window"]] = d
        return out
