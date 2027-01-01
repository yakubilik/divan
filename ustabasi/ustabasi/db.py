"""SQLite-backed ticket queue. The database is the only long-lived state."""
from __future__ import annotations

import json
import sqlite3
import time
import unicodedata
from contextlib import contextmanager
from pathlib import Path

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  slug        TEXT NOT NULL,
  title       TEXT NOT NULL,
  card        TEXT NOT NULL,          -- JSON: goal, done_criteria, verify_cmd, constraints, allowed
  repo        TEXT NOT NULL,
  base_branch TEXT NOT NULL DEFAULT 'main',
  priority    INTEGER NOT NULL DEFAULT 5,
  lane        TEXT,                           -- at most one ticket of a lane is ever in flight
  depends_on  INTEGER,                        -- never started before that ticket is done
  status      TEXT NOT NULL DEFAULT 'queued',  -- queued running done blocked failed cancelled held
  stage       TEXT NOT NULL DEFAULT 'worker',  -- worker triage check verifier
  round       INTEGER NOT NULL DEFAULT 1,
  crashes     INTEGER NOT NULL DEFAULT 0,
  created_at  REAL NOT NULL,
  updated_at  REAL NOT NULL,
  started_at  REAL,
  finished_at REAL,
  deadline_at REAL,
  worktree    TEXT,
  branch      TEXT,
  run_dir     TEXT,
  pid         INTEGER,
  notes       TEXT NOT NULL DEFAULT '[]',      -- JSON list of {ts, from, text}
  report      TEXT,                            -- JSON: last worker report
  verdict     TEXT,                            -- JSON: last verifier verdict
  triage      TEXT,                            -- JSON: last triage result {resolved, remaining}
  triage_round INTEGER NOT NULL DEFAULT 0,     -- round triage last ran in (0 = never)
  triage_runs INTEGER NOT NULL DEFAULT 0,      -- times it ran in THAT round; the unit is the
                                               -- block, not the round (TRIAGE_RUNS_PER_ROUND)
  triage_kind TEXT,                            -- what the triage stage is looking at: 'blocked'
                                               -- (a worker's questions) or 'ceiling' (out of rounds)
  merge_round INTEGER NOT NULL DEFAULT 0,      -- round that is the automatic merge-only one
                                               -- (0 = never); that round skips the verifier
  merge_rounds INTEGER NOT NULL DEFAULT 0,     -- how many were ever started for this ticket;
                                               -- the stop that keeps a conflict from looping
                                               -- (MERGE_ROUNDS_PER_TICKET)
  base_check_round INTEGER NOT NULL DEFAULT 0, -- round whose check runs on the branch with the
                                               -- base just merged in, before the merge into it
                                               -- (0 = none pending)
  ceiling_round INTEGER NOT NULL DEFAULT 0,    -- round the runtime-ceiling hits below belong to
  ceiling_hits INTEGER NOT NULL DEFAULT 0,     -- times the worker ran out of clock IN that round;
                                               -- past max_ceiling_hits the card is too big
  check_retry_round INTEGER NOT NULL DEFAULT 0, -- round whose check ran out of clock with no
                                               -- failing test and got its one uncounted retry
  merge_repair_round INTEGER NOT NULL DEFAULT 0, -- round a merge-only round's red check with a
                                               -- named failing test sent to the worker (0 = never;
                                               -- once per ticket)
  needs_device INTEGER NOT NULL DEFAULT 0,     -- 1 while the open question needs a device in
                                               -- the owner's hand: one evening reminder, not hourly
  block_criterion INTEGER,                     -- the one card criterion the last block was about,
                                               -- from the worker's blocked report (NULL = none or several)
  criteria_bounces INTEGER NOT NULL DEFAULT 0, -- times a `done` report was handed straight back
                                               -- because its own criteria list said untested
                                               -- (CRITERIA_BOUNCES_PER_TICKET)
  coverage_round INTEGER NOT NULL DEFAULT 0,   -- round whose verifier was re-run because its pass
                                               -- left done criteria without a finding (0 = never)
  coverage_gap TEXT,                           -- JSON list: the criteria that first verdict skipped
  escalation  TEXT,                            -- why it is blocked / failed
  restart_requested INTEGER NOT NULL DEFAULT 0,
  session_id  TEXT,                            -- Claude session the worker runs in; reused across
                                               -- restarts so an interrupted run continues instead
                                               -- of re-deriving everything from scratch
  session_account TEXT,                        -- account whose config dir holds that session
  grace_at    REAL,                            -- when the runtime ceiling asked it to wrap up
  wake_at     REAL                             -- a worker that reported `waiting` asked not to be
                                               -- looked at before this; a hold, not a block, so
                                               -- nobody is told and nothing goes red
);
CREATE TABLE IF NOT EXISTS events (
  id        INTEGER PRIMARY KEY AUTOINCREMENT,
  ticket_id INTEGER,
  ts        REAL NOT NULL,
  kind      TEXT NOT NULL,
  msg       TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (
  key   TEXT PRIMARY KEY,
  value TEXT
);
-- Every attempt to reach the owner, whatever the outcome. A notification that was never
-- delivered used to leave no trace at all; this is how `ls`/`show` can say whether he
-- was told, through which path, and when.
CREATE TABLE IF NOT EXISTS notifications (
  id        INTEGER PRIMARY KEY AUTOINCREMENT,
  ticket_id INTEGER,
  ts        REAL NOT NULL,
  kind      TEXT NOT NULL,                 -- blocked failed reminder done limit deadline deadman
  text      TEXT NOT NULL,
  paths     TEXT NOT NULL DEFAULT '{}',    -- JSON {path: {ok: true|false|null, detail: "..."}}
  ok        INTEGER NOT NULL DEFAULT 0     -- 1 when at least one path delivered
);
CREATE INDEX IF NOT EXISTS notifications_ticket ON notifications (ticket_id, ts);
"""


# columns added after the first databases were created; CREATE TABLE IF NOT EXISTS
# leaves an existing table alone, so they have to be added by hand.
MIGRATIONS = [
    ("tickets", "idempotency_key", "TEXT"),
    ("tickets", "triage", "TEXT"),
    ("tickets", "triage_round", "INTEGER NOT NULL DEFAULT 0"),
    ("tickets", "session_id", "TEXT"),
    ("tickets", "session_account", "TEXT"),
    # JSON [session_id, account]: the ticket's session on the other tool (Claude or Gemini),
    # kept while it runs on this one and resumed when it moves back (supervisor._session_args)
    ("tickets", "other_session", "TEXT"),
    ("tickets", "grace_at", "REAL"),
    ("tickets", "lane", "TEXT"),
    ("tickets", "depends_on", "INTEGER"),
    ("tickets", "wake_at", "REAL"),
    ("tickets", "triage_runs", "INTEGER NOT NULL DEFAULT 0"),
    ("tickets", "merge_round", "INTEGER NOT NULL DEFAULT 0"),
    ("tickets", "merge_rounds", "INTEGER NOT NULL DEFAULT 0"),
    ("tickets", "criteria_bounces", "INTEGER NOT NULL DEFAULT 0"),
    ("tickets", "ceiling_round", "INTEGER NOT NULL DEFAULT 0"),
    ("tickets", "ceiling_hits", "INTEGER NOT NULL DEFAULT 0"),
    ("tickets", "triage_kind", "TEXT"),
    ("tickets", "merge_wait_since", "REAL"),
    # The question as the owner reads it, when it is not the escalation itself.
    ("tickets", "ask", "TEXT"),
    # The round whose check re-runs verify_cmd after the base was merged into the branch.
    ("tickets", "base_check_round", "INTEGER NOT NULL DEFAULT 0"),
    # The round whose verifier ran a second time over done criteria its pass never mentioned,
    # and which criteria those were (night watch A5, 10 Oct 2026).
    ("tickets", "coverage_round", "INTEGER NOT NULL DEFAULT 0"),
    ("tickets", "coverage_gap", "TEXT"),
    # When an undelivered notification (ok=0) was sent once more, after a network outage.
    # Set whether or not that second try got through: a message is retried at most once.
    ("notifications", "retried_at", "REAL"),
    # The CI watch after a pushed merge (night watch A10, 10 Oct 2026): the pushed commit,
    # when the watch began (NULL = nothing to watch), and its JSON outcome once it is over.
    ("tickets", "ci_sha", "TEXT"),
    ("tickets", "ci_since", "REAL"),
    ("tickets", "ci_result", "TEXT"),
    # The base sha the last merge-only round was started against (13 Oct 2026, #228/#229):
    # another round is only worth it when the base has moved on since. NULL = not known,
    # which is every row from before it existed, and those get no second round.
    ("tickets", "merge_base_sha", "TEXT"),
    # The round whose check was killed at its ceiling with no failing test in its output and
    # re-run without counting as stuck (night watch A23, 16 Oct 2026).
    ("tickets", "check_retry_round", "INTEGER NOT NULL DEFAULT 0"),
    # Whether the open question can only be answered with a phone, an iPad or the Mac in
    # The owner's hand (night watch A28b, 18 Oct 2026): set by every escalation, so a later
    # block that does not need a device clears it.
    ("tickets", "needs_device", "INTEGER NOT NULL DEFAULT 0"),
    # What the ticket's Claude sessions cost (20 Oct 2026, cost per content batch): JSON
    # {session_id: total_cost_usd} from each run's final result event. A resumed session
    # reports its whole cost so far, so a later run of it replaces its figure, never adds.
    ("tickets", "spend", "TEXT"),
    # The round that follows a failed verifier or check and starts in a fresh, small session
    # (config `fresh_round_after_failure`, #413), and the id of that session once it was
    # spawned: one fresh attempt per failure, any later run of the round resumes the ticket's own.
    ("tickets", "fresh_round", "INTEGER NOT NULL DEFAULT 0"),
    ("tickets", "fresh_session", "TEXT"),
    # Follow-ups of the ticket session that may start fresh instead (config
    # `fresh_followup_cache_tokens`, #526): the kind of follow-up the next worker run is and
    # when it was set (the notes since then are its brief), the cached tokens the ticket
    # session's last run read, the round and session id of a fresh follow-up once spawned,
    # and the round in which fresh follow-ups are off because one blocked or crashed.
    ("tickets", "followup", "TEXT"),
    ("tickets", "followup_since", "REAL"),
    ("tickets", "session_cache_read", "INTEGER"),
    ("tickets", "followup_round", "INTEGER NOT NULL DEFAULT 0"),
    ("tickets", "followup_session", "TEXT"),
    ("tickets", "followup_off", "INTEGER NOT NULL DEFAULT 0"),
    # The ordinary worker round a merge-only round's check sent the ticket into because its
    # output named a failing test (night watch A48, 20 Oct 2026, #414): once per ticket.
    ("tickets", "merge_repair_round", "INTEGER NOT NULL DEFAULT 0"),
    # The one card criterion the last block was about, read off the worker's blocked report
    # (24 Oct 2026, #507): the owner's answer settles that criterion even when the report that
    # follows names it only by paraphrase. Written by every escalation, NULL when unknown.
    ("tickets", "block_criterion", "INTEGER"),
    # When a finished ticket went blocked because the main checkout stayed busy past
    # merge_retry_minutes (night watch A57, 25 Oct 2026, #558): its merge is still retried on
    # every tick and the owner hears of it once per repo, not per ticket. NULL = not held.
    ("tickets", "checkout_held", "REAL"),
    # The status `ustabasi release` gives back to a `held` ticket. Read only while it is held.
    ("tickets", "held_from", "TEXT"),
    # The round that ran out of rounds on its own red check: the lead reads that check, and
    # that round never merges as it stands. A check that passes clears it (0 = none).
    ("tickets", "red_round", "INTEGER NOT NULL DEFAULT 0"),
]


def _migrate(conn: sqlite3.Connection) -> None:
    for table, column, decl in MIGRATIONS:
        have = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        if column not in have:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_ticket_request ON tickets(idempotency_key) "
                 "WHERE idempotency_key IS NOT NULL")


#: The version of the state this code writes, stamped into the database as
#: `PRAGMA user_version`. Raise it when a change would make an older copy misread the state
#: (a column whose meaning changes, a table it would drop); adding a column through
#: MIGRATIONS does not need it, an older copy ignores a column it does not know.
SCHEMA_VERSION = 1


class NewerState(RuntimeError):
    """The state directory was written by a newer ustabasi than this one."""


def check_version(conn: sqlite3.Connection, path) -> None:
    """Refuse a database a newer version wrote, before anything touches it.

    A copy that migrated it backwards, or wrote rows in an older shape beside newer ones,
    would break the newer copy that owns it, and nothing would say so. So an older copy
    stops with a message instead, and the database is left exactly as it was. A database
    from before the stamp (user_version 0) is this version's and is stamped on open."""
    found = conn.execute("PRAGMA user_version").fetchone()[0]
    if found > SCHEMA_VERSION:
        raise NewerState(
            f"{path} was written by a newer ustabasi (state version {found}, this one knows "
            f"{SCHEMA_VERSION}). Nothing was changed. Run the newer copy, or point "
            "USTABASI_STATE_DIR at another directory.")


def connect() -> sqlite3.Connection:
    config.ensure_dirs()
    path = config.paths()["db"]
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        check_version(conn, path)
    except NewerState:
        conn.close()
        raise
    conn.executescript(SCHEMA)
    _migrate(conn)
    if conn.execute("PRAGMA user_version").fetchone()[0] < SCHEMA_VERSION:
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    conn.commit()
    return conn


@contextmanager
def tx():
    conn = connect()
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def now() -> float:
    return time.time()


# ---------- tickets ----------

def slugify(text: str) -> str:
    """A branch- and folder-safe name: ASCII only, letters folded (\u00f6 -> o,
    \u0131 -> i), since a title may be in the owner's language and the slug lands
    in git through the branch name."""
    text = unicodedata.normalize("NFKD", text.replace("\u0131", "i")).encode("ascii", "ignore").decode()
    out = "".join(c.lower() if c.isalnum() else "-" for c in text)
    while "--" in out:
        out = out.replace("--", "-")
    return out.strip("-")[:40] or "ticket"


def add_ticket(conn, *, title: str, repo: str, card: dict, base_branch: str = "main",
               priority: int = 5, deadline_hours: float | None = None,
               lane: str | None = None, depends_on: int | None = None,
               idempotency_key: str | None = None) -> int:
    if idempotency_key:
        previous = conn.execute("SELECT id FROM tickets WHERE idempotency_key=?", (idempotency_key,)).fetchone()
        if previous:
            return previous["id"]
    t = now()
    cur = conn.execute(
        "INSERT INTO tickets (slug,title,card,repo,base_branch,priority,lane,depends_on,created_at,updated_at,deadline_at,idempotency_key)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
        (slugify(title), title, json.dumps(card, ensure_ascii=False), str(Path(repo).expanduser()),
         base_branch, priority, lane or None, depends_on, t, t,
         (t + deadline_hours * 3600) if deadline_hours else None, idempotency_key or None),
    )
    if cur.rowcount == 0 and idempotency_key:
        return conn.execute("SELECT id FROM tickets WHERE idempotency_key=?", (idempotency_key,)).fetchone()["id"]
    tid = cur.lastrowid
    event(conn, tid, "created", title)
    if lane:
        event(conn, tid, "lane", lane)
    if depends_on:
        event(conn, tid, "depends", f"waits for #{depends_on}")
    return tid


def get(conn, tid: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM tickets WHERE id=?", (tid,)).fetchone()


def all_tickets(conn, statuses: tuple[str, ...] | None = None) -> list[sqlite3.Row]:
    if statuses:
        q = ",".join("?" * len(statuses))
        return conn.execute(f"SELECT * FROM tickets WHERE status IN ({q}) ORDER BY priority, id", statuses).fetchall()
    return conn.execute("SELECT * FROM tickets ORDER BY id").fetchall()


def update(conn, tid: int, **fields) -> None:
    fields["updated_at"] = now()
    for k, v in list(fields.items()):
        if isinstance(v, (dict, list)):
            fields[k] = json.dumps(v, ensure_ascii=False)
    cols = ", ".join(f"{k}=?" for k in fields)
    conn.execute(f"UPDATE tickets SET {cols} WHERE id=?", (*fields.values(), tid))


def record_spend(conn, tid: int, session_id: str, cost: float) -> None:
    """One session's cost so far, as its latest run reported it (`total_cost_usd`).

    Keyed by session: a resumed session's figure is cumulative, so it overwrites the one an
    earlier run of the same session left instead of being added to it."""
    row = get(conn, tid)
    spend = json.loads(row["spend"] or "{}") if row else {}
    spend[session_id] = float(cost)
    update(conn, tid, spend=spend)


def spend_total(row) -> tuple[float, int]:
    """(dollars, sessions) the ticket has cost: every session counted once, at its latest."""
    keys = row.keys() if hasattr(row, "keys") else row
    spend = json.loads(row["spend"] or "{}") if "spend" in keys else {}
    return sum(spend.values()), len(spend)


def with_done_criteria(card: dict, criteria: list[str]) -> dict:
    """The card with its done criteria replaced: what `ustabasi edit --criteria` writes, and
    what triage writes when the owner's own note drops one (#345)."""
    return {**card, "done_criteria": list(criteria)}


def drop_done_criteria(conn, tid: int, numbers: list[int]) -> list[str]:
    """Take the criteria numbered `numbers` (1-based, as the card shows them) off the card,
    the same way `edit --criteria` rewrites the list. A note that added one of them stops
    saying it binds; a note that added a later one is renumbered to where it now sits.
    Returns the texts removed."""
    row = get(conn, tid)
    card = json.loads(row["card"])
    old = list(card.get("done_criteria") or [])
    gone = sorted({n for n in numbers if 1 <= n <= len(old)})
    keep = [c for i, c in enumerate(old, 1) if i not in gone]
    notes = json.loads(row["notes"])
    for n in notes:
        c = n.get("criterion")
        if not isinstance(c, int):
            continue
        if c in gone:
            n.pop("criterion")
        else:
            n["criterion"] = c - sum(1 for g in gone if g < c)
    update(conn, tid, card=with_done_criteria(card, keep), notes=notes)
    return [old[n - 1] for n in gone]


def add_note(conn, tid: int, text: str, source: str = "user", criterion: bool = False) -> None:
    """A note on the ticket. With `criterion` the text is also a done criterion: it is
    appended to the card's list, which is what the verifier and its coverage gate read, and
    the note is marked so whoever reads the notes knows it binds (night watch A37)."""
    row = get(conn, tid)
    notes = json.loads(row["notes"])
    note = {"ts": now(), "from": source, "text": text}
    fields = {}
    if criterion:
        card = json.loads(row["card"])
        card["done_criteria"] = list(card.get("done_criteria") or []) + [text]
        note["criterion"] = len(card["done_criteria"])
        fields["card"] = json.dumps(card, ensure_ascii=False)
    notes.append(note)
    update(conn, tid, notes=notes, **fields)
    event(conn, tid, "note", f"[{source}] {text[:200]}")
    if criterion:
        event(conn, tid, "criteria", f"criterion {note['criterion']} added by {source}: {text[:200]}")


def event(conn, tid: int | None, kind: str, msg: str) -> None:
    conn.execute("INSERT INTO events (ticket_id, ts, kind, msg) VALUES (?,?,?,?)", (tid, now(), kind, msg))


def events_for(conn, tid: int, limit: int = 30) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM events WHERE ticket_id=? ORDER BY id DESC LIMIT ?", (tid, limit)
    ).fetchall()[::-1]


# ---------- notifications ----------

# The kinds that say something about a ticket being red. Only one of these arriving means
# The owner was told about the block itself: a 'limit' ("the queue is paused") or a 'deadline'
# notice on the same ticket proves nothing about it, so every "was he told about this
# block" question filters on these. 'reminder' belongs here because a reminder repeats the
# escalation verbatim — if one of those got through, he has the block in his hand.
RED_KINDS = ("blocked", "failed", "reminder")


def record_notification(conn, tid: int | None, kind: str, text: str, paths: dict) -> int:
    """One row per send attempt, per path outcome included. Never raises on the caller."""
    ok = 1 if any(p.get("ok") for p in paths.values()) else 0
    cur = conn.execute(
        "INSERT INTO notifications (ticket_id, ts, kind, text, paths, ok) VALUES (?,?,?,?,?,?)",
        (tid, now(), kind, text, json.dumps(paths, ensure_ascii=False), ok),
    )
    return cur.lastrowid


def undelivered_since(conn, since: float) -> list[sqlite3.Row]:
    """Notifications no path took since `since` and not yet tried again, oldest first."""
    return conn.execute(
        "SELECT * FROM notifications WHERE ok=0 AND retried_at IS NULL AND ts>=? ORDER BY ts, id",
        (since,),
    ).fetchall()


def notifications_for(conn, tid: int, limit: int = 20) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM notifications WHERE ticket_id=? ORDER BY id DESC LIMIT ?", (tid, limit)
    ).fetchall()[::-1]


def _notif_where(tid: int | None, kinds: tuple[str, ...] | None, delivered_only: bool) -> tuple[str, list]:
    where = "ticket_id=?"
    args: list = [tid]
    if kinds:
        where += f" AND kind IN ({','.join('?' * len(kinds))})"
        args += list(kinds)
    if delivered_only:
        where += " AND ok=1"
    return where, args


def last_notification(conn, tid: int, kinds: tuple[str, ...] | None = None, *,
                      delivered_only: bool = False) -> sqlite3.Row | None:
    """The most recent attempt, or with `delivered_only` the most recent one that arrived.

    The two are not the same question: "when did we last try" anchors the reminder backoff,
    while "when was he last actually told" is what `ls` may call `told`. An attempt every
    path refused (ok=0) answers the first and must not answer the second. `kinds` keeps the
    second question about the state being asked about: see RED_KINDS.
    """
    where, args = _notif_where(tid, kinds, delivered_only)
    return conn.execute(
        f"SELECT * FROM notifications WHERE {where} ORDER BY ts DESC, id DESC LIMIT 1", args
    ).fetchone()


def notifications_since(conn, tid: int, kind: str, since: float) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM notifications WHERE ticket_id=? AND kind=? AND ts>=? ORDER BY ts, id",
        (tid, kind, since),
    ).fetchall()


def notification_count(conn, tid: int, kinds: tuple[str, ...] | None = None, *,
                       delivered_only: bool = False) -> int:
    where, args = _notif_where(tid, kinds, delivered_only)
    return conn.execute(f"SELECT COUNT(*) c FROM notifications WHERE {where}", args).fetchone()["c"]


# ---------- meta ----------

def meta_get(conn, key: str, default=None):
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def meta_set(conn, key: str, value) -> None:
    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?,?)", (key, None if value is None else str(value)))
