"""The ustabasi ticket queue: read for the wall, written to only through its CLI.

The queue is a separate program with its own SQLite database and its own CLI;
this daemon only looks at it. Three things are needed and no more: a snapshot of
what the workers are doing, a way to answer a ticket that stopped to ask a
question, and — since the Divan board became the thing work is arranged on — a
way to file a new ticket when a card is dragged into In Progress. Everything
else — cancelling work, editing a card, re-running it — stays where it belongs,
on the other side of that CLI.

Two readings are not in that database. A ticket's project is the daemon's own
answer — the folder one level under an allowed root, as chat titles use — and
what a worker has committed so far is read from the worktree's git log, because
the queue does not record it and "where is it now" has no other answer.

Both writes go through the CLI rather than the database, because neither is an
INSERT: answering a blocked ticket appends the note, clears the escalation and
puts the ticket back in the queue, and filing one picks a slug, a branch name, a
worker model and a place in the queue. Those sequences are the other program's
to define, and copying them here would mean maintaining them twice.

Absent queue, absent CLI, locked database: all of those are an empty wall, not
an error. Most machines running this daemon have never heard of ustabasi.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sqlite3
import subprocess
import time
from pathlib import Path
from typing import Callable

from . import secrets
from .processes import owned

# Both are overridable so a second install, or a test, can point elsewhere.
STATE_DIR = Path(os.environ.get("USTABASI_STATE_DIR") or (Path.home() / "projects" / ".ustabasi")).expanduser()
CLI = Path(os.environ.get("USTABASI_CLI") or (Path.home() / "projects" / "ustabasi" / "bin" / "ustabasi")).expanduser()

DB_PATH = STATE_DIR / "ustabasi.db"
HEARTBEAT = STATE_DIR / "supervisor.heartbeat"

# A note long enough to be a card rewrite is a new ticket, not a note.
MAX_NOTE = 2000

# How long a worktree's git reading is reused. The wall re-reads every few
# seconds and a worker commits every few minutes, so a fresh read per poll
# would be dozens of processes an hour for an answer that has not changed.
GIT_TTL = 20.0

# Long enough to say something, short enough to fit on a card next to it.
MAX_SUBJECT = 160

# The queue writes one of these when it hands a ticket to a worker, a check or
# a verifier: "worker round 2 pid 5880 model … account …". The round in there is
# how the wall knows when the current round began, which the tickets table does
# not record.
START_ROUND = re.compile(r"\bround (\d+)\b")

_git_cache: dict[tuple[str, str], tuple[float, dict | None]] = {}


def available() -> bool:
    return DB_PATH.exists()


def _connect() -> sqlite3.Connection:
    # Read-only and short-lived: the supervisor writes to this file every few
    # minutes and must never wait on a panel that left a transaction open.
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=2.0)
    conn.row_factory = sqlite3.Row
    return conn


def _git(worktree: str | None, base: str | None) -> dict | None:
    """What the worker has actually committed on the branch, or None.

    None covers every way there is nothing to say — a ticket that never got a
    worktree, a worktree that has been removed, a branch with no commits on it
    yet — because a card with no commit line reads better than a card saying
    N/A. Merges are left out: a `main` merged into the branch is not a thing
    the worker did, and it makes a poor "last commit" line.
    """
    if not worktree:
        return None
    key = (worktree, base or "main")
    hit = _git_cache.get(key)
    now = time.monotonic()
    if hit and now - hit[0] < GIT_TTL:
        return hit[1]

    out = None
    if Path(worktree).is_dir():
        try:
            proc = subprocess.run(
                ["git", "-C", worktree, "log", "--no-merges", "--format=%s",
                 f"{base or 'main'}..HEAD"],
                capture_output=True, text=True, timeout=5,
            )
            if proc.returncode == 0:
                lines = [l.strip() for l in proc.stdout.splitlines() if l.strip()]
                if lines:
                    out = {"commits": len(lines), "subject": lines[0][:MAX_SUBJECT]}
        except (OSError, subprocess.SubprocessError):
            out = None
    _git_cache[key] = (now, out)
    return out


def _project(repo: str, project_for: Callable[[str], str | None] | None) -> str | None:
    """The readable name of the project a ticket works on.

    Falls back to the folder name, which is what the path says when the policy
    has nothing to say about it — a repository outside the allowed roots, or a
    root itself.
    """
    name = project_for(repo) if (project_for and repo) else None
    return name or (Path(repo).name if repo else None)


def _round_start(starts: list[tuple[float, int]], round_no: int, started_at) -> float | None:
    """When the round the ticket is in began.

    A round can be started several times — a worker that hit a usage limit is
    picked up again by the next tick — so it is the *first* start of this round
    that answers "how long has this round been going", not the last one.

    Round one began when the ticket did, and that is the only round `started_at`
    answers for. A later round with no hand-over of its own has not begun: the
    verifier sent it back and it is waiting for a free slot. Answering that with
    `started_at` would put hours on a round that has not started — which is the
    exact misreading this figure exists to stop — so it goes unanswered instead.
    """
    mine = [ts for ts, r in starts if r == round_no]
    if mine:
        return min(mine)
    return float(started_at) if started_at and round_no <= 1 else None


def _col(row: sqlite3.Row, name: str):
    """A column this daemon would like but does not own the schema for."""
    try:
        return row[name]
    except IndexError:
        return None


def _json(raw, default):
    if not raw:
        return default
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return default


def _ticket(row: sqlite3.Row, last_event: dict | None,
            starts: list[tuple[float, int]], project: str | None,
            steps: list[dict], git: bool = True,
            merged: str | None = None,
            depends_status: str | None = None) -> dict:
    card = _json(row["card"], {})
    verdict = _json(row["verdict"], None)
    notes = _json(row["notes"], [])
    return {
        "id": row["id"],
        "title": row["title"],
        # A ticket put aside (`ustabasi hold`) is, for every reader that only
        # knows the older statuses, a queued one that does not start: `held`
        # says why. `paused` says the same and nothing else, and is what puts
        # its card in the backlog (`divan.column_for`): the daemon also marks a
        # blocked ticket `held` while Hermes has its question (`server._holds`),
        # and that card stays where it is.
        "status": "queued" if row["status"] == "held" else row["status"],
        "held": row["status"] == "held",
        "paused": row["status"] == "held",
        "stage": row["stage"],
        "round": row["round"],
        "repo": row["repo"],
        # The project this ticket is work on, which is not always the folder:
        # a ticket in babysee/app belongs to babysee. The wall groups by it.
        "project": project,
        "branch": row["branch"],
        # The branch it lands on, and any separate branch it started from. A
        # production request's ticket starts from the request's own branch while
        # landing on main, which is how the board knows it is private (`divan.request_of_base`).
        "base": _col(row, "base_branch") or "",
        "from_branch": card.get("from_branch") or "",
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "started_at": row["started_at"],
        "round_started_at": _round_start(starts, row["round"], row["started_at"]),
        "finished_at": row["finished_at"],
        # Where it stands in the queue's order: picked `ORDER BY priority, id`,
        # lowest first. A board that lets a person put Queued in order draws it
        # in this order and says the new one with `prioritise`. Null from a
        # queue too old to keep one.
        "priority": _col(row, "priority"),
        # The three things the queue passes a queued ticket over for
        # (`hold_reason` in its supervisor): a ticket it waits for, a time the
        # worker asked to be woken at, and a lane another ticket holds. Read so
        # a card asked to start can say why it does not. Null where the queue
        # keeps none.
        "depends_on": _col(row, "depends_on"),
        "depends_status": depends_status,
        "wake_at": _col(row, "wake_at"),
        "lane": _col(row, "lane"),
        # One `git log` per worktree, and that is a subprocess: twenty-five
        # tickets is seconds, not milliseconds. Whoever is only reading statuses
        # asks for it to be left out (see `snapshot`).
        "git": _git(_col(row, "worktree"), _col(row, "base_branch")) if git else None,
        "goal": card.get("goal") or "",
        # The description a person reads, in a person's words — three or four
        # plain sentences saying what the work is. Separate from `goal` on
        # purpose: a goal is written for a worker and is full of paths and
        # commands, and a board that showed it as the card's face showed code
        # where it had promised English. A ticket filed without one falls back
        # to the opening of the goal, which is better than an empty box and
        # worse than a sentence somebody wrote.
        "summary": card.get("summary") or "",
        "done_criteria": card.get("done_criteria") or [],
        # The command that proves it. Read all along and drawn nowhere until
        # the panel could rewrite a card: an editor that cannot see this field
        # is an editor that clears it.
        "verify_cmd": card.get("verify_cmd") or "",
        "escalation": row["escalation"] or "",
        # The question as the owner reads it: plain words, no paths or commands.
        # When the queue kept one apart (`ask`, from 6 Oct 2026) the escalation
        # is the technical record behind it; a queue too old to have the column
        # leaves this empty and the escalation is the question, as before.
        "ask": (row["ask"] if "ask" in row.keys() else None) or "",
        "verdict": verdict,
        "notes": notes[-6:],
        "note_count": len(notes),
        "last_event": last_event,
        # How the work reached the base, when the queue's events say it did:
        # "merged into main (4dd999f)", "merged by hand (4dd999f)". Read apart
        # from the last event because a merge is rarely the last thing written —
        # the worktree being cleaned or a delivery being queued comes after it.
        "merged": merged,
        # Which steps the ticket has been through and which one it is on, read
        # out of the events. Nothing else answers "what is it doing now" —
        # `stage` and `round` say where it is, not how it got there.
        "steps": steps,
        # Whether the queue merges it once the verifier passes it. Not one it
        # ends done with its branch kept, for a person to merge or drop: a
        # comparison run (`"merge": false`, `ustabasi add --no-merge`), the
        # same ticket on another engine beside it, or a card saying `no-merge`.
        "merges": not (card.get("merge") is False or "no-merge" in (card.get("allowed") or [])),
        "comparison": card.get("merge") is False,
    }


CLOSED = ("done", "cancelled")
CLOSED_LIMIT = 30


def trim_closed(snap: dict, limit=None) -> dict:
    """The snapshot with every open ticket and only the newest `limit`
    finished ones, by when they finished. The order of what is kept is the
    snapshot's own. A limit that is not a whole number is the default."""
    try:
        keep = max(0, int(limit)) if limit is not None else CLOSED_LIMIT
    except (TypeError, ValueError):
        keep = CLOSED_LIMIT
    tickets = snap.get("tickets") or []
    closed = [t for t in tickets if t.get("status") in CLOSED]
    newest = sorted(closed, key=lambda t: t.get("finished_at") or t.get("updated_at") or 0,
                    reverse=True)[:keep]
    kept = {id(t) for t in newest}
    return {**snap,
            "tickets": [t for t in tickets if t.get("status") not in CLOSED or id(t) in kept],
            "closed_total": len(closed)}


#: The events that open or close a step (`_steps`), as SQL.
STEP_KINDS = ("'start', 'check', 'report', 'done', 'failed', 'blocked',"
              " 'cancelled', 'requeue', 'stuck', 'crash', 'limit'")


def ticket_steps(ticket_id: int) -> list[dict]:
    """One ticket's steps, oldest first, exactly as `snapshot` reports them on
    that ticket — read from the queue when asked, never copied anywhere. Empty
    where there is no queue or no such ticket."""
    if not available():
        return []
    with _connect() as conn:
        row = conn.execute("SELECT status FROM tickets WHERE id=?",
                           (int(ticket_id),)).fetchone()
        if row is None:
            return []
        events = conn.execute(
            "SELECT ticket_id, ts, kind, msg FROM events "
            f"WHERE ticket_id=? AND kind IN ({STEP_KINDS}) ORDER BY id",
            (int(ticket_id),)).fetchall()
    return _steps(events, row["status"])


def tickets_by_base() -> dict[str, list[int]]:
    """Every ticket's number, oldest first, under the branch it starts from.
    A production request's ticket names the request's own branch as
    `from_branch` (or `base_branch` on older tickets), which links it to that
    request (`golive`)."""
    out: dict[str, list[int]] = {}
    if available():
        with _connect() as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(tickets)")}
            has_card = "card" in cols
            sql = "SELECT id, base_branch, card FROM tickets ORDER BY id" if has_card else "SELECT id, base_branch FROM tickets ORDER BY id"
            for row in conn.execute(sql):
                start = ""
                if has_card and row["card"]:
                    try:
                        start = str((json.loads(row["card"]) or {}).get("from_branch") or "")
                    except (TypeError, ValueError, AttributeError):
                        start = ""
                key = start or row["base_branch"] or ""
                out.setdefault(key, []).append(row["id"])
    return out


def snapshot(project_for: Callable[[str], str | None] | None = None,
             git: bool = True) -> dict:
    """Everything the wall draws, in one read.

    `project_for` names the project a repository path belongs to — the daemon's
    own path policy answers that, and it is the same answer chat titles get, so
    a ticket and a chat about the same work are filed under the same name.

    `git=False` leaves out what has landed on each branch, which is the only
    part of this that is not a database read: a `git log` per worktree, one
    subprocess each, and twenty-five tickets took three and a half seconds of a
    poll's four. The board's mirror does not draw commits — it reads statuses —
    so the request behind a dashboard asks without it and comes back in
    milliseconds. The wall itself still asks for everything.
    """
    if not available():
        return {"available": False, "tickets": [], "queue": {}}
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM tickets ORDER BY id").fetchall()
        # One query for the whole wall rather than one per tile: the newest
        # event of every ticket, which is the line each tile shows.
        events = conn.execute(
            "SELECT e.ticket_id, e.ts, e.kind, e.msg FROM events e "
            "JOIN (SELECT ticket_id, MAX(id) AS id FROM events GROUP BY ticket_id) m "
            "ON e.id = m.id"
        ).fetchall()
        # And the stage history: every event that opens or closes a step, for
        # the round figure and for the checklist an opened ticket draws. There
        # are a few dozen of these per ticket in total, ever, and they are read
        # in one query for the whole wall rather than one per ticket.
        history = conn.execute(
            "SELECT ticket_id, ts, kind, msg FROM events "
            f"WHERE kind IN ({STEP_KINDS}) ORDER BY id"
        ).fetchall()
        # And the newest merge event of every ticket, for whether its work is
        # in the base: a finished ticket says so on the Work page.
        merges = conn.execute(
            "SELECT e.ticket_id, e.msg FROM events e "
            "JOIN (SELECT ticket_id, MAX(id) AS id FROM events WHERE kind = 'merge'"
            " GROUP BY ticket_id) m ON e.id = m.id"
        ).fetchall()
        meta = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM meta").fetchall()}
    merged = {}
    for e in merges:
        line = (e["msg"] or "").split("\n", 1)[0].strip()
        if line.startswith("merged "):
            merged[e["ticket_id"]] = line[:MAX_STEP_NOTE]
    last = {e["ticket_id"]: {"ts": e["ts"], "kind": e["kind"], "msg": e["msg"]} for e in events}
    starts: dict[int, list[tuple[float, int]]] = {}
    by_ticket: dict[int, list[sqlite3.Row]] = {}
    for h in history:
        by_ticket.setdefault(h["ticket_id"], []).append(h)
        if h["kind"] != "start":
            continue
        m = START_ROUND.search(h["msg"] or "")
        if m:
            starts.setdefault(h["ticket_id"], []).append((h["ts"], int(m.group(1))))

    try:
        tick = HEARTBEAT.stat().st_mtime
    except OSError:
        tick = None

    paused = meta.get("paused_until")
    low = meta.get("disk_low_since")
    slots = _queue_config().get("slots")
    status_by_id = {
        r["id"]: ("queued" if r["status"] == "held" else r["status"])
        for r in rows
    }
    return {
        "available": True,
        "tickets": [
            _ticket(r, last.get(r["id"]), starts.get(r["id"], []),
                    _project(r["repo"], project_for),
                    _steps(by_ticket.get(r["id"], []), r["status"]), git,
                    merged.get(r["id"]),
                    None if not _col(r, "depends_on")
                    else status_by_id.get(_col(r, "depends_on"), "missing"))
            for r in rows
        ],
        "queue": {
            "last_tick": tick,
            "paused_until": float(paused) if paused else None,
            # Since when the disk gate has held every start (`disk_gate`), and
            # how many tickets may run at once: the two other reasons a ticket
            # first in line does not start. Null where there is nothing to say.
            "disk_low_since": float(low) if low else None,
            "slots": int(slots) if isinstance(slots, int) and slots > 0 else None,
        },
    }


#: How long the CLI is given to answer. `add` writes one row and prints a line;
#: anything slower than this is a database somebody else is holding open.
CLI_TIMEOUT = 20
#: …and for every command that changes a ticket the supervisor may be working
#: on (hold, release, note, cancel, restart, delete, edit, priority): each waits
#: for a running pass to end before it reads the ticket (the CLI's `_after_tick`,
#: two minutes at most), so a pass that is busy merging or pushing is waited out
#: instead of the command being stopped half way.
HOLD_TIMEOUT = 150


async def _cli(*args: str, stdin: str | None = None, timeout: float | None = None) -> str:
    """Run the queue's CLI and hand back what it said, or raise what it said. `CLI_TIMEOUT`
    unless the command waits for the queue's pass (`HOLD_TIMEOUT`)."""
    if not CLI.exists():
        raise ValueError("ustabasi is not installed on this machine")
    async with owned(
        str(CLI), *args,
        stdin=asyncio.subprocess.PIPE if stdin is not None else None,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
    ) as proc:
        try:
            out, _ = await asyncio.wait_for(
                proc.communicate((stdin or "").encode() if stdin is not None else None),
                timeout=CLI_TIMEOUT if timeout is None else timeout)
        except asyncio.TimeoutError:
            raise ValueError("ustabasi did not answer")
        msg = (out or b"").decode(errors="replace").strip()
        if proc.returncode != 0:
            raise ValueError(msg or "ustabasi refused")
        return msg


# What `add` prints when it has queued something: `#41 queued: the title …`.
QUEUED = re.compile(r"#(\d+)\s+queued\b")


async def add(spec: dict) -> int:
    """File a ticket and hand back the number the queue gave it.

    The spec goes in on stdin as JSON — the CLI's own `--json -` — rather than
    as a dozen flags, because a card's constraints and paths are lists and a
    goal is a paragraph. The number comes back out of the line it prints, which
    is the only thing it says: there is no `--porcelain`, and inventing one on
    the other side of a program this daemon does not own would be a change to
    that program for the convenience of this one.
    """
    # Older CLIs silently ignore unknown JSON fields. A required command-line
    # option makes them refuse before filing, rather than duplicate a ticket
    # when Plane retries after losing the reply or its local checkpoint.
    required = ("--require-idempotency",) if spec.get("idempotency_key") else ()
    out = await _cli("add", "--json", "-", *required,
                     stdin=json.dumps(spec, ensure_ascii=False))
    m = QUEUED.search(out)
    if not m:
        raise ValueError(out or "ustabasi queued nothing")
    return int(m.group(1))


async def note(ticket_id: int, text: str) -> dict:
    """Answer a ticket. The CLI owns what that means; we only report back."""
    text = (text or "").strip()
    if not text:
        raise ValueError("empty note")
    if len(text) > MAX_NOTE:
        raise ValueError("note too long")
    return {"ok": True, "message": await _cli("note", str(int(ticket_id)), text, timeout=HOLD_TIMEOUT)}


async def cancel(ticket_id: int) -> dict:
    """Stop a ticket. A running one is killed with its process group."""
    return {"ok": True, "message": await _cli("cancel", str(int(ticket_id)), timeout=HOLD_TIMEOUT)}


async def hold(ticket_id: int) -> dict:
    """Put a ticket aside until `release`. A running one is stopped."""
    return {"ok": True, "message": await _cli("hold", str(int(ticket_id)), timeout=HOLD_TIMEOUT)}


async def release(ticket_id: int) -> dict:
    """Let a held ticket go on where it was. One that is not held stays as it is."""
    return {"ok": True, "message": await _cli("release", str(int(ticket_id)), timeout=HOLD_TIMEOUT)}


async def restart(ticket_id: int) -> dict:
    """Put a stopped or finished ticket back in the queue."""
    return {"ok": True, "message": await _cli("restart", str(int(ticket_id)), timeout=HOLD_TIMEOUT)}


async def delete(ticket_id: int, force: bool = False) -> dict:
    """Take a ticket off the queue for good.

    The queue keeps a branch that has work nobody merged unless `force` says
    otherwise — commits are the one thing here that cannot be written again.
    """
    args = ["delete", str(int(ticket_id))] + (["--force"] if force else [])
    return {"ok": True, "message": await _cli(*args, timeout=HOLD_TIMEOUT)}


async def edit(ticket_id: int, *, title: str | None = None, goal: str | None = None,
               done_criteria: list[str] | None = None,
               verify_cmd: str | None = None) -> dict:
    """Rewrite what a ticket asks for. Refused while somebody is working on it."""
    args = ["edit", str(int(ticket_id))]
    if title is not None:
        args += ["--title", title]
    if goal is not None:
        args += ["--goal", goal]
    if verify_cmd is not None:
        args += ["--verify", verify_cmd]
    if done_criteria is not None:
        args += ["--criteria", *done_criteria]
    return {"ok": True, "message": await _cli(*args, timeout=HOLD_TIMEOUT)}


async def prioritise(ticket_id: int, priority: int = 1) -> dict:
    """Put this ticket in front of the others that are waiting.

    What a drag into In Progress means for a card the queue already holds. The
    queue decides when a ticket actually starts — there are only so many slots
    — so the honest thing a finger can do is say which one is next, and this is
    the queue's own word for that (`priority`, picked `ORDER BY priority, id`).

    A ticket that is running, finished or cancelled is refused by the CLI, and
    the refusal comes back as the sentence it printed.
    """
    return {"ok": True,
            "message": await _cli("priority", str(int(ticket_id)), str(int(priority)),
                                  timeout=HOLD_TIMEOUT)}


# ── the stage and round history a ticket has been through ────────────────────
#
# The tickets table holds the round the ticket is in *now* and nothing about how
# it got there. The events table holds the rest: every hand-over to a worker, a
# check or a verifier, and everything that ended one. Read in time order those
# events are a checklist — which steps are behind it, which one it is on, and
# which of the ones behind it were turned down.

# `worker round 1 pid 26328 model claude-opus-5 account main engine claude`,
# which is the queue writing to its own log. Every field after the round is
# optional: an older queue wrote fewer of them, and a step with no pid is still
# a step. The engine is the tool the run went through: `claude`, or `gemini`
# for a run through Antigravity on a Gemini account.
START_LINE = re.compile(
    r"^\s*(\w+)\s+round\s+(\d+)"
    r"(?:.*?\bpid\s+(\d+))?"
    r"(?:.*?\bmodel\s+(\S+))?"
    r"(?:.*?\baccount\s+(\S+))?"
    r"(?:.*?\bengine\s+(\S+))?"
)


def _engine(said: str | None, model: str | None) -> str | None:
    """The engine a run went through: the queue's word for it, or, from a queue
    that wrote none, what its model id says (`claude-…`, `gemini-…`). None
    where neither says (a check, a model id of neither family, or a Gemini run
    on agy's default model from before engines were written): a step carries
    no key it has nothing to say with."""
    if said and said != "-":
        return said
    for engine in ("claude", "gemini"):
        if (model or "").startswith(f"{engine}-"):
            return engine
    return None

# What ended the step that was running, in the word the checklist marks it with.
# `ok` is a step that did what it was for; `rejected` is a verifier sending the
# work back; `stopped` is a step that did not get to finish — killed for being
# silent, out of usage, crashed.
ENDED_BY = {
    "report": "ok", "done": "ok", "check": "ok",
    "requeue": "rejected",
    "blocked": "blocked", "failed": "failed", "cancelled": "cancelled",
    "stuck": "stopped", "crash": "stopped", "limit": "limited",
}

# One line of why a step ended, next to the mark. A report is thousands of
# characters and this is a line on a checklist.
MAX_STEP_NOTE = 120

# The `check` events that say how a check came out, and the mark each gives.
# The queue writes other `check` events too — a check waiting for the build or
# check lock, getting it, a rerun it is not counting — and none of those is a
# result: a check that has not run yet is not one that passed, and "retried
# once, not counted" is not one that failed.
CHECK_RESULTS = (
    (re.compile(r"^verify_cmd passed\b|^no verify_cmd\b|\btaken as passed\b"), "ok"),
    (re.compile(r"^verify_cmd failed\b|\bhandled as a failed check\b"), "failed"),
)


def _check_result(msg: str) -> str | None:
    """How the check came out, when this `check` event says; None when it says
    something else about the check."""
    for pattern, outcome in CHECK_RESULTS:
        if pattern.search(msg):
            return outcome
    return None


def _steps(events: list[sqlite3.Row], status: str) -> list[dict]:
    """The ticket's steps, oldest first, each with how it ended.

    A step is opened by the hand-over that started it and closed by whatever
    came next — its own report, the verifier's verdict, a usage limit, or simply
    the next hand-over. The one left open at the end is the one running now, and
    only if the ticket says it is running: a ticket that stopped between two
    events is not still working, it is stopped.
    """
    out: list[dict] = []

    def step(**kw) -> dict:
        # Nothing but what there is to say. A step is a handful of fields and a
        # wall of twenty tickets has a hundred of them, so the halves that are
        # always null — the pid of a check, the outcome of the one still
        # running — are left out rather than sent as null a hundred times.
        return {k: v for k, v in kw.items() if v not in (None, "")}

    def close(ts: float, outcome: str, note: str = "") -> None:
        if out and "ended_at" not in out[-1]:
            out[-1]["ended_at"] = ts
            out[-1]["outcome"] = outcome
            # Only where it did not simply finish. A step that did what it was
            # for needs no line explaining itself, and the line there would be
            # is the opening of a report the ticket already carries.
            if note and outcome != "ok":
                out[-1]["note"] = note

    for ev in events:
        kind = ev["kind"]
        msg = ev["msg"] or ""
        line = secrets.mask(msg).split("\n", 1)[0].strip()[:MAX_STEP_NOTE]
        if kind == "start":
            m = START_LINE.match(msg)
            if not m:
                continue
            close(ev["ts"], "stopped")
            model = None if m.group(4) == "-" else m.group(4)
            out.append(step(
                stage=m.group(1), round=int(m.group(2)), at=ev["ts"],
                pid=int(m.group(3)) if m.group(3) else None,
                # The queue writes a dash for the ones a check has none of.
                model=model,
                account=None if m.group(5) == "-" else m.group(5),
                engine=_engine(m.group(6), model),
            ))
        elif kind == "check":
            # The check's own words on how it went. It is usually a step that
            # was handed out like any other and is already open, in which case
            # this closes it; where there is no verify_cmd the queue writes
            # only this one event, and then it is the whole step. Any other
            # line about the check is not a step at all.
            outcome = _check_result(msg.strip())
            if outcome is None:
                continue
            if out and "ended_at" not in out[-1] and out[-1]["stage"] == "check":
                close(ev["ts"], outcome, line)
                continue
            close(ev["ts"], "ok")
            out.append(step(
                stage="check", round=out[-1]["round"] if out else 1,
                at=ev["ts"], ended_at=ev["ts"], outcome=outcome, note=line,
            ))
        elif kind in ENDED_BY:
            close(ev["ts"], ENDED_BY[kind], line)

    # The step left open is the one running now — but only on a ticket that
    # says it is running. One left open on a ticket that is not is a step that
    # stopped without the queue getting to write down why.
    if out and "ended_at" not in out[-1] and status != "running":
        out[-1]["outcome"] = "stopped"
    return out


# ── a run's own log, read a page at a time ───────────────────────────────────
#
# Every run writes the model's stream-json to `<run_dir>/stdout.log`: one JSON
# object a line, append-only, and hundreds of kilobytes by the time a worker is
# finished. What a reader wants is a chat — what the agent said, what it is
# doing right now — and what a phone can be sent is a few tens of kilobytes at a
# time, so this hands out pages of it and remembers the place with a cursor.
#
# The cursor is `<run>:<byte offset>`: the run directory's own name, so that a
# cursor from the previous round cannot be read as an offset into this one, and
# an offset, because the file only ever grows. No path in it — the run directory
# is under this machine's home and that is nobody's business on a phone.

#: How many records one answer carries, and how many bytes of them.
MAX_RUN_EVENTS = 80
MAX_RUN_BYTES = 48_000

#: How far back a first open looks, and how far behind a reader is allowed to
#: fall before being moved up to the end rather than reading its way there.
RUN_TAIL_BYTES = 256_000

#: What one record is allowed to carry of a block that has no size limit of its
#: own. A tool result is a whole file; a thought is a paragraph nobody asked
#: for; and either of them whole would be the page budget on its own.
MAX_RUN_TEXT = 6000
MAX_RUN_THINKING = 2000
MAX_RUN_RESULT = 2000
MAX_RUN_INPUT_VALUE = 400
MAX_RUN_INPUT = 1400


def _cut(text, n: int) -> tuple[str, bool]:
    s = text if isinstance(text, str) else ("" if text is None else str(text))
    return (s[:n], True) if len(s) > n else (s, False)


def _tool_input(raw) -> tuple[dict, bool]:
    """A tool's arguments, small enough to be a line on a screen.

    The reader needs the name of the thing it was called on — a path, a command,
    a pattern — and never the 300 lines of a file being written. So every string
    is cut to a line's worth and the whole is cut again, because a call can have
    a dozen of them.
    """
    if not isinstance(raw, dict):
        return {}, False
    out: dict = {}
    clipped = False
    total = 0
    for key, val in raw.items():
        if isinstance(val, str):
            val, cut = _cut(val, MAX_RUN_INPUT_VALUE)
            clipped = clipped or cut
        elif not isinstance(val, (int, float, bool, type(None))):
            val, cut = _cut(json.dumps(val, default=str), MAX_RUN_INPUT_VALUE)
            clipped = clipped or cut
        size = len(str(val)) + len(key) + 4
        if total + size > MAX_RUN_INPUT:
            clipped = True
            continue
        total += size
        out[key] = val
    return out, clipped


def _result_text(content) -> tuple[str, bool]:
    """What a tool answered, as text. The CLI writes a string for most tools and
    a list of blocks for the ones that can answer with an image."""
    if isinstance(content, list):
        parts = [b.get("text", "") for b in content
                 if isinstance(b, dict) and b.get("type") == "text"]
        content = "\n".join(p for p in parts if p)
    return _cut(content, MAX_RUN_RESULT)


def _records(line: str) -> list[dict]:
    """One line of the log, as the records a reader is built out of.

    Everything keeps its own kind, including the kinds nobody wants to read: a
    hook firing and a rate-limit warning are two bytes each here and are dropped
    by the client, which is where "what is worth showing" is decided. A line
    that is not JSON at all is a record too — the CLI writes the odd warning to
    the same stream and swallowing it would make a gap nobody could explain.
    """
    try:
        d = json.loads(line)
    except (ValueError, TypeError):
        return [{"k": "other", "type": "unparsable"}]
    if not isinstance(d, dict):
        return [{"k": "other", "type": "unparsable"}]

    kind = d.get("type")
    if kind in ("assistant", "user"):
        blocks = (d.get("message") or {}).get("content")
        if isinstance(blocks, str):
            blocks = [{"type": "text", "text": blocks}]
        out: list[dict] = []
        for b in blocks or []:
            if not isinstance(b, dict):
                continue
            bt = b.get("type")
            if bt == "text":
                text, cut = _cut(b.get("text"), MAX_RUN_TEXT)
                out.append({"k": "text", "text": text, **({"clipped": True} if cut else {})})
            elif bt == "thinking":
                text, cut = _cut(b.get("thinking"), MAX_RUN_THINKING)
                out.append({"k": "thinking", "text": text, **({"clipped": True} if cut else {})})
            elif bt == "tool_use":
                args, cut = _tool_input(b.get("input"))
                out.append({"k": "tool", "id": b.get("id"), "name": b.get("name") or "",
                            "input": args, **({"clipped": True} if cut else {})})
            elif bt == "tool_result":
                text, cut = _result_text(b.get("content"))
                out.append({"k": "result", "id": b.get("tool_use_id"), "text": text,
                            "error": bool(b.get("is_error")),
                            **({"clipped": True} if cut else {})})
        return out
    if kind == "system":
        return [{"k": "system", "subtype": d.get("subtype") or ""}]
    if kind == "result":
        usage = d.get("usage") or {}
        return [{"k": "done", "error": bool(d.get("is_error")),
                 "subtype": d.get("subtype") or "",
                 "duration_ms": d.get("duration_ms") or d.get("duration_api_ms"),
                 "cost": d.get("total_cost_usd"),
                 "output_tokens": usage.get("output_tokens")}]
    return [{"k": "other", "type": str(kind or "")}]


def _run_row(ticket_id: int) -> sqlite3.Row | None:
    with _connect() as conn:
        return conn.execute("SELECT * FROM tickets WHERE id = ?", (int(ticket_id),)).fetchone()


def _parse_cursor(cursor) -> tuple[str, int]:
    """`<run>:<offset>`, or nothing at all — a cursor this side did not write is
    a first open rather than an error."""
    if not isinstance(cursor, str) or ":" not in cursor:
        return "", 0
    run, _, off = cursor.rpartition(":")
    try:
        return run, max(0, int(off))
    except ValueError:
        return "", 0


#: Which records the page budget is spent on. A hook firing and a rate-limit
#: warning are forty bytes each and are dropped by the client, so counting them
#: would mean a page of eighty records with three sentences in it — which is
#: exactly what the tail of a busy log looks like.
def _worth(rec: dict) -> int:
    return 0 if rec["k"] in ("system", "other") else 1


def _page(fh, start: int, end: int, newest: bool) -> tuple[list[dict], int, bool]:
    """The records between two offsets, up to what one answer carries.

    `newest` is a first open, which wants the end of the file the way opening a
    chat does: the whole window is parsed and the *last* records of it are kept.
    Every other read is a reader moving forward, and takes the first ones.
    """
    fh.seek(start)
    raw = fh.read(max(0, end - start))
    # Only whole lines: the last one may still be being written.
    cut = raw.rfind(b"\n")
    if cut < 0:
        return [], start, False
    lines = raw[:cut].split(b"\n")

    events: list[dict] = []
    size = 0
    kept = 0
    at = start
    truncated = False
    if newest:
        for line in reversed(lines):
            text = line.decode("utf-8", "replace").strip()
            if not text:
                continue
            got = _records(text)
            if not got:
                continue
            cost = sum(len(json.dumps(r, default=str)) for r in got)
            worth = sum(_worth(r) for r in got)
            if events and (kept + worth > MAX_RUN_EVENTS or size + cost > MAX_RUN_BYTES):
                truncated = True
                break
            events = got + events
            size += cost
            kept += worth
        return events, start + cut + 1, truncated

    for line in lines:
        at += len(line) + 1
        text = line.decode("utf-8", "replace").strip()
        if not text:
            continue
        got = _records(text)
        if not got:
            continue
        cost = sum(len(json.dumps(r, default=str)) for r in got)
        worth = sum(_worth(r) for r in got)
        if events and (kept + worth > MAX_RUN_EVENTS or size + cost > MAX_RUN_BYTES):
            truncated = True
            at -= len(line) + 1
            break
        events.extend(got)
        size += cost
        kept += worth
    return events, at, truncated


#: What a worker leaves for a person to look at, in the run directory it left
#: it in (`USTABASI_SHOTS`). Pictures only: this is a folder an agent writes
#: into, and anything else in it is not something to hand a browser.
SHOT_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".gif")

#: Enough of them to say what a screen looks like. A worker that wrote fifty is
#: one whose ticket is about something else.
MAX_SHOTS = 12


def _shots(run_dir: str | None) -> list[dict]:
    """The pictures this run left, oldest first.

    A ticket that changes a screen is finished when the screen is right, and
    "it is right" is a picture rather than a sentence. The queue gives every
    run a folder for them and the prompt asks for the finished state; this is
    the reading of it — the path, so the panel can ask for the file over the
    same route everything else on disk comes through, and the name, which is
    what the worker called the screen.
    """
    if not run_dir:
        return []
    folder = Path(run_dir) / "shots"
    try:
        found = [p for p in folder.iterdir()
                 if p.is_file() and p.suffix.lower() in SHOT_SUFFIXES]
    except OSError:
        return []
    out = []
    for p in sorted(found, key=lambda x: x.stat().st_mtime)[:MAX_SHOTS]:
        try:
            st = p.stat()
        except OSError:
            continue
        out.append({"path": str(p), "name": p.stem, "at": st.st_mtime, "size": st.st_size})
    return out


def run(ticket_id: int, cursor=None) -> dict:
    """A page of what the agent on this ticket has printed.

    Answers the same shape whatever the state of the queue, because every one of
    these is a thing the reader has to be told apart from the others: no queue on
    this computer, no such ticket, a ticket that has never been handed to
    anybody, a run whose directory has been cleared away, and a run that is
    simply quiet right now.
    """
    if not available():
        return {"available": False, "reason": "no_queue", "events": [],
                "cursor": None, "live": False, "caught_up": True, "shots": []}
    row = _run_row(ticket_id)
    if row is None:
        return {"available": True, "reason": "no_ticket", "events": [],
                "cursor": None, "live": False, "caught_up": True, "shots": []}

    run_dir = _col(row, "run_dir")
    if not run_dir:
        return {"available": True, "reason": "never_run", "events": [],
                "cursor": None, "live": False, "caught_up": True, "shots": []}
    path = Path(run_dir) / "stdout.log"
    name = Path(run_dir).name
    # The run is over the moment the queue writes its exit code, whatever the
    # ticket says: a ticket can sit in `running` between a worker finishing and
    # the verifier being handed it.
    finished = (Path(run_dir) / "exit.code").exists()
    live = row["status"] == "running" and not finished

    try:
        size = path.stat().st_size
    except OSError:
        return {"available": True, "reason": "no_log", "events": [], "run": name,
                "cursor": None, "live": live, "caught_up": True, "shots": _shots(run_dir)}

    want_run, at = _parse_cursor(cursor)
    # A cursor from another run is a cursor for another file. So is one past the
    # end of this one, which is what a truncated or replaced log looks like.
    reset = want_run != name or at > size
    skipped = False
    if reset:
        at = max(0, size - RUN_TAIL_BYTES)
    elif size - at > RUN_TAIL_BYTES:
        # Too far behind to read its way back. Being moved up to the end is the
        # honest answer; reading a phone through 300KB of tool output is not.
        at = size - RUN_TAIL_BYTES
        skipped = True

    newest = reset or skipped
    try:
        with path.open("rb") as fh:
            events, at, truncated = _page(fh, at, size, newest=newest)
    except OSError:
        return {"available": True, "reason": "no_log", "events": [], "run": name,
                "cursor": None, "live": live, "caught_up": True, "shots": _shots(run_dir)}

    return {
        "available": True,
        "reason": "",
        "run": name,
        "events": events,
        "cursor": f"{name}:{at}",
        # A first open, or a reader that was moved up: whatever it had is not
        # continuous with this, so it starts again rather than appending.
        "reset": reset or skipped,
        "live": live,
        # Nothing more to read right now. A page taken off the end left its
        # overflow *behind* it rather than ahead, so it is caught up whatever
        # it dropped; a page read forwards is caught up only if it got there.
        "caught_up": at >= size - 1 and (newest or not truncated),
        "size": size,
        # Whatever this run left for a person to look at. Sent with every page
        # rather than once: a screenshot appears when the work that produced it
        # is finished, which is in the middle of a run and not at the start.
        "shots": _shots(run_dir),
    }


# ── what a ticket has used: time, tokens, cost ───────────────────────────────
#
# The queue records none of this. What it does keep is a folder per ticket with
# a directory per run in it — `runs/<id>-<slug>/r<round>-<stage>-<epoch>` — and
# in each the model's own stream-json, whose closing `result` lines say what
# the session has used. So the figures are read off those, by three rules:
#
#   * a run's time is the run's: from the moment in its directory's name to the
#     moment its `exit.code` was written. Never the ticket's age — a ticket
#     waits in a queue, waits on a person and waits between a worker and its
#     verifier, and none of that is anybody running.
#   * a `result` line's `total_cost_usd` and `modelUsage` are totals for the
#     *session*, and a session outlives a run: round 2 resumes round 1's, and
#     its first line starts where round 1 ended. Adding the lines up would count
#     round 1 twice, so each line is worth what it says **beyond the last one of
#     the same session** — and a session whose totals went down started again
#     from nothing, so that line is worth all of itself.
#   * the `usage` on every streamed `assistant` line is not read at all. It is
#     repeated per block of one message and its output count is whatever had
#     been written when the block was sent; the `result` line is the one figure
#     the provider stands behind.
#
# A run with no `result` line has no figures: null, which is not zero. A run
# that reported nothing used reports zeros, which is not null.

#: `r2-verifier-1791561066`: the round, whose hands it was in, and when.
RUN_DIR = re.compile(r"^r(\d+)-([a-z_]+)-(\d+)$")

#: The stages that are not a model: a shell running the ticket's verify_cmd.
#: They take time and use no tokens, and are not a run that failed to report.
SHELL_STAGES = ("check",)

TOKEN_KEYS = (("input", "inputTokens", "input_tokens"),
              ("output", "outputTokens", "output_tokens"),
              ("cache_read", "cacheReadInputTokens", "cache_read_input_tokens"),
              ("cache_write", "cacheCreationInputTokens", "cache_creation_input_tokens"))

#: A finished run's reading, by its log's path, size and mtime: the file never
#: changes again, and a ticket's page asks every few seconds while one is open.
_usage_cache: dict[str, tuple[tuple[int, int], dict]] = {}


def _num(v) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _result_lines(path: Path) -> dict:
    """What one run's log says was used: its `result` lines, in order, and
    whether the session was paid for by an API key or by a subscription."""
    try:
        st = path.stat()
    except OSError:
        return {"results": [], "key_source": None, "session": ""}
    stamp = (st.st_size, st.st_mtime_ns)
    hit = _usage_cache.get(str(path))
    if hit and hit[0] == stamp:
        return hit[1]

    results: list[dict] = []
    seen: set[str] = set()
    key_source = None
    session = ""
    try:
        with path.open("rb") as fh:
            for raw in fh:
                # Two kinds of line out of thousands, and neither is a big one:
                # looked for as bytes first so the tool output is never parsed.
                if b'"result"' not in raw and b'"init"' not in raw:
                    continue
                try:
                    d = json.loads(raw)
                except (ValueError, TypeError):
                    continue          # the line still being written, among others
                if not isinstance(d, dict):
                    continue
                if d.get("type") == "system" and d.get("subtype") == "init":
                    key_source = d.get("apiKeySource") or key_source
                    session = d.get("session_id") or session
                    continue
                if d.get("type") != "result":
                    continue
                uid = d.get("uuid")
                if isinstance(uid, str) and uid:
                    if uid in seen:
                        continue
                    seen.add(uid)
                models = d.get("modelUsage")
                turn = d.get("usage")
                results.append({
                    "session": d.get("session_id") or "",
                    "cost": _num(d.get("total_cost_usd")),
                    "models": {
                        name: {out: _num(m.get(camel)) or 0.0 for out, camel, _ in TOKEN_KEYS}
                        for name, m in models.items() if isinstance(m, dict)
                    } if isinstance(models, dict) and models else None,
                    "turn": {out: _num(turn.get(snake)) or 0.0 for out, _, snake in TOKEN_KEYS}
                    if isinstance(turn, dict) and turn else None,
                })
    except OSError:
        return {"results": [], "key_source": None, "session": ""}
    got = {"results": results, "key_source": key_source, "session": session}
    _usage_cache[str(path)] = (stamp, got)
    return got


def _mtime(path: Path) -> float | None:
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def _ticket_runs(row: sqlite3.Row) -> list[tuple[Path, int, str, float]]:
    """Every run directory this ticket has, oldest first. Only the ticket's own
    folder is looked in, and only if it is named for this ticket."""
    run_dir = _col(row, "run_dir")
    folder = Path(run_dir).parent if run_dir else None
    slug = _col(row, "slug")
    if folder is None and slug:
        folder = STATE_DIR / "runs" / f"{row['id']}-{slug}"
    if folder is None or not folder.name.startswith(f"{row['id']}-"):
        return []
    out = []
    try:
        for p in folder.iterdir():
            m = RUN_DIR.match(p.name)
            if m and p.is_dir():
                out.append((p, int(m.group(1)), m.group(2), float(m.group(3))))
    except OSError:
        return []
    return sorted(out, key=lambda r: (r[3], r[0].name))


def _run_engine(path: Path) -> tuple[str | None, str | None]:
    """(engine, model) a run went through, off the command the queue started it
    with (`cmd.json`): `gemini` for a run through Antigravity on a Gemini
    account, `claude` for any other, and the `--model` it was given — none for
    a Gemini run left on agy's own default. (None, None) where it cannot be read."""
    try:
        spec = json.loads((path / "cmd.json").read_text())
    except (OSError, ValueError):
        return None, None
    argv = [str(a) for a in spec.get("argv") or []] if isinstance(spec, dict) else []
    env = (spec.get("env") if isinstance(spec, dict) else None) or {}
    engine = "gemini" if env.get("USTABASI_PROVIDER") == "gemini" else "claude"
    model = argv[argv.index("--model") + 1] if "--model" in argv[:-1] else None
    return engine, model


def telemetry(ticket_id: int) -> dict | None:
    """How long this ticket's runs took and what they used, run by run and
    added up. None where there is no queue, no such ticket, or no run of it
    left on disk — nothing to say, which is not the same as nothing used."""
    if not available():
        return None
    row = _run_row(ticket_id)
    if row is None:
        return None
    found = _ticket_runs(row)
    if not found:
        return None

    current = _col(row, "run_dir")
    # What each session had reported by the end of the run before, so a line is
    # only ever worth what it adds.
    seen_cost: dict[str, float] = {}
    seen_tokens: dict[tuple[str, str], dict[str, float]] = {}
    runs: list[dict] = []
    basis: set[str] = set()
    # The last run, by its place in `runs`, whose closing line carried a
    # session's totals: what a run cut off before its own closing line used is
    # in those totals only when a run after it resumed its session and closed.
    last_totals: dict[str, int] = {}

    for index, (path, round_no, stage, started) in enumerate(found):
        ended = _mtime(path / "exit.code")
        live = ended is None and row["status"] == "running" and str(path) == str(current)
        if ended is None and not live:
            # Stopped without the queue getting to write how: the last thing it
            # printed is the last moment anybody knows it was running.
            ended = _mtime(path / "stdout.log")
        shell = stage in SHELL_STAGES
        log = ({"results": [], "key_source": None, "session": ""} if shell
               else _result_lines(path / "stdout.log"))
        if log["key_source"]:
            basis.add("api" if log["key_source"] != "none" else "estimate")

        cost: float | None = None
        tokens: dict[str, float] | None = None
        for r in log["results"]:
            sid = r["session"]
            if r["cost"] is not None:
                before = seen_cost.get(sid, 0.0)
                cost = (cost or 0.0) + (r["cost"] - before if r["cost"] >= before else r["cost"])
                seen_cost[sid] = r["cost"]
            if r["models"] is not None:
                if sid:
                    last_totals[sid] = index
                tokens = tokens or dict.fromkeys((k for k, _, _ in TOKEN_KEYS), 0.0)
                for name, now in r["models"].items():
                    before_m = seen_tokens.get((sid, name))
                    # One model's totals going down is that model starting over.
                    fresh = before_m is None or any(now[k] < before_m[k] for k in now)
                    for k in now:
                        tokens[k] += now[k] if fresh else now[k] - before_m[k]
                    seen_tokens[(sid, name)] = now
            elif r["turn"] is not None:
                # No per-session totals on this line: what the turn itself used.
                tokens = tokens or dict.fromkeys((k for k, _, _ in TOKEN_KEYS), 0.0)
                for k, v in r["turn"].items():
                    tokens[k] += v

        # Which engine and model it ran on: the same ticket is run on Claude and
        # on Gemini side by side to compare them, and this says which was which.
        engine, model_name = (None, None) if shell else _run_engine(path)
        runs.append({
            "run": path.name, "stage": stage, "round": round_no,
            "started_at": started, "ended_at": ended, "live": live,
            "model": not shell, "session": log["session"],
            "engine": engine, "model_name": model_name,
            "tokens": {k: int(v) for k, v in tokens.items()} if tokens is not None else None,
            "cost_usd": round(cost, 6) if cost is not None else None,
        })

    # A run that was cut off before its closing line is not lost if its session
    # was picked up again by a later run that closed: that run's totals carry
    # what the cut-off one had used. A closing line of the same session from an
    # earlier run says nothing about it.
    unreported = sum(1 for i, r in enumerate(runs)
                     if r["model"] and not r["live"] and r["tokens"] is None
                     and not (r["session"] and last_totals.get(r["session"], -1) > i))
    for r in runs:
        del r["session"]
    counted = [r for r in runs if r["tokens"] is not None]
    priced = [r for r in runs if r["cost_usd"] is not None]
    return {
        "runs": runs,
        # The time somebody was actually running: finished runs only. The one
        # still going is added by whoever holds a clock.
        "active_seconds": sum(max(0.0, r["ended_at"] - r["started_at"])
                              for r in runs if r["ended_at"] is not None),
        "tokens": {k: sum(r["tokens"][k] for r in counted) for k, _, _ in TOKEN_KEYS}
        if counted else None,
        "cost_usd": round(sum(r["cost_usd"] for r in priced), 6) if priced else None,
        # `estimate`: no API key behind the session, so the figure is what the
        # same tokens would have cost at list price and nobody was charged it.
        # `api`: an API key paid. `mixed` where a ticket has had both, and null
        # where no run said.
        "cost_basis": (basis.pop() if len(basis) == 1 else "mixed") if basis else None,
        # Model runs that are over and left no figures: their use is in nobody's
        # total, and the page says so rather than showing a total as whole.
        "unreported": unreported,
    }


# ── what the queue told the owner, and what a ticket left behind ───────────

#: How far back the inbox reaches. Older than that is history, not news.
INBOX_LIMIT = 80

#: A report a ticket wrote is named in what it said about itself: a path to a
#: document. Only documents — code is the diff's business, not the report's.
_REPORT_PATH = re.compile(r"(?<![\w:/.~])(?:~/|/)[^\s`'\"()<>\]\[|,;]+?\.(?:md|txt|csv|log|html)\b")

#: A report bigger than this is a dump; the panel shows its opening and says so.
REPORT_BYTES = 200_000


def notifications(after: int = 0, limit: int = INBOX_LIMIT,
                  project_for: Callable[[str], str | None] | None = None) -> dict:
    """What the queue sent, newest first: the same messages Telegram and the
    phone's push got, kept so they can be read again after the push is gone.

    `after` is the newest id the asker has already seen; with it, only what is
    newer comes back. Every text goes through the key mask on the way out — a
    notification quotes workers, and a worker can quote anything.
    """
    if not available():
        return {"available": False, "items": [], "last": 0}
    from . import secrets
    with _connect() as conn:
        rows = conn.execute(
            "SELECT n.id, n.ticket_id, n.ts, n.kind, n.text, t.title, t.repo, t.status, t.card"
            " FROM notifications n LEFT JOIN tickets t ON t.id = n.ticket_id"
            " WHERE n.id > ? ORDER BY n.id DESC LIMIT ?", (int(after or 0), int(limit))).fetchall()
        last = conn.execute("SELECT COALESCE(MAX(id), 0) FROM notifications").fetchone()[0]
    items = []
    for r in rows:
        lines = [ln for ln in secrets.mask(r["text"] or "").splitlines() if ln.strip()]
        # The first line is the headline every path sends ("#111 ✅ … — done");
        # the rest is the body, without the CLI hint the Telegram text ends on.
        body = [ln for ln in lines[1:] if not ln.strip().startswith("ustabasi ")]
        items.append({
            "id": r["id"], "ticket": r["ticket_id"], "ts": r["ts"], "kind": r["kind"],
            "headline": lines[0] if lines else "", "body": "\n".join(body).strip(),
            "title": r["title"] or "", "status": r["status"] or "",
            "project": _project(r["repo"], project_for) if r["repo"] else None,
            # The chat the ticket was filed from; the daemon turns this into
            # `chat`, the one the notification was put in.
            "origin": (_json(r["card"], {}) or {}).get("origin_chat") or None,
        })
    return {"available": True, "items": items, "last": last}


def report(ticket_id: int) -> dict:
    """What a ticket came back with, for a person to read: the worker's own
    summary, the verifier's verdict, and every document the ticket named in
    either — the rotation list, the audit — read here, because those live
    outside the folders the file endpoint serves, and masked, because a report
    about keys is exactly the file that might quote one."""
    from . import secrets
    if not available():
        raise LookupError("no queue")
    with _connect() as conn:
        row = conn.execute("SELECT id, title, status, report, verdict, notes FROM tickets WHERE id=?",
                           (int(ticket_id),)).fetchone()
        sent = [r[0] for r in conn.execute(
            "SELECT text FROM notifications WHERE ticket_id=? ORDER BY id", (int(ticket_id),))]
    if row is None:
        raise LookupError("no such ticket")
    rep = _json(row["report"], {}) or {}
    ver = _json(row["verdict"], {}) or {}
    summary = secrets.mask(str(rep.get("summary") or "")).strip()
    verdict = secrets.mask(str(ver.get("summary") or "")).strip()
    haystack = "\n".join([row["report"] or "", row["verdict"] or "", row["notes"] or "", *sent])
    files, seen = [], set()
    for m in _REPORT_PATH.finditer(haystack):
        p = Path(m.group(0)).expanduser()
        try:
            p = p.resolve()
            if p in seen or not p.is_file():
                continue
            seen.add(p)
            size = p.stat().st_size
            raw = p.read_bytes()[:REPORT_BYTES].decode("utf-8", "replace")
        except OSError:
            continue
        files.append({"path": str(p), "name": p.name, "size": size,
                      "cut": size > REPORT_BYTES, "text": secrets.mask(raw)})
    return {"id": row["id"], "title": row["title"], "status": row["status"],
            "summary": summary, "verdict": ver.get("verdict") or "", "verdict_summary": verdict,
            "files": files}


# ── following a ticket from the chat that filed it ─────────────────────────
#
# Every notification that needs the owner is delivered into a chat. How a
# ticket filed from a chat (`card.origin_chat`) ended wakes that chat
# (`FOLLOW_KINDS`). Anything else — the queue's housekeeping about that ticket,
# or a ticket filed by the CLI, the night watch, triage, another agent, or no
# ticket at all — goes to a Hermes chat the daemon opens for it (server.py,
# `follow_tickets`), so the person answers in a conversation instead of working
# out what a banner wanted.

#: What the queue sends that asks nothing of anybody and opens no chat: a pause
#: it lifts on its own, a nag about a question already put in a chat, the
#: digest of those, an app that was delivered. Everything else is a chat — a
#: ticket done, asking or failed, and every escalation, including kinds added after this was
#: written, which is why this is the list of exceptions and not the rule.
QUIET_KINDS = ("limit", "reminder", "last_call", "digest", "delivered")

_KIND_WORD = {"done": "is done", "blocked": "is asking something", "failed": "failed",
              "ci": "CI is red"}

#: What the chat a ticket was filed from is told: how the ticket ended. The
#: screens draw each as a ticket notice (docs/ticket-notices.md) and know no
#: other kind, so the queue's housekeeping about a ticket (a process it left
#: behind, a checkout it held) goes to a queue chat instead, never into that
#: chat as words the person seems to have written.
FOLLOW_KINDS = frozenset(_KIND_WORD)

#: How a ticket ended, as the owner's bell has it (server.py, `_his_since`).
OUTCOMES = frozenset({"done", "failed"})

#: The owner's accounts a queue chat runs on, in the queue's own priority order
#: (names from `claude_accounts` in the queue's config.json).
NOTICE_ACCOUNTS = tuple(x.strip() for x in (os.environ.get("USTABASI_NOTICE_ACCOUNTS")
                                            or "yakup,bedriyan").split(",") if x.strip())


def wants_chat(kind: str) -> bool:
    """Whether a notification of this kind is something the owner should be told in a chat."""
    return bool(kind) and kind not in QUIET_KINDS


def _queue_config(path: str | None = None) -> dict:
    """The queue's config.json, next to its CLI unless `path` names another;
    empty when there is none."""
    try:
        return json.loads(Path(path or CLI.parent.parent / "config.json").read_text()) or {}
    except (OSError, ValueError):
        return {}


def owner_language() -> str:
    """The language the queue talks to its owner in (`owner_language`), as a code."""
    return str(_queue_config().get("owner_language") or "").strip()


def notice_accounts() -> list[str]:
    """The account folders a queue chat should try, best first.

    The owner's accounts in NOTICE_ACCOUNTS order, as the queue's config names
    them, with the ones the queue knows to be on a usage limit or signed out
    moved to the back — they are still worth a try when nothing else is left.
    Returns the folders' names, which are the daemon's account ids.
    """
    dirs = {str(a.get("name")): Path(str(a.get("dir") or "")).name
            for a in _queue_config().get("claude_accounts") or [] if a.get("dir")}
    meta: dict = {}
    if available():
        try:
            with _connect() as conn:
                meta = dict(conn.execute("SELECT key, value FROM meta WHERE key LIKE 'limit_until:%'"
                                         " OR key LIKE 'auth_lost:%'").fetchall())
        except sqlite3.Error:
            meta = {}
    now = time.time()

    def out(name: str) -> bool:
        try:
            limited = float(meta.get(f"limit_until:{name}") or 0) > now
        except ValueError:
            limited = False
        return limited or bool(meta.get(f"auth_lost:{name}"))

    names = [n for n in NOTICE_ACCOUNTS if dirs.get(n)]
    return [dirs[n] for n in sorted(names, key=out)]


def ticket_brief(ticket_id: int) -> dict | None:
    """What a queue chat needs to know about a ticket: its title, its repo and
    the chat it was filed from, if any."""
    if not available():
        return None
    with _connect() as conn:
        row = conn.execute("SELECT id, title, repo, card FROM tickets WHERE id=?",
                           (int(ticket_id),)).fetchone()
    if row is None:
        return None
    return {"ticket": row["id"], "title": row["title"] or "", "repo": row["repo"] or "",
            "origin": (_json(row["card"], {}) or {}).get("origin_chat") or None}


def followed(after: int) -> tuple[list[dict], int]:
    """What the queue sent the owner, newer than `after`, that belongs in a chat.

    `chat` is the chat the ticket was filed from — `card.origin_chat`, which
    `ustabasi add` writes from the DIVAN_CHAT_ID the daemon puts in every
    agent's environment — or None, when the daemon has to find the ticket a
    chat of its own. Either way, every kind `wants_chat` takes.
    Returns what to deliver and the newest notification id looked at.
    """
    if not available():
        return [], after
    from . import secrets
    with _connect() as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(tickets)")}
        ask = "t.ask" if "ask" in cols else "NULL AS ask"
        escalation = "t.escalation" if "escalation" in cols else "NULL AS escalation"
        rows = conn.execute(
            f"SELECT n.id, n.ticket_id, n.kind, n.text, t.title, t.card, t.repo, {ask}, {escalation}"
            " FROM notifications n LEFT JOIN tickets t ON t.id = n.ticket_id"
            " WHERE n.id > ? ORDER BY n.id", (int(after),)).fetchall()
        last = conn.execute("SELECT COALESCE(MAX(id), 0) FROM notifications").fetchone()[0]
    out = []
    for r in rows:
        chat = (_json(r["card"], {}) or {}).get("origin_chat") or None
        if not wants_chat(r["kind"]):
            continue
        lines = [ln for ln in secrets.mask(r["text"] or "").splitlines() if ln.strip()]
        said = _first_line_news(lines[0] if lines else "", r["title"] or "")
        body = "\n".join([said] * bool(said) + [ln for ln in lines[1:] if not _points_at_queue(ln)])
        # The question as the ticket keeps it. The notification's text is the
        # phone's copy, which drops the context in front of a long question
        # (`notify.escalation_message` in the queue, through its `_tidy`):
        # handed on as it is, the chat got
        # half a question (#276, 23 Dec 2026). Without a plain-words `ask`
        # the record is the question, the order the board reads them in.
        asked = (r["ask"] or r["escalation"] or "").strip() if r["kind"] == "blocked" else ""
        out.append({"id": r["id"], "chat": chat, "ticket": r["ticket_id"], "kind": r["kind"],
                    "title": r["title"] or (lines[0] if lines else ""), "body": body.strip(),
                    "repo": r["repo"] or "",
                    "ask": secrets.mask(asked)})
    return out, max(last, after)


#: `Detail: ustabasi show 7`, the pointer a notification ends on, behind a label in whatever
#: language the queue words it in (`ustabasi/words.py`): a letter-only label, a colon, the command.
_SHOW_POINTER = re.compile(r"^[^\W\d_]+:\s*ustabasi show \d+$")


def _points_at_queue(line: str) -> bool:
    """Whether a line of a notification only tells where to read more: a bare
    `ustabasi ...` command, or `ustabasi show N` behind a label."""
    s = line.strip()
    return s.startswith("ustabasi ") or bool(_SHOW_POINTER.match(s))


def _first_line_news(first: str, title: str) -> str:
    """What the queue's first line says after the ticket's title
    (`#7 🔴 <title> — pushed to main but CI is red: …`): for some kinds that is
    all the news there is. Empty when it is only the status word, or when there
    is no title to read past (a line with no ticket is the head already). The
    queue cuts a long title at 70 characters on some lines."""
    if not title:
        return ""
    cut = next((t for t in (title, title[:70]) if t in first), None)
    if cut is None:
        return ""
    rest = first.split(cut, 1)[1]
    said = rest.split(" — ", 1)[1].strip() if " — " in rest else ""
    return "" if said.lower() in ("done", "blocked", "failed") else said


#: How long a question stays with Hermes at most before the board shows it to
#: the owner, whatever Hermes did with it: the queue's `chat_first_minutes`,
#: whose first reminder comes at the same moment (ustabasi/ustabasi/config.py
#: keeps the same default). A question can never be lost behind a `[SILENT]`
#: that answered nothing.
CHAT_FIRST_MINUTES = 45


def chat_first_minutes() -> float:
    """The queue's `chat_first_minutes`, from the config it runs on: the one
    USTABASI_CONFIG names, the one in its state folder, or the one beside its
    CLI, in that order; CHAT_FIRST_MINUTES where none sets it."""
    for path in (os.environ.get("USTABASI_CONFIG"), STATE_DIR / "config.json", None):
        if path is not None and not str(path).strip():
            continue
        v = _queue_config(str(path) if path is not None else None).get("chat_first_minutes")
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0:
            return float(v)
    return float(CHAT_FIRST_MINUTES)


def asks() -> dict[int, dict]:
    """Every blocked ticket's open question, as the daemon needs it to tell
    whether Hermes still has it (`held`).

    `block` is when the ticket blocked on it (`finished_at`), which is also
    what tells one question from the next on the same ticket; `nid` and `at`
    the first `blocked` notification sent since, the one the daemon puts in a
    queue chat; `escalated` when somebody handed it to the owner with
    `ustabasi escalate`, None while nobody has; `reminded` when the queue's
    first reminder about it went out (the push the owner gets at the cap),
    None before; `cap_s` how long Hermes has it at most (`chat_first_minutes`),
    read here, off the daemon's event loop.
    """
    if not available():
        return {}
    cap_s = chat_first_minutes() * 60
    with _connect() as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        cols = {r[1] for r in conn.execute("PRAGMA table_info(tickets)")}
        ask = "ask" if "ask" in cols else "NULL AS ask"
        escalation = "escalation" if "escalation" in cols else "NULL AS escalation"
        block = "finished_at" if "finished_at" in cols else "NULL AS finished_at"
        rows = conn.execute(f"SELECT id, {block}, {ask}, {escalation} FROM tickets"
                            " WHERE status='blocked'").fetchall()
        out: dict[int, dict] = {}
        for r in rows:
            if not (r["ask"] or r["escalation"] or "").strip():
                continue
            # The block and its notification are written in one transaction,
            # the notification after: nothing sent about this question is older.
            since = float(r["finished_at"] or 0)
            nid, at = conn.execute(
                "SELECT MIN(id), MIN(ts) FROM notifications WHERE ticket_id=? AND kind='blocked'"
                " AND ts>=?", (r["id"], since)).fetchone() if "notifications" in tables else (None, None)
            escalated = conn.execute(
                "SELECT MAX(ts) FROM events WHERE ticket_id=? AND kind='escalated' AND ts>=?",
                (r["id"], since)).fetchone()[0] if "events" in tables else None
            reminded = conn.execute(
                "SELECT MIN(ts) FROM notifications WHERE ticket_id=? AND kind='reminder' AND ts>=?",
                (r["id"], since)).fetchone()[0] if "notifications" in tables else None
            out[int(r["id"])] = {"block": since, "nid": nid, "at": at, "escalated": escalated,
                                 "reminded": reminded, "cap_s": cap_s}
    return out


def held(question: dict | None, record: dict | None, followed_upto: float,
         now: float) -> bool:
    """Whether a blocked ticket's question is still Hermes's, not yet the owner's.

    The owner, 23 Dec 2026: "if I am not really needed, I do not want to see
    it." A question goes to a hidden queue chat first, where Hermes settles
    what he can, and the board shows it to the owner only once it is handed
    over: `ustabasi escalate` (`escalated`), the cap passed (`cap_s` after its
    notification, when the queue's first reminder goes), or the daemon said so
    in its record of the question (`record`, written by `server._follow_pass`
    and `_surface_notices`). A question the follower has gone past with no record
    of it (a daemon from before this, or one that started at the end of the
    queue) is not known to be anybody's, and is handed over: whenever it is
    unclear whether Hermes is still on it, the owner has it.
    """
    if not question or question.get("escalated"):
        return False
    cap_s = float(question.get("cap_s", CHAT_FIRST_MINUTES * 60))
    if now >= float(question.get("at") or question.get("block") or 0) + cap_s:
        return False
    if record and record.get("block") == question.get("block"):
        return not record.get("handed")
    nid = question.get("nid")
    return nid is not None and nid > followed_upto


def owners_since(question: dict, record: dict | None) -> float:
    """When a question that is no longer `held` became the owner's: the first of
    the ways `held` names. One no record knows was his from the start."""
    at = float(question.get("at") or question.get("block") or 0)
    if not record or record.get("block") != question.get("block"):
        return at
    # A record handed over by a daemon from before `handed_at` says only that it was.
    handed = record.get("handed_at", at) if record.get("handed") else None
    return min(float(t) for t in (handed, question.get("escalated"),
                                  at + float(question.get("cap_s", CHAT_FIRST_MINUTES * 60))) if t)


def newest_notification() -> int:
    """The id the follower starts from on its very first run."""
    if not available():
        return 0
    with _connect() as conn:
        return conn.execute("SELECT COALESCE(MAX(id), 0) FROM notifications").fetchone()[0]


def _head(f: dict) -> str:
    what = f"#{f['ticket']} " if f.get("ticket") else ""
    return f"🔔 ustabasi {what}{_KIND_WORD.get(f['kind'], f['kind'])}: {f['title']}"


#: The first thing a queue chat's reply says. Checked by the tests word for word.
LEAD_WITH = ("Open your reply with what Yakup has to do now, in one line — or, when "
             "nothing is needed from him, say \"nothing, FYI\" (in his language) — "
             "and only then what happened.")

#: What a chat is told when a merge left CI red. On 13 Dec 2026 the chat found
#: that the red was not the ticket's, told Yakup "nothing, FYI" and stopped, and
#: main stayed red for 18 hours under a dozen more merges. Whose fault it is
#: does not matter; main being red does.
CI_RED = ("CI is red, and making it green is your job, whether or not this ticket caused it. "
          "Find the first real error (`gh run view --log-failed`). If a fix is already on "
          "its way (an open pull request, a queued ticket, a newer green run on the base "
          "branch), say so and stop. Otherwise fix it yourself in a worktree of your own, "
          "run the repo's own check and merge it; if it is too large for that, file it "
          "with `ustabasi add`. Never by weakening or skipping a test. Bring Yakup only "
          "what needs him: money, a key, a sign-in or a product choice. ")


#: What a queue chat is told to do about the notices that come from no ticket's end.
NOTICE_JOB = {
    "ci": CI_RED,
    "flaky": ("Getting this test repaired is your job. When no open ticket is about it yet, file exactly one "
              "with `ustabasi add` that finds why it fails now and then and repairs that, never by a retry, a "
              "skip or a longer timeout alone. "),
    "jam": ("The queue is stuck and its own clean-up did not free it: finding out why and getting it moving is "
            "your job. Look at `ustabasi ls`, the queue's supervisor.log, the running tickets' processes, Docker "
            "and the disk. You may restart a stuck ticket, start a stopped test container, and stop by its pid a "
            "process a finished ticket left behind; never cancel a ticket, change the queue's settings, or touch "
            "a ticket that is held on purpose. "),
}


def follow_message(f: dict) -> str:
    """What the filing chat is told. It reads as a note from the queue, and it
    tells the agent what to do with it: the person is waiting in this chat."""
    head = _head(f)
    said = f["ask"] or f["body"]
    tail = ("You filed this ticket from this chat and the person is waiting here for it. "
            + (CI_RED if f["kind"] == "ci" else "") + "Tell them what came of it in a few plain lines, in their language"
            + ("; put its question to them simply" if f["kind"] == "blocked" else "")
            + f". {LEAD_WITH} `ustabasi show {f['ticket']}` has the details.")
    return f"{head}\n\n{said}\n\n{tail}" if said else f"{head}\n\n{tail}"


#: What a hidden queue chat's reply ends with when nothing is left for Yakup
#: (server.py, `_surface_notices`). Checked by the tests word for word.
HIDDEN_RULE = ("This chat is hidden from Yakup and stays hidden unless he is needed: settle "
               "what you can yourself through the queue. If nothing is needed from him, your "
               "whole final reply is exactly [SILENT] and he sees nothing. Only when he must "
               "decide, answer or do something, reply normally: the chat then appears in his "
               "list with a notification. ")


def notice_message(f: dict, lang: str = "", hidden: bool = False) -> str:
    """What a queue chat is told: the notification, and how to put it to Yakup.

    Nobody filed the ticket from here; the queue sent this, and the chat is
    where he reads it and answers it instead of chasing a banner. So the reply
    leads with what he must do, and his answer is acted on through the queue's
    own CLI.

    A question is settled here first when it has a sensible answer: the
    queue's own triage needs a free Claude account, and on 13 Dec 2026, with
    the only one it may use limited for days, nine questions in two hours
    (which fix to take, whether to skip an untouched part of the check) went
    straight to him."""
    head = _head(f)
    said = f["ask"] or f["body"]
    tid = f.get("ticket")
    asks = f["kind"] == "blocked"
    language = {"tr": "Turkish", "en": "English"}.get(lang, lang) or "his language"
    act = (f"When he answers, act on it through the queue: `ustabasi note {tid} \"…\"` "
           f"answers or adds to the ticket, `ustabasi say {tid} \"…\"` talks to the worker "
           f"on it right now, `ustabasi restart {tid}` / `ustabasi cancel {tid}` and the rest "
           f"as he asks; `ustabasi show {tid}` has the details." if tid else
           "When he answers, act on it through the queue's CLI (`ustabasi ls`, "
           "`ustabasi --help`).")
    # --from hermes: a note without it is the owner's own word, which outranks the
    # verifier and may rewrite the card's done criteria
    settle = (f"Before it reaches him, settle the question yourself, the way the queue's own "
              f"triage would have (it could not run, or left this for him: `ustabasi show {tid}` "
              f"says which). Read the ticket, the repo and main, pick the sensible answer and give "
              f"it with `ustabasi note {tid} \"…\" --from hermes`; whatever has to change in a repo, "
              "change it in a worktree of your own. He wants a question only when there is no "
              "answer without him: a key, money or which account pays, a sign-in or a device only "
              "he has, deleting something outside the ticket's own worktree, or a product choice "
              "(what the user sees, names, copy, scope). Which of two fixes to take, a test broken "
              "on main and not by the ticket, a build to retry: those are yours, but never by "
              "weakening the ticket's check. When you settled it, nothing is needed from him. "
              if asks and tid else "")
    tail = ("The ticket queue (ustabasi) sent this to Yakup; this chat is where he reads "
            "it and answers it. " + settle + NOTICE_JOB.get(f["kind"], "")
            + (HIDDEN_RULE + "Open that reply with what Yakup has to do now, in one line, "
               "and only then what happened." if hidden else LEAD_WITH)
            + f" Then say what happened in a few plain lines, in {language}"
            + ("; a question you leave for him, put simply" if asks else "")
            + ". " + act)
    return f"{head}\n\n{said}\n\n{tail}" if said else f"{head}\n\n{tail}"
