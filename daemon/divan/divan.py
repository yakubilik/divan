"""Divan: the board every project is actually run from.

Until now the only work object on this computer was the ustabasi queue, and a
queue is all it is — one flat list, ordered by priority and by whatever a
supervisor picked up last. There are no columns in it, no order a person chose,
no branches of work beside the code, no way to say "this one is mine" and no
way to say "this one is not a coding job at all". Every Divan screen needs all
five, so the model lives here and the queue becomes one executor under it.

Four tables and one rule.

**projects** are products, not folders. isghocam is a product; its repository is
a detail of its engineering branch, and it may have several. So a project owns
a list of repository paths rather than being one.

**branches** are the faces of a product: engineering, seo, analytics, marketing,
customers, and whatever a product turns out to need next. One row per project
per branch, seeded on creation and extensible afterwards.

**cards** are the work. Each sits in one column — `ice_box`, `queued`,
`in_progress`, `done` — at an explicit position in it, because "Queued" is a
priority order somebody arranged by hand and not a timestamp sort.

**The two faces.** A card is opened by a person and worked by an agent, and the
two want different things written down. The human face is a one-line title and
two or three sentences; the field is physically small so it stays that way. The
agent face is a goal, done criteria, a verify command, constraints, paths and
notes, as long as it needs to be. Text an agent produced never lands on the
human face.

And the rule everything else is built around: **a card the coding agent has
follows its ticket; a card a person has follows the person.** Nobody drags a
ticket across the board by hand.
The queue already knows where each ticket is — queued, running, blocked, failed,
done, cancelled — and the mirror reads that into two things at once: the small
status mark on the card, and the column the card sits in (`STATUS_COLUMN`). A
worker picking a ticket up moves its card into In Progress; a verifier passing
it moves it into Done; a cancellation lands in Done too, with its mark saying
cancelled. The move happens on a status *change*: a card somebody dragged
somewhere in between stays there until the ticket's status next changes, and
then the status wins. Cards with no ticket on them — a human's, or one nobody
has started — are moved by fingers and by nothing else.

The mirror is one-way. ustabasi keeps its own database and stays the coding
executor; this side reads its snapshot and writes down what it saw. The single
write in the other direction is filing a new ticket, and it goes through that
program's own CLI (`ustabasi.add`), because what "queue this" means is its
sequence to define.

And the mirror **creates nothing**. A product exists because somebody said it
does, which is one request (`divan.project.create`) and no other, so a ticket in
a folder no product owns does not conjure a product out of the folder's name. It
lands in the single hidden holding place instead — in no list and no count a
dashboard draws — and it moves onto a real board the moment a product claims its
path. Which product that is comes off the **path** first and the name second:
the ticket in `~/projects/babysee/app` is babysee's because babysee owns that
folder, and a product whose name is nothing like its folder — Atlas, checked out
in `backend-v2` — must be neither matched nor renamed by a folder name.
"""
from __future__ import annotations

import asyncio
import itertools
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import threading
import time
import uuid
from datetime import datetime
from typing import Any, Callable

from . import ustabasi as ustabasimod
from . import utf8
from .errors import Err
from .residents import reentrant_lock

# ── the vocabulary ───────────────────────────────────────────────────────────

#: Left to right, and the order a board is drawn in. `ice_box` is everything
#: that has been thought of; `queued` is what is next, top to bottom; nothing
#: starts until a person drags it into `in_progress`.
COLUMNS = ("ice_box", "queued", "in_progress", "review", "done")

#: How far back the snapshot's Done column reaches: a month, the window the
#: web board's column head counts in ("this month 12"). Older finished cards
#: are in the counts and nowhere else.
DONE_WINDOW_S = 30 * 24 * 3600

#: Who does the work. `coding_agent` is ustabasi and is the only one this
#: daemon can start; `branch_agent` is the overnight SEO/marketing/customer
#: kind; `assistant` is a one-off piece of research or writing; `human` is a
#: card nothing runs on — it waits for a person and says so.
EXECUTORS = ("coding_agent", "branch_agent", "assistant", "human")

#: What kind of thing a product is. Suggestions and not a closed set, the same
#: arrangement as `BRANCH_KINDS`: `create_project` takes any word, so a product
#: that turns out to be a newsletter is a `newsletter` without a migration.
#: Written as a slug, which is why `client work` arrives as `client-work`.
PROJECT_KINDS = ("app", "web", "library", "client", "research", "content", "infra")

#: The branches a product gets on the day it is created. Not a closed set:
#: `Board.ensure_branch` takes any kind, which is how a product that needs a
#: "support" or "finance" branch gets one without a migration.
BRANCH_KINDS = ("engineering", "seo", "analytics", "marketing", "customers")

#: What each of them is called on a screen. A kind this table does not carry is
#: titled from its own name, which is why the set can be open.
BRANCH_NAMES = {
    "engineering": "Engineering",
    "seo": "SEO",
    "analytics": "Analytics",
    "marketing": "Marketing",
    "customers": "Customers",
}

#: The queue's word for where a ticket is, in this side's word for it. The
#: mirror writes this and nothing else: `verified` is a ticket the verifier
#: passed, which is not the same as a card somebody has finished with.
AGENT_STATUS = {
    "queued": "queued",
    "running": "running",
    "done": "verified",
    "failed": "failed",
    "cancelled": "cancelled",
}

#: A blocked ticket with a question on it is asking; one without is simply
#: stopped. The difference is the whole of "waiting on you", so it is not
#: flattened into one word.
ASKING = "asking"
BLOCKED = "blocked"

#: Which column a ticket's status puts its card in. Read on import, and again
#: on every poll where the status has changed since the mirror last placed the
#: card (`agent_column` remembers what it placed by). `blocked` and `failed`
#: stay in In Progress: they are work that stopped, not work that is finished,
#: and a red mark in the middle column is what says so at seven in the morning.
STATUS_COLUMN = {
    "queued": "queued",
    "running": "in_progress",
    "blocked": "in_progress",
    "failed": "in_progress",
    "done": "done",
    "cancelled": "done",
}
IMPORT_COLUMN = STATUS_COLUMN  # the older name, kept for the tests that use it

#: …and the stages that are not the writing of it. A ticket the queue has
#: handed to its mechanical check or to the independent verifier is work that
#: is being looked at rather than work being done, which on a board is its own
#: column and not a shade of In Progress. `worker` and `triage` are the writing
#: — triage is the queue deciding what to do about a worker that stopped.
REVIEW_STAGES = ("check", "verifier")


def status_column(agent_status: str | None) -> str:
    """The column a card's own status word puts it in: `column_for` as the
    card knows it, without the ticket's stage."""
    word = agent_status or "queued"
    return {"verified": "done", ASKING: "in_progress"}.get(word) or STATUS_COLUMN.get(word, "queued")


def column_for(ticket: dict) -> str:
    """Which column a ticket's card belongs in.

    The status says most of it; the stage says the rest. A running ticket is In
    Progress while somebody is writing it and in Review while it is being
    checked — a board where "it is being verified" looked exactly like "it is
    being written" could not answer the one question a board is for. A ticket
    put aside (`paused`) is in the backlog: that is what holds it
    (`after_move`). A blocked one whose question Hermes has is `held` as well,
    and is not put aside: it stays where its status puts it.
    """
    if ticket.get("paused"):
        return "ice_box"
    status = (ticket.get("status") or "").strip()
    if status == "running" and (ticket.get("stage") or "").strip() in REVIEW_STAGES:
        return "review"
    return STATUS_COLUMN.get(status, "queued")

#: The human face is deliberately small. A title is a line and a summary is two
#: or three sentences; anything longer is the agent face, or it is a new card.
MAX_TITLE = 160
MAX_SUMMARY = 600

#: The slug of the one row in `projects` that is not a product: where a card
#: goes when no product owns its repository and no product answers to the name
#: the path suggests. Seeded by the migration — never by the mirror — and
#: `hidden`, so it is in no project list and in no count a dashboard draws. A
#: ticket out of an unknown folder is work waiting to be filed, not a
#: twenty-second product on somebody's board.
UNFILED = "unfiled"
UNFILED_NAME = "Unfiled"

#: How long a kind may be. A product's purpose is held to `MAX_SUMMARY`, the
#: same as a card's: it is the sentence or two a screen draws under the name.
MAX_KIND = 40

#: Where a product is in its life, in the order a rail draws them. Not a status
#: and not a guess off the board: a product with nobody using it is in `build`
#: however many agents are running on it, and one people pay for is in `growth`
#: on the morning nothing is running at all. It is written by hand, because it
#: is the one fact about a product no counter can work out.
STAGES = ("idea", "build", "beta", "live", "growth")

#: Where an open item stands. `blocked` is the one that stops other work and is
#: drawn first; `waiting` is on somebody who is not us and cannot be hurried by
#: working harder; `todo` is ours and nobody has started it. `done` stays on the
#: product rather than being deleted — what a beta was waiting for is part of
#: how it got out of beta.
OPEN_STATES = ("blocked", "waiting", "todo", "done")

#: An open item's line and the paragraph under it. The title is a card's title;
#: the body is allowed more room than a card's summary because it is the whole
#: of what somebody has to be told to do the thing.
MAX_OPEN_TITLE = 120
MAX_OPEN_BODY = 600
MAX_COMMENT = 600

#: How many comments one item keeps. A thread this long is a conversation that
#: should have become a decision.
MAX_COMMENTS = 50

#: What a milestone is, beyond its date. `start` is the day the work began,
#: `live` the day somebody outside could use it, `target` something promised and
#: not yet done — the three a project page reads by name. Everything else is an
#: ordinary event on the line.
MILESTONE_KINDS = ("", "start", "live", "target")

#: A milestone's own title and the line under it. The same lengths a card has:
#: this is a line on a timeline, not a document.
MAX_MILESTONE = 160
MAX_MILESTONE_NOTE = 240

#: What `update_project` will write, and the words it answers to. `purpose` is
#: `summary` said the other way round and is accepted as such: what a product is
#: *for* is the line a screen draws under its name, and one field cannot
#: contradict itself the way two would. `slug` and `hidden` are not here — the
#: first is the key two machines match a product by and the second is what marks
#: the row that is not a product at all.
PROJECT_FIELDS = frozenset({"name", "summary", "purpose", "kind", "started_at",
                            "stage", "sort", "archived", "repos", "key", "admins_only"})

# ── the company board ────────────────────────────────────────────────────────
# What a small company needs on top of the board above to run its work from it:
# a short number to say out loud (DIV-12), who has a card, how urgent it is, a
# few words to filter by, and a thread under every card. Stored as kinds and
# values only: the clients put them into words, in their own language.

#: A product's short key: what its cards' numbers are said with. Two to six
#: capitals or digits, unique, read off the slug on the day it is made.
KEY_RE = re.compile(r"^[A-Z0-9]{2,6}$")

#: How urgent a card is, worst first. `none` is a value: most cards never say,
#: and every card the queue mirror imports says nothing.
PRIORITIES = ("urgent", "high", "medium", "low", "none")

#: Labels are a few short words to filter by, not a second description.
MAX_LABELS = 5
MAX_LABEL = 24

#: A person on the board: a stable key, matched as written. The display name
#: is the daemon's to give (`Server._board_people`), never stored on a card.
PERSON_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$")

#: What `card_events` holds. A comment is a person's words; every other kind
#: is a fact about the card, stored as values (`{from, to}`, `{state, note}`)
#: and never as a sentence.
EVENT_KINDS = ("created", "moved", "comment", "assignee", "priority", "labels",
               "answer", "request", "kind", "sprint", "epic", "parent")

#: What a card is. An epic groups stories, tasks and bugs (`epic_id`) and is
#: drawn on the roadmap rather than on the board; a subtask belongs to one
#: card (`parent_id`). Every card the queue mirror makes is a task.
CARD_KINDS = ("epic", "story", "task", "bug", "subtask")

#: A sprint is planned, then active (one per product at a time), then closed.
SPRINT_STATES = ("planned", "active", "closed")

#: A sprint's length when nobody says: two weeks.
SPRINT_DAYS = 14

#: The planning marks a card's edit and its creation take (`Board._planning`).
PLAN_FIELDS = ("kind", "epic_id", "parent_id", "sprint_id", "start_at", "due_at")

MAX_SPRINT_NAME = 60
MAX_GOAL = 200
MAX_MEETING_TITLE = 120
#: Meeting minutes shared with somebody are kept for them this long, and at
#: most this many each (`Board.share_minutes`).
MINUTES_KEEP_S = 30 * 86400
MINUTES_KEPT = 200
#: Talking points and decisions on one meeting, each.
MAX_ENTRIES = 100
MAX_ENTRY = 300

#: How much of an item's history `board.item.get` sends: the newest hundred
#: entries, oldest first.
MAX_ACTIVITY = 100

#: The kinds somebody who is not the admin can write without end: a comment,
#: and a request's note, which is the sender's own file. Each card keeps the
#: newest `MAX_COMMENTS` of either.
CAPPED_EVENTS = ("comment", "request")

#: Where a production request stands, in the words of `divan-people requests`.
REQUEST_STATES = ("new", "approved", "rejected", "queued", "done")

#: The end of a production request's branch, `<prefix><person>-<id>`. The prefix
#: is the site's, so here it is anything that cannot be part of the name: what
#: this decides is who may NOT read a ticket, and the mirror has to know that
#: before anybody has asked the admin's tool what the prefix is. Whose ticket it
#: is, is the exact branch's to say (`golive`).
REQUEST_BASE_RE = re.compile(
    r"(?:^|[^a-z0-9])([a-z][a-z0-9]{1,14})-([0-9]{8}-[0-9]{6}-[0-9a-f]{6})$")

#: What a person may do on the company board, by name (`may`).
BOARD_ACTIONS = ("read", "comment", "create", "move", "edit", "answer", "decide")

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
  id TEXT PRIMARY KEY,
  -- what a screen calls it, and what two machines match the same product by.
  -- The name is editable and the slug is not: it is the merge key the clients
  -- fold two computers' answers under (`app/src/divan.ts projectKey`), so a
  -- rename moves the name and leaves the key where it was.
  name TEXT NOT NULL,
  slug TEXT NOT NULL UNIQUE,
  -- what the product is *for*, in a sentence or two. One field and not two:
  -- "summary" and "purpose" are the same sentence said twice, and two of them
  -- is two things to keep from contradicting each other.
  summary TEXT DEFAULT '',
  -- app, web, library, client work, research… an open set (`PROJECT_KINDS`).
  kind TEXT DEFAULT '',
  -- when the product actually began, which is not when this row was written:
  -- a board met on Tuesday can hold a product started last March.
  started_at REAL,
  -- where it is in its life (`STAGES`), written by a person. Empty on a product
  -- nobody has said, and a rail that draws nothing is the honest answer there.
  stage TEXT DEFAULT '',
  sort INTEGER DEFAULT 0,
  archived INTEGER DEFAULT 0,
  -- a row in this table that is not a product. Exactly one, seeded by the
  -- migration, holding the cards no product has claimed.
  hidden INTEGER DEFAULT 0,
  created_at REAL, updated_at REAL,
  -- the short key its cards are numbered with (DIV, GRI): 2 to 6 capitals or
  -- digits, unique, read off the slug and changeable by hand. Uniqueness is the
  -- index after the column pass (`INDEXES`), since an older table gains this
  -- column there.
  key TEXT DEFAULT '',
  -- the number the next card on this product gets. Only ever goes up: a
  -- number said out loud once is never somebody else's.
  next_seq INTEGER DEFAULT 1,
  -- 1 on a person's daemon of a shared Mac for the company's product, copied
  -- from the admin's board (`Board.adopt_company`): read-only here, and kept
  -- as the admin's says it is.
  company INTEGER DEFAULT 0,
  -- 1 on the admin's daemon for a product only admins may know exists: to
  -- everybody else on the company board it is not there (`sees`).
  admins_only INTEGER DEFAULT 0
);
-- A product may be several repositories, and a repository belongs to one
-- product. Kept beside the project rather than on it so that "which project is
-- this path" is a lookup and not a scan of parsed JSON.
CREATE TABLE IF NOT EXISTS project_repos (
  project_id TEXT NOT NULL,
  path TEXT NOT NULL,
  PRIMARY KEY (project_id, path)
);
-- What happened to a product, dated: the day it began, the day it went live, a
-- release, and what is promised next. It is the one history on this computer
-- that is not the board's — a board holds this week, and a product is years —
-- and it is written rather than counted, because no table on this machine knows
-- which Tuesday mattered.
CREATE TABLE IF NOT EXISTS milestones (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  -- when it happened, or is meant to: a date in the future is a promise, and
  -- the page draws it as one.
  at REAL NOT NULL,
  title TEXT NOT NULL,
  -- the small line under it. Usually where it came from — a tag, a deploy, the
  -- first commit — so the date on the page can be checked against the thing it
  -- was read off.
  note TEXT DEFAULT '',
  kind TEXT DEFAULT '',
  created_at REAL
);
CREATE INDEX IF NOT EXISTS idx_milestones_project ON milestones(project_id, at);
CREATE TABLE IF NOT EXISTS branches (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  name TEXT NOT NULL,
  summary TEXT DEFAULT '',
  summary_at REAL,
  sort INTEGER DEFAULT 0,
  created_at REAL,
  UNIQUE (project_id, kind)
);
CREATE TABLE IF NOT EXISTS cards (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  branch_id TEXT NOT NULL,
  -- the human's intent
  column TEXT NOT NULL,
  position INTEGER NOT NULL,
  -- the human face
  title TEXT NOT NULL,
  summary TEXT DEFAULT '',
  -- the agent face
  goal TEXT DEFAULT '',
  done_criteria TEXT DEFAULT '[]',
  verify_cmd TEXT DEFAULT '',
  constraints TEXT DEFAULT '[]',
  paths TEXT DEFAULT '[]',
  notes TEXT DEFAULT '',
  -- who does it, where, and on which repository of the product
  executor TEXT,
  machine TEXT,
  repo TEXT,
  -- reality, written by the mirror and by nothing else
  ustabasi_id INTEGER,
  agent_status TEXT,
  agent_status_at REAL,
  agent_detail TEXT DEFAULT '',
  -- the column the mirror last placed the card in by its ticket's status;
  -- NULL on a card the mirror has never placed
  agent_column TEXT,
  created_at REAL, updated_at REAL, moved_at REAL,
  -- its number within its product, said with the product's key: DIV-12.
  -- Given once, oldest first on the migration, and never given again.
  seq INTEGER,
  -- the person who has it, by key; empty for nobody. The coding agent is not
  -- a person: its cards say so with `executor` = coding_agent.
  assignee TEXT DEFAULT '',
  -- urgent, high, medium, low or none (`PRIORITIES`)
  priority TEXT DEFAULT 'none',
  -- a JSON list of at most five short words
  labels TEXT DEFAULT '[]',
  -- who wrote it down, by key; empty for a card the mirror made
  created_by TEXT DEFAULT '',
  -- `person/id` of the production request this card is, unique where set
  request_ref TEXT,
  -- `person/id` of the production request its ticket starts from, on a card
  -- the mirror made for that ticket. Not unique and not the request's card: it
  -- says who may read it (`request_person`)
  request_of TEXT DEFAULT '',
  -- an English title older clients wrote for its ticket, when a ticket's title
  -- ended up in git. Kept and shown, never filed with: a ticket is filed under
  -- the card's own title, in the owner's language (`ticket_spec`)
  ticket_title TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_cards_board ON cards(project_id, column, position);
CREATE UNIQUE INDEX IF NOT EXISTS idx_cards_ustabasi ON cards(ustabasi_id)
  WHERE ustabasi_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_repos_path ON project_repos(path);
-- What a product is still waiting on, and what somebody has to go and do about
-- it. Not the board: a card is work an agent can be handed, and most of these
-- cannot be handed to anybody on this computer — a token somebody has to make
-- in a browser, a domain waiting on a registrar, a decision that has not been
-- taken. They were the half of a product nothing on this machine wrote down,
-- which is why a product could read "closed beta" with nobody able to say what
-- the beta was waiting for.
CREATE TABLE IF NOT EXISTS open_items (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  -- the one line: "Payment provider token"
  title TEXT NOT NULL,
  -- what is actually needed, in a person's words
  body TEXT DEFAULT '',
  -- 'blocked' (nothing can move until it is done), 'waiting' (somebody else
  -- has it), 'todo' (ours to do, nobody has), 'done'
  state TEXT DEFAULT 'todo',
  -- who it is on, where that is a person rather than this computer: 'a colleague',
  -- 'the registrar'. Empty where it is simply ours.
  owner TEXT DEFAULT '',
  -- what it is about, for the small word on the card: 'payments', 'content'
  area TEXT DEFAULT '',
  sort INTEGER DEFAULT 0,
  -- [{at, who, text}] — the thread under it. A list and not a table because it
  -- is read and written whole, always, and never queried across items.
  comments TEXT DEFAULT '[]',
  created_at REAL, updated_at REAL, closed_at REAL
);
CREATE INDEX IF NOT EXISTS idx_open_project ON open_items(project_id, sort);
-- What happened to a card, and what was said under it: comments, and the
-- board's own events (created, moved, assignee, priority, labels, answer,
-- request). Append-only: a row is written once and never changed, so two
-- people commenting at the same moment are two rows rather than one list read,
-- changed and written back over the other's. `data` is JSON values, never a
-- sentence: the clients say it in their own language.
CREATE TABLE IF NOT EXISTS card_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  card_id TEXT NOT NULL,
  at REAL NOT NULL,
  kind TEXT NOT NULL,
  who TEXT DEFAULT '',
  data TEXT DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_card_events ON card_events(card_id, id);
-- A product's sprints: a stretch of days and the cards planned into it
-- (`cards.sprint_id`). At most one per product is `active`. A closed sprint
-- keeps what it ended with, because its cards have moved on since.
CREATE TABLE IF NOT EXISTS sprints (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  seq INTEGER NOT NULL,
  name TEXT NOT NULL,
  goal TEXT DEFAULT '',
  start_at REAL,
  end_at REAL,
  -- `SPRINT_STATES`
  state TEXT DEFAULT 'planned',
  done_count INTEGER,
  carried_count INTEGER,
  created_at REAL, started_at REAL, closed_at REAL
);
CREATE INDEX IF NOT EXISTS idx_sprints_project ON sprints(project_id, seq);
-- A product's meetings: weekly planning, a sprint review, a talk. Its talking
-- points and its decisions are lists read and written whole, under the
-- board's lock, as `open_items.comments` is.
CREATE TABLE IF NOT EXISTS meetings (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  title TEXT NOT NULL,
  at REAL,
  sprint_id TEXT DEFAULT '',
  -- a JSON list of people's keys
  attendees TEXT DEFAULT '[]',
  -- [{id, text, done, who}]
  points TEXT DEFAULT '[]',
  -- [{id, text, item_id}]: item_id is the card a decision became, or ''
  decisions TEXT DEFAULT '[]',
  created_by TEXT DEFAULT '',
  created_at REAL, updated_at REAL
);
CREATE INDEX IF NOT EXISTS idx_meetings_project ON meetings(project_id, at);
-- The minutes of a meeting recorded in somebody's panel (meeting.py), shared
-- with some of the people: a row for each, which their own Divan reads in
-- order (`board.minutes.inbox`). `body` is the minutes as JSON.
CREATE TABLE IF NOT EXISTS minutes (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  to_key TEXT NOT NULL,
  from_key TEXT NOT NULL,
  body TEXT NOT NULL,
  at REAL
);
CREATE INDEX IF NOT EXISTS idx_minutes_to ON minutes(to_key, seq);
"""

#: Indexes on columns an older table only gains in the column pass, so they are
#: made after it: in `SCHEMA` they would fail on a database from before them.
INDEXES = """
CREATE UNIQUE INDEX IF NOT EXISTS idx_projects_key ON projects(key) WHERE key != '';
CREATE UNIQUE INDEX IF NOT EXISTS idx_cards_seq ON cards(project_id, seq)
  WHERE seq IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_cards_request ON cards(request_ref)
  WHERE request_ref IS NOT NULL;
"""

#: Columns a database may predate. Same shape as `db.DB._migrate`: the table is
#: read on every start and whatever is missing is added in place. `CREATE TABLE
#: IF NOT EXISTS` cannot do this — it does nothing at all to a table that is
#: already there — and rebuilding the table would mean rewriting a board.
ADDED_COLUMNS = {
    "cards": (("agent_detail", "TEXT DEFAULT ''"), ("agent_column", "TEXT"),
              ("seq", "INTEGER"), ("assignee", "TEXT DEFAULT ''"),
              ("priority", "TEXT DEFAULT 'none'"), ("labels", "TEXT DEFAULT '[]'"),
              ("created_by", "TEXT DEFAULT ''"), ("request_ref", "TEXT"),
              ("ticket_title", "TEXT DEFAULT ''"), ("request_of", "TEXT DEFAULT ''"),
              ("kind", "TEXT DEFAULT 'task'"), ("epic_id", "TEXT DEFAULT ''"),
              ("parent_id", "TEXT DEFAULT ''"), ("sprint_id", "TEXT DEFAULT ''"),
              ("rank", "REAL"), ("start_at", "REAL"), ("due_at", "REAL")),
    "projects": (("summary", "TEXT DEFAULT ''"), ("kind", "TEXT DEFAULT ''"),
                 ("started_at", "REAL"), ("hidden", "INTEGER DEFAULT 0"),
                 ("stage", "TEXT DEFAULT ''"), ("key", "TEXT DEFAULT ''"),
                 ("next_seq", "INTEGER DEFAULT 1"), ("company", "INTEGER DEFAULT 0"),
                 ("admins_only", "INTEGER DEFAULT 0")),
}


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def slugify(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (name or "").strip().lower()).strip("-")
    return s or "project"


def project_kind(value) -> str:
    """A kind, as a word. Empty is a value: most products never say.

    Slugged rather than checked against a list, because the list is a set of
    suggestions and not a fence — `PROJECT_KINDS` is what the clients offer,
    `client work` is stored as `client-work`, and a product that is none of them
    still gets to say what it is.
    """
    text = ("" if value is None else str(value)).strip()
    if not text:
        return ""
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:MAX_KIND]


def project_stage(value) -> str:
    """A stage, as one of `STAGES`. Empty clears it.

    Checked against the list rather than slugged, unlike `kind`: the rail on a
    product's page draws five fixed steps, and a sixth word would be a step
    nobody could draw. A wrong word comes back with the five right ones — the
    entrance is a sentence to an agent, and a silent no-op is the one answer a
    sentence cannot be given.
    """
    text = ("" if value is None else str(value)).strip().lower()
    if not text:
        return ""
    if text not in STAGES:
        raise ValueError(f"{text!r} is not a stage — try {', '.join(STAGES)}")
    return text


def parse_when(value) -> float | None:
    """A date somebody typed, as a timestamp. `None` and "" clear it.

    `started_at` is the day the *product* began and is given by a person, so it
    arrives the way a person writes one: `2026-03-01`, `2026-03`, `2026`, an ISO
    moment, or a timestamp from a client that already has one. A date nobody can
    read is refused rather than silently dropped — a product quietly missing the
    one thing that was being set is worse than an error.
    """
    if value is None or value == "":
        return None
    unread = ValueError(f"I could not read {value!r} as a date: try 2026-03-01")
    if isinstance(value, bool):
        raise unread
    if isinstance(value, (int, float)):
        return _moment(value, unread)
    text = str(value).strip()
    if not text:
        return None
    if re.fullmatch(r"\d{4}", text):
        text += "-01-01"
    elif re.fullmatch(r"\d{4}-\d{2}", text):
        text += "-01"
    try:
        return _moment(datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp(), unread)
    except (ValueError, OverflowError, OSError):
        pass
    try:
        # A client that has a timestamp and sent it as text.
        return _moment(float(text), unread)
    except ValueError:
        raise unread from None


#: The moments a date can be: from the first day of year 1 to the last of 9999,
#: the years `datetime` and every client's date type hold. `inf`, `nan` or a
#: number past these is no day, and stored it would be a value no answer could
#: carry as JSON.
FIRST_MOMENT = -62135596800.0
LAST_MOMENT = 253402300800.0


def _moment(value, unread: ValueError) -> float:
    try:
        value = float(value)
    except OverflowError:
        raise unread from None
    if not (math.isfinite(value) and FIRST_MOMENT <= value < LAST_MOMENT):
        raise unread
    return value


def repo_path(path) -> str:
    """A repository path, as this side compares two of them.

    Lexical and nothing else: `resolve()` would touch the filesystem, and the
    folder a card names may have been renamed or be on a volume that is not
    mounted, neither of which changes which product owns it. Windows sends
    backslashes and the same checkout may arrive with a trailing separator, so
    both are flattened.
    """
    text = str(path or "").strip().replace("\\", "/")
    while len(text) > 1 and text.endswith("/"):
        text = text[:-1]
    return text


def project_name_for(repo: str, project_for: Callable[[str], str | None] | None) -> str:
    """The product a repository path is work on.

    The same rule the panel groups the ticket wall by: the path policy's answer
    where it has one — `~/projects/babysee/app` is babysee — the folder's own
    name where it does not, and `unfiled` for a ticket with no repository at
    all. Reimplemented here rather than imported because the panel's copy is
    TypeScript, and the two have to agree: a ticket and the card made out of it
    must land under the same heading.
    """
    named = (project_for(repo) if (project_for and repo) else None) or ""
    named = named.strip()
    if named:
        return named
    parts = [p for p in (repo or "").split("/") if p]
    return parts[-1] if parts else UNFILED


def _json(raw, default):
    if not raw:
        return default
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return default


#: How much of a brief stands in for the sentences nobody wrote. Three
#: sentences is what the human face is sized for ("title + 3 sentences"), and a
#: goal's first three are the ones that say what the work is; the rest is how.
OPENING_SENTENCES = 3


def opening(text: str) -> str:
    """The first few sentences of a brief, as a card's human face.

    The rule used to be that nothing of the agent's went on the human face, and
    a card the queue made opened with an empty box saying nobody had written
    anything. That is true and it is useless: **every** card on this computer is
    made by the queue, so every card opened blank, and the one thing a person
    wanted to know — what is this — was in the brief they had to unfold.

    So the box is filled with what the brief opens on, which is the nearest
    thing to what a person actually said when they filed it. It is a default and
    not a verdict: the box is editable, and the moment somebody writes their own
    sentences these are gone.
    """
    body = " ".join((text or "").split())
    if not body:
        return ""
    out: list[str] = []
    for part in re.split(r"(?<=[.!?])\s+", body):
        part = part.strip()
        if not part:
            continue
        out.append(part)
        if len(out) >= OPENING_SENTENCES or len(" ".join(out)) > MAX_SUMMARY - 80:
            break
    said = " ".join(out)[:MAX_SUMMARY]
    return said


def _lines(value) -> list[str]:
    """A list of short strings, however it was sent: a list, or one string."""
    if value is None:
        return []
    if isinstance(value, str):
        return [utf8.text(l.strip()) for l in value.splitlines() if l.strip()]
    return [utf8.text(str(v).strip()) for v in value if str(v).strip()]


# ── the company board's values ───────────────────────────────────────────────


def key_for(slug: str, taken) -> str:
    """A product's short key, read off its slug: `divan` is DIV, `grikoc` GRI.

    The first three letters or digits, in capitals; a slug with fewer than two
    is filled out with X. A key already taken gets a digit, DIV2, DIV3, and so
    on: two products may begin with the same three letters, and a number said
    out loud must still name one card.
    """
    base = re.sub(r"[^A-Z0-9]", "", (slug or "").upper())[:3]
    while len(base) < 2:
        base += "X"
    if base not in taken:
        return base
    for n in range(2, 1000):
        candidate = f"{base}{n}"
        if candidate not in taken:
            return candidate
    raise ValueError("no free key for this project")                # pragma: no cover


#: A repository's name as the company's mirrors carry it (`/opt/repos/<name>.git`),
#: and as a production request names it (`golive`).
REPO_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")


def repo_names(paths: list[str], under: str) -> list[str]:
    """The names of the repositories at `paths` that are checked out right in
    `under`: `<under>/<name>` is `name`, the way a production request's
    repository is found the other way round (`golive.sync`). Anything deeper
    or elsewhere has no name a mirror could carry."""
    under = repo_path(under)
    out = []
    for path in paths:
        head, _, name = repo_path(path).rpartition("/")
        if under and head == under and REPO_NAME.match(name) and name not in out:
            out.append(name)
    return out


def project_key(value) -> str:
    """A key somebody typed, checked: 2 to 6 capitals or digits."""
    text = ("" if value is None else str(value)).strip().upper()
    if not KEY_RE.match(text):
        raise ValueError("a key is 2 to 6 capitals or digits, like DIV")
    return text


def card_priority(value) -> str:
    """One of `PRIORITIES`; nothing said is `none`."""
    text = ("" if value is None else str(value)).strip().lower() or "none"
    if text not in PRIORITIES:
        raise ValueError(f"{text!r} is not a priority — try {', '.join(PRIORITIES)}")
    return text


def card_labels(value) -> list[str]:
    """At most five short words, each at most 24 characters, said once each."""
    if value is None:
        return []
    if isinstance(value, str) or not isinstance(value, (list, tuple)):
        raise ValueError("labels are a list of short words")
    out: list[str] = []
    for raw in value:
        if not isinstance(raw, str):
            raise ValueError("labels are a list of short words")
        word = " ".join(utf8.text(raw).split())
        if not word:
            continue
        if len(word) > MAX_LABEL:
            raise ValueError(f"a label is at most {MAX_LABEL} characters")
        if word not in out:
            out.append(word)
    if len(out) > MAX_LABELS:
        raise ValueError(f"a card has at most {MAX_LABELS} labels")
    return out


def person_key(value) -> str:
    """A person's key as the board stores it; empty is nobody."""
    text = ("" if value is None else str(value)).strip()
    if text and not PERSON_KEY_RE.match(text):
        raise ValueError(f"{text!r} is not a person's key")
    return text


def item_assignee(value, executor: str | None = None) -> tuple[str | None, str]:
    """`{kind: person|agent, key?}` as the two fields a card keeps it in:
    `(executor, assignee)`.

    The agent is the coding queue and nobody else, so it is `executor`
    coding_agent and no person. A person's card keeps an executor it already had
    other than the coding agent's (a branch agent's, an assistant's) and is
    `human` otherwise; `key` empty or absent is a person's card nobody has yet.
    """
    if value is None:
        value = {"kind": "person"}
    if not isinstance(value, dict):
        raise ValueError("assignee is {kind: person|agent, key?}")
    kind = str(value.get("kind") or "").strip()
    if kind == "agent":
        return "coding_agent", ""
    if kind == "person":
        keep = executor if executor not in (None, "coding_agent") else "human"
        return keep, person_key(value.get("key"))
    raise ValueError("an assignee is a person or the agent")


def card_ticket_title(value) -> str:
    """A card's `ticket_title` as stored; empty is none. Phone builds from
    before tickets took the owner's language still send one."""
    return " ".join(str(value or "").split())[:MAX_TITLE]


def card_kind(value) -> str:
    """One of `CARD_KINDS`; nothing said is a task."""
    text = ("" if value is None else str(value)).strip().lower() or "task"
    if text not in CARD_KINDS:
        raise ValueError(f"{text!r} is not a kind of card — try {', '.join(CARD_KINDS)}")
    return text


def sprint_name(value) -> str:
    return " ".join(str(value or "").split())[:MAX_SPRINT_NAME]


def sprint_goal(value) -> str:
    return " ".join(str(value or "").split())[:MAX_GOAL]


def plan_order(rank, created_at) -> tuple:
    """Where a card stands in a sprint or the backlog: the ones nobody has
    placed yet first, newest on top (a card just written down is the one on
    somebody's mind, as in a column), then the placed ones in their order.
    The clients sort by the same rule."""
    if rank is None:
        return (0, -(created_at or 0))
    return (1, float(rank))


def is_agent_item(card: dict) -> bool:
    return (card.get("executor") or "") == "coding_agent"


def request_of_base(base) -> str:
    """`person/id` of the production request whose branch `base` is, or ''."""
    m = REQUEST_BASE_RE.search(base) if isinstance(base, str) else None
    return f"{m[1]}/{m[2]}" if m else ""


def request_person(card: dict) -> str:
    """Who sent the production request a card is, or whose ticket it was made
    for; '' on any other card."""
    ref = card.get("request_ref") or card.get("request_of") or ""
    return ref.split("/", 1)[0] if ref else ""


def may(actor: dict, action: str, card: dict | None) -> bool:
    """Whether `actor` may do `action` to `card`: the whole of the company
    board's rights, in one place, asked by every `board.*` request.

    `actor` is `{key, name, admin}`; `card` is a card as the board returns one,
    or for `create` the draft of one (`{column, ...}`). Pure: no database, no
    clock, no config, so the rule reads the same on every daemon.

      * Everyone reads and comments — except a production request and the
        ticket filed for it, which only the admin and the person who sent it
        read.
      * Everyone creates; a card a person who is not the admin creates lands
        in `ice_box` (`create` answers no for any other column, and the
        handler puts it there). It may be for a person or for the agent.
      * Moving and editing: the admin, anything. Anybody else only a person's
        card (not the agent's, not a request) that is assigned to them, or that
        they wrote down and nobody has yet. Handing one to the agent puts it
        back in `ice_box` (`Board.edit_item`): what starts an agent is the
        admin moving its card, and nobody else puts one where that is done.
      * Answering the agent and deciding a request: the admin only.
      * Sprints (`plan`: making, starting, completing one): the admin only.
        Putting a card into a sprint is moving it, by the rule above.
      * A meeting (`meeting`, with the meeting as `card`): everyone writes
        one; its notes are changed by the admin, whoever wrote it and the
        people at it.

    Anything this does not name is refused.
    """
    admin = bool(actor.get("admin"))
    key = str(actor.get("key") or "")
    if action == "create":
        return admin or (card or {}).get("column", "ice_box") == "ice_box"
    if action == "plan":
        return admin
    if card is None:
        return False
    if action == "meeting":
        return admin or (bool(key) and (card.get("created_by") == key
                                        or key in (card.get("attendees") or [])))
    if action in ("read", "comment"):
        sender = request_person(card)
        return admin or not sender or (bool(key) and sender == key)
    if action in ("answer", "decide"):
        return admin
    if action in ("move", "edit"):
        if admin:
            return True
        if is_agent_item(card) or request_person(card):
            return False
        assignee = card.get("assignee") or ""
        return bool(key) and (assignee == key
                              or (not assignee and (card.get("created_by") or "") == key))
    return False


def sees(actor: dict, project: dict | None, card: dict | None = None) -> bool:
    """Whether `actor` may know `project` is on the company board at all, and
    with `card`, that card on it.

    A product set for admins only is, to anybody else, a product that is not
    there: not listed, nothing under it read or written, and every request that
    names it or anything in it is answered as for an id nobody has. `may` is
    about what is done to a card somebody can see; this is asked first, and a
    "no" must read exactly as "no such" to the caller. Pure, like `may`.

    The holding place is on nobody's board: it is listed for the production
    requests that wait there, and to anybody but the admin a card in it is
    there only when it is a request or a request's ticket (which `may` then
    shows to its sender alone). The queue's other tickets in it are the
    admin's work no product has claimed yet.
    """
    if project is None or (project.get("admins_only") and not actor.get("admin")):
        return False
    return (card is None or bool(actor.get("admin")) or not project.get("hidden")
            or bool(request_person(card)))


def item_view(card: dict, names: dict | None = None, request: dict | None = None) -> dict:
    """A card as the company board draws it.

    The human face's title only, with the marks a board row carries: its
    number, where it is, who has it, how urgent, its labels, what the agent on
    it is doing and the two flags that mean somebody has to look — the agent is
    asking, or a request waits for the admin. `request` is the latest request
    event's values on a request card (`Board.request_states`).
    """
    names = names or {}
    status = card.get("agent_status")
    key = card.get("assignee") or ""
    if is_agent_item(card):
        assignee = {"kind": "agent"}
    elif key:
        assignee = {"kind": "person", "key": key, "name": names.get(key) or key}
    else:
        assignee = None
    state = (request or {}).get("state") if card.get("request_ref") else None
    return {
        "id": card["id"], "ref": card.get("ref"), "seq": card.get("seq"),
        "project_id": card["project_id"], "title": card["title"],
        "column": card["column"], "position": card["position"],
        "priority": card.get("priority") or "none", "labels": card.get("labels") or [],
        "assignee": assignee, "created_by": card.get("created_by") or "",
        "status": status, "ticket": card.get("ustabasi_id"),
        "asking": status == ASKING,
        # Not once it has its ticket: that is the approval, whatever the
        # sender's own file still says.
        "waiting_approval": state in ("new", "approved") and not card.get("ustabasi_id"),
        "request_state": state,
        "cancelled": status == "cancelled" or state == "rejected",
        "created_at": card.get("created_at"), "updated_at": card.get("updated_at"),
        "moved_at": card.get("moved_at"),
        "kind": card.get("kind") or "task", "epic_id": card.get("epic_id") or "",
        "parent_id": card.get("parent_id") or "", "sprint_id": card.get("sprint_id") or "",
        "rank": card.get("rank"), "start_at": card.get("start_at"), "due_at": card.get("due_at"),
    }


def migrate(conn: sqlite3.Connection) -> None:
    """Make an older database carry the board.

    `CREATE TABLE IF NOT EXISTS` does the first half — a database from before
    Divan simply gains four empty tables on the next start, with its chats and
    its timeline untouched — and the additive column pass does the rest.
    """
    conn.executescript(SCHEMA)
    for table, cols in ADDED_COLUMNS.items():
        have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if not have:
            continue
        for col, decl in cols:
            if col not in have:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
    _seed_unfiled(conn)
    _key_projects(conn)
    _number_cards(conn)
    conn.commit()
    conn.executescript(INDEXES)
    conn.commit()


def _key_projects(conn: sqlite3.Connection) -> None:
    """A key for every project that has none, oldest first.

    Oldest first so the product that was here first keeps the plain key and a
    later one with the same three letters gets the digit; the holding place
    last, for the same reason — it is not a product.
    """
    taken = {r[0] for r in conn.execute("SELECT key FROM projects WHERE key != ''")}
    rows = conn.execute(
        "SELECT id, slug FROM projects WHERE key IS NULL OR key = ''"
        " ORDER BY hidden, created_at, rowid").fetchall()
    for pid, slug in rows:
        key = key_for(slug, taken)
        taken.add(key)
        conn.execute("UPDATE projects SET key=? WHERE id=?", (key, pid))


def _number_cards(conn: sqlite3.Connection) -> None:
    """A number for every card that has none, oldest first within its product.

    Only ever fills a gap, and starts above everything already given: a card an
    older daemon wrote beside this one is numbered on the next start, after the
    ones that were already said out loud. Moves no card and changes nothing
    else about it.
    """
    rows = conn.execute("SELECT id, project_id FROM cards WHERE seq IS NULL"
                        " ORDER BY created_at, rowid").fetchall()
    if not rows:
        return
    after: dict[str, int] = {}
    for pid in dict.fromkeys(r[1] for r in rows):
        top = conn.execute("SELECT COALESCE(MAX(seq), 0) FROM cards WHERE project_id=?",
                           (pid,)).fetchone()[0]
        have = conn.execute("SELECT next_seq FROM projects WHERE id=?", (pid,)).fetchone()
        after[pid] = max(int(top) + 1, int((have[0] if have else None) or 1))
    for cid, pid in rows:
        conn.execute("UPDATE cards SET seq=? WHERE id=?", (after[pid], cid))
        after[pid] += 1
    for pid, n in after.items():
        conn.execute("UPDATE projects SET next_seq=? WHERE id=?", (n, pid))


def _seed_unfiled(conn: sqlite3.Connection) -> None:
    """The one place a card can be, on no product's board.

    Making a product is a decision a person takes, so the mirror does not take
    it — and a ticket out of a folder no product owns still has to land where it
    can be found again. Hence exactly one holding row, written here, by the
    migration, once: the mirror only ever puts cards in it.

    It is `hidden`, which is the whole of the difference between this and what
    the mirror used to do. A hidden row is in no project list, in no dashboard
    count and in nobody's board — so a strange folder costs a line under
    "unfiled" rather than a product nobody created.

    A database that already has a project of this slug — one the old mirror made
    — is adopted rather than argued with: it becomes the holding place and its
    cards are already where they belong.
    """
    now = time.time()
    conn.execute(
        "INSERT INTO projects (id,name,slug,summary,kind,started_at,sort,archived,hidden,"
        "created_at,updated_at) SELECT ?,?,?,'','',NULL,0,0,1,?,? WHERE NOT EXISTS"
        " (SELECT 1 FROM projects WHERE slug=?)",
        (UNFILED, UNFILED_NAME, UNFILED, now, now, UNFILED))
    conn.execute("UPDATE projects SET hidden=1 WHERE slug=? AND hidden!=1", (UNFILED,))
    # It needs the one branch a card can sit on. `ensure_branch` is a Board
    # method and the migration runs before there is a Board, so it is said here
    # in SQL, guarded by the same unique index that guards that method.
    conn.execute(
        "INSERT INTO branches (id,project_id,kind,name,summary,summary_at,sort,created_at)"
        " SELECT ?,p.id,'engineering',?,'',NULL,0,? FROM projects p WHERE p.slug=?"
        " AND NOT EXISTS (SELECT 1 FROM branches b WHERE b.project_id=p.id"
        " AND b.kind='engineering')",
        (new_id(), BRANCH_NAMES["engineering"], now, UNFILED))


#: Every read of a card goes through this: the card, the kind of branch it is
#: on, and its product's key, which its number is said with (`ref`).
_CARD_SELECT = ("SELECT c.*, b.kind AS branch, p.key AS project_key FROM cards c"
                " JOIN branches b ON b.id = c.branch_id"
                " LEFT JOIN projects p ON p.id = c.project_id")


class Board:
    """Every read and write of the Divan model, on the daemon's own connection.

    One process, one connection, one lock — the same one `db.DB` uses for its
    own writes, because a second connection to a WAL database is a second
    writer waiting on the first for no reason.
    """

    def __init__(self, conn: sqlite3.Connection, lock: threading.RLock | threading.Lock):
        self._c = conn
        self._lock = reentrant_lock(lock)
        # …and a second lock, held across a whole mirror pass rather than
        # around one statement.
        #
        # `self._lock` makes each write atomic, which is not the same as making
        # the mirror correct: reading "no card has ticket 71" and creating that
        # card are two statements, and two threads that interleave between them
        # both create it. The panel polls the board, the phone polls the board
        # and the wall polls the queue, so "two threads in here at once" is the
        # ordinary case rather than the rare one — and what came out of it was
        # a unique index refusing the second card, the connection left in a
        # failed transaction ("bad parameter or other API misuse") and, because
        # the pass died where it stood, **no statuses written at all**. A card
        # dragged into In Progress went back where it was, and a queued ticket
        # went on wearing the mark it had two rounds ago.
        #
        # Re-entrant because a pass calls methods that take it again.
        self._sync = threading.RLock()
        # The company board's revision: a number that changes on every write
        # through this object, the mirror's included, so `board.snapshot
        # {since}` can answer "nothing changed" without sending the board.
        # Started from the clock in milliseconds rather than from zero, so a
        # restarted daemon never hands out a number a client already holds.
        self._revs = itertools.count(int(time.time() * 1000))
        self.rev = next(self._revs)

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

    def _commit(self) -> None:
        """Commit, and say the board changed."""
        with self._lock:
            self._c.commit()
            self.rev = next(self._revs)

    def touch(self) -> int:
        """A new revision with nothing written: something the board snapshot
        carries changed outside these tables (the people)."""
        self.rev = next(self._revs)
        return self.rev

    @property
    def mirror_lock(self) -> threading.RLock:
        """Held across a whole pass of anything that files cards from outside
        (the queue mirror, the production requests), so two of them never
        decide about the same card at once."""
        return self._sync

    # ── projects and branches ──────────────────────────────────────────────

    def list_projects(self) -> list[dict]:
        """The products. Not the archived ones, and never the holding place."""
        with self._lock:
            rows = self._all(
                "SELECT * FROM projects WHERE archived=0 AND hidden=0 ORDER BY sort, name"
            )
            return [self._project(r) for r in rows]

    def get_project(self, pid: str) -> dict | None:
        with self._lock:
            r = self._one("SELECT * FROM projects WHERE id=?", (pid,))
            return self._project(r) if r else None

    def project_by_name(self, name: str) -> dict | None:
        with self._lock:
            r = self._one("SELECT * FROM projects WHERE slug=?",
                          (slugify(name),))
            return self._project(r) if r else None

    def find_project(self, ref: str) -> dict | None:
        """A product by its id, its slug, or the name on the screen.

        Three spellings of one question, asked in the order that cannot be
        ambiguous: an id is unique, a slug is unique, and a name is neither but
        is what a person says out loud. The last is why this exists at all — the
        entrance to a project is a sentence in a chat, and `divan.project.update
        {project: "Divan"}` has to work without anybody looking up a hex id.
        """
        ref = (ref or "").strip()
        if not ref:
            return None
        with self._lock:
            for sql, arg in (("id=?", ref), ("slug=?", ref), ("slug=?", slugify(ref)),
                             ("name=?", ref)):
                r = self._one(f"SELECT * FROM projects WHERE {sql} ORDER BY sort, name",
                              (arg,))
                if r is not None:
                    return self._project(r)
        return None

    def unfiled_project(self) -> dict:
        """The holding place: the one row in this table that is not a product.

        Seeded by the migration, so it is here on every database this daemon has
        opened. Read by slug rather than by id, because a database whose old
        mirror already made an `unfiled` project has that row adopted as the
        holding place.
        """
        with self._lock:
            r = self._one("SELECT * FROM projects WHERE slug=?", (UNFILED,))
            if r is None:                                            # pragma: no cover
                raise ValueError("the unfiled holding place is missing; run the migration")
            return self._project(r)

    def create_project(self, name: str, repos: list[str] | None = None,
                       branches: list[str] | None = None, *, slug: str | None = None,
                       kind: Any = "", summary: str = "",
                       started_at: Any = None) -> dict:
        """A product, with its branches, its repositories and what it is.

        **The only thing on this computer that makes a product.** Nothing
        derives one from a folder any more: the mirror files the work it finds
        and a product exists because somebody said it does, which is this call
        and the one request that reaches it. (A person's daemon on a shared Mac
        also keeps copies of the company's, which the admin made this way:
        `adopt_company`.)

        Everything past the name is optional and stays empty on the four
        products that predate it. `kind` is a word (`PROJECT_KINDS` is the list
        of suggestions, not a fence), `summary` is what the product is *for* in
        a sentence or two, and `started_at` is the day it actually began, which
        has nothing to do with the day this row was written.

        `slug` is the cross-machine key and is normally the name, slugged. It is
        given by hand for the one case that needs it: a product whose visible
        name has moved away from the checkout every machine knows it by — Atlas,
        in `backend-v2`.

        The branch list is the default five plus whatever else was asked for: a
        product with a support desk gets a support branch here rather than in a
        migration, and one that never needs SEO simply never looks at it.
        """
        name = (name or "").strip()
        if not name:
            raise ValueError("a project needs a name")
        key = slugify(slug) if (slug or "").strip() else slugify(name)
        if key == UNFILED:
            raise ValueError(f"'{UNFILED}' is reserved for the cards no product has claimed")
        if self._one("SELECT 1 FROM projects WHERE slug=?", (key,)):
            raise ValueError("a project with that name already exists")
        now = time.time()
        row = {"id": new_id(), "name": name[:MAX_TITLE], "slug": key,
               "summary": (summary or "").strip()[:MAX_SUMMARY],
               "kind": project_kind(kind), "started_at": parse_when(started_at),
               "sort": 0, "archived": 0, "hidden": 0,
               "created_at": now, "updated_at": now, "key": "", "next_seq": 1}
        cols = ",".join(row)
        vals = ",".join(":" + k for k in row)
        with self._lock:
            # The short key is read off the slug here, under the lock that
            # also guards every other project write, so two products made at
            # once cannot both be given DIV.
            row["key"] = key_for(key, {r[0] for r in self._all(
                "SELECT key FROM projects WHERE key != ''")})
            self._c.execute(f"INSERT INTO projects ({cols}) VALUES ({vals})", row)
            self._commit()
        kinds = list(BRANCH_KINDS) + [k for k in (branches or []) if k not in BRANCH_KINDS]
        for i, kind_name in enumerate(kinds):
            self.ensure_branch(row["id"], kind_name, sort=i)
        for path in repos or []:
            self.attach_repo(row["id"], path)
        return self.get_project(row["id"])

    def update_project(self, project_id: str, **fields: Any) -> dict:
        """Change a product: its name, what it is, what it is for, when it
        began, where its code is, and whether it is still on the board.

        The other half of the entrance. There is no form for a project anywhere
        in the clients and none is planned — a product is made and changed by
        saying so, in a chat, to the agent that can call this — so this takes
        every field `create_project` does and answers a wrong word with the list
        of right ones rather than ignoring it. A quiet no-op is the one thing a
        conversational entrance cannot afford.

        `repos` is the list, not an addition to it: a product whose API moved is
        told where its repositories are now. `slug` is absent on purpose. It is
        the key two machines fold the same product under, so a rename moves the
        name and leaves the key — which is exactly how a product can be called
        Atlas while every computer still knows it as `backend-v2`.

        `admins_only` is the product's audience on the company board: set, the
        board tells nobody but an admin it exists (`sees`).
        """
        project = self.get_project(project_id)
        if project is None:
            raise ValueError("no such project")
        if project["slug"] == UNFILED:
            raise ValueError("the unfiled holding place is not a project")
        unknown = sorted(set(fields) - PROJECT_FIELDS)
        if unknown:
            raise ValueError(f"a project has no {', '.join(unknown)}"
                             f" — it has {', '.join(sorted(PROJECT_FIELDS))}")
        out: dict[str, Any] = {}
        if "name" in fields:
            name = str(fields["name"] or "").strip()
            if not name:
                raise ValueError("a project needs a name")
            out["name"] = name[:MAX_TITLE]
        for said in ("summary", "purpose"):
            if said in fields:
                out["summary"] = str(fields[said] or "").strip()[:MAX_SUMMARY]
        if "kind" in fields:
            out["kind"] = project_kind(fields["kind"])
        if "stage" in fields:
            out["stage"] = project_stage(fields["stage"])
        if "started_at" in fields:
            out["started_at"] = parse_when(fields["started_at"])
        if "sort" in fields:
            try:
                out["sort"] = int(fields["sort"])
            except (TypeError, ValueError):
                raise ValueError("sort is a number")
        if "archived" in fields:
            out["archived"] = 1 if fields["archived"] else 0
        if "admins_only" in fields:
            # A real boolean: this one fails open, and `null` or `""` read as
            # "no" would hand a hidden product to everybody.
            if not isinstance(fields["admins_only"], bool):
                raise ValueError("admins_only is true or false")
            out["admins_only"] = 1 if fields["admins_only"] else 0
        if "key" in fields:
            # Every card's number is said with it, so a new key renames them
            # all at once (DIV-12 becomes DVN-12); the numbers themselves stay.
            out["key"] = project_key(fields["key"])
            if self._one("SELECT 1 FROM projects WHERE key=? AND id!=?",
                         (out["key"], project_id)):
                raise ValueError(f"another project has the key {out['key']}")
        if out:
            out["updated_at"] = time.time()
            sets = ",".join(f"{k}=:{k}" for k in out)
            out["id"] = project_id
            with self._lock:
                try:
                    self._c.execute(f"UPDATE projects SET {sets} WHERE id=:id", out)
                except sqlite3.IntegrityError:
                    # Another write took the key between the look and this.
                    self._c.rollback()
                    raise ValueError(f"another project has the key {out.get('key')}")
                self._commit()
        if "repos" in fields:
            paths = [repo_path(x) for x in _lines(fields["repos"])]
            with self._lock:
                self._c.execute("DELETE FROM project_repos WHERE project_id=?", (project_id,))
                self._c.executemany(
                    "INSERT OR IGNORE INTO project_repos (project_id, path) VALUES (?,?)",
                    [(project_id, x) for x in paths if x])
                self._c.execute("UPDATE projects SET updated_at=? WHERE id=?",
                                (time.time(), project_id))
                self._commit()
        return self.get_project(project_id)

    def project_for_repo(self, repo: str) -> dict | None:
        """The product whose repository this path is in, or none.

        Asked **before** any name, because the path is the fact and the name is
        a label. `~/projects/babysee/app` is work on babysee because babysee owns
        that folder; and the product checked out in `backend-v2` is called
        Atlas, which no rule about folder names would ever have guessed and
        which the old mirror used to overwrite.

        The longest registered path containing it wins, so a product that owns
        both `x` and `x/api` gets the one that is nearer the work.
        """
        path = repo_path(repo)
        if not path:
            return None
        best: tuple[str, str] | None = None
        with self._lock:
            for row in self._all("SELECT project_id, path FROM project_repos"):
                owned = repo_path(row["path"])
                if not owned:
                    continue
                if path == owned or path.startswith(owned + "/"):
                    if best is None or len(owned) > len(best[1]):
                        best = (row["project_id"], owned)
            return self.get_project(best[0]) if best else None

    def project_for_ticket(self, ticket: dict,
                           project_for: Callable[[str], str | None] | None = None
                           ) -> dict:
        """Which board a queue ticket's card belongs on. Nothing is created here.

        The path first, the name second, the holding place last. The name is
        still asked because a product may own no repository yet and a ticket may
        carry one nobody registered; the holding place is what makes the first
        two able to answer "no" without a product being invented.
        """
        found = self.project_for_repo(ticket.get("repo") or "")
        if found is None:
            found = self.project_by_name(
                (ticket.get("project") or "").strip()
                or project_name_for(ticket.get("repo") or "", project_for))
        return found or self.unfiled_project()

    def attach_repo(self, project_id: str, path: str) -> None:
        """One more repository on a product. Written as it will be compared."""
        path = repo_path(path)
        if not path:
            return
        with self._lock:
            self._c.execute(
                "INSERT OR IGNORE INTO project_repos (project_id, path) VALUES (?,?)",
                (project_id, path))
            self._commit()

    # ── what has happened to a product, dated ──────────────────────────────

    def milestones(self, project_id: str) -> list[dict]:
        """A product's history, oldest first, promises included.

        Oldest first because that is the order it is read in on the page — the
        timeline runs down from what is coming to what began, and reversing a
        sorted list is cheaper than sorting it twice. A date in the future is in
        here with everything else: what is promised and what happened are one
        history, and a page that kept them in two lists would have to decide
        which of them "next" belongs to.
        """
        rows = self._all(
            "SELECT * FROM milestones WHERE project_id=? ORDER BY at, rowid",
            (project_id,))
        return [{"id": r["id"], "at": r["at"], "title": r["title"],
                 "note": r["note"] or "", "kind": r["kind"] or ""} for r in rows]

    def add_milestone(self, project_id: str, at, title: str,
                      note: str = "", kind: str = "") -> dict:
        """Write one down. The date is read the way `started_at` is — a person
        types `2026-03-01` — and a milestone with no date is refused: a line on a
        timeline with nowhere to sit is not a milestone."""
        if self.get_project(project_id) is None:
            raise ValueError("no such project")
        when = parse_when(at)
        if when is None:
            raise ValueError("a milestone needs a date: try 2026-03-01")
        text = str(title or "").strip()[:MAX_MILESTONE]
        if not text:
            raise ValueError("a milestone needs a title")
        word = str(kind or "").strip().lower()
        if word not in MILESTONE_KINDS:
            raise ValueError(f"{word!r} is not a milestone kind"
                             f" — try {', '.join(x or 'nothing' for x in MILESTONE_KINDS)}")
        row = {"id": new_id(), "project_id": project_id, "at": when, "title": text,
               "note": str(note or "").strip()[:MAX_MILESTONE_NOTE], "kind": word,
               "created_at": time.time()}
        with self._lock:
            self._c.execute(
                "INSERT INTO milestones (id,project_id,at,title,note,kind,created_at)"
                " VALUES (:id,:project_id,:at,:title,:note,:kind,:created_at)", row)
            self._commit()
        return {k: row[k] for k in ("id", "at", "title", "note", "kind")}

    def delete_milestone(self, milestone_id: str) -> None:
        with self._lock:
            self._c.execute("DELETE FROM milestones WHERE id=?", (milestone_id,))
            self._commit()

    def set_milestones(self, project_id: str, rows: list[dict]) -> list[dict]:
        """The whole history at once, replacing whatever was there.

        How a history is written in practice: it is read off a repository — first
        commit, first tag, the deploy that put it in front of somebody — and read
        again the next time anything is asked of it. Adding them one by one would
        mean a duplicate for every re-read, and a history nobody dared run twice.
        """
        if self.get_project(project_id) is None:
            raise ValueError("no such project")
        with self._lock:
            self._c.execute("DELETE FROM milestones WHERE project_id=?", (project_id,))
            self._commit()
        return [self.add_milestone(project_id, r.get("at"), r.get("title", ""),
                                   r.get("note", ""), r.get("kind", ""))
                for r in rows]

    # ── what a product is still waiting on ─────────────────────────────────

    def open_items(self, project_id: str, include_done: bool = True) -> list[dict]:
        """Everything still open on a product, worst first.

        Blocked before waiting before to-do, because that is the order somebody
        scanning the page needs them in: the first is stopping other work, the
        second is a reminder to chase, the third is a list. Done sinks to the
        bottom and stays — a beta is partly described by what it was waiting for.
        """
        rows = self._all(
            "SELECT * FROM open_items WHERE project_id=? ORDER BY sort, created_at, rowid",
            (project_id,))
        out = [self._open_view(r) for r in rows]
        if not include_done:
            out = [o for o in out if o["state"] != "done"]
        rank = {state: i for i, state in enumerate(OPEN_STATES)}
        return sorted(out, key=lambda o: (rank.get(o["state"], 9), o["sort"]))

    @staticmethod
    def _open_view(r) -> dict:
        return {"id": r["id"], "project_id": r["project_id"], "title": r["title"],
                "body": r["body"] or "", "state": r["state"] or "todo",
                "owner": r["owner"] or "", "area": r["area"] or "",
                "sort": r["sort"] or 0, "comments": _json(r["comments"], []),
                "created_at": r["created_at"], "updated_at": r["updated_at"],
                "closed_at": r["closed_at"]}

    def get_open_item(self, item_id: str) -> dict | None:
        r = self._one("SELECT * FROM open_items WHERE id=?", (item_id,))
        return self._open_view(r) if r else None

    def add_open_item(self, project_id: str, title: str, body: str = "",
                      state: str = "todo", owner: str = "", area: str = "") -> dict:
        if self.get_project(project_id) is None:
            raise ValueError("no such project")
        text = " ".join(str(title or "").split())[:MAX_OPEN_TITLE]
        if not text:
            raise ValueError("an open item needs a title")
        word = str(state or "todo").strip().lower()
        if word not in OPEN_STATES:
            raise ValueError(f"{word!r} is not a state — try {', '.join(OPEN_STATES)}")
        now = time.time()
        row = {"id": new_id(), "project_id": project_id, "title": text,
               "body": str(body or "").strip()[:MAX_OPEN_BODY], "state": word,
               "owner": " ".join(str(owner or "").split())[:60],
               "area": " ".join(str(area or "").split())[:40],
               # New things go to the end of their own state's run; the state is
               # what orders the page, and arrival orders what is inside it.
               "sort": int(now), "comments": "[]",
               "created_at": now, "updated_at": now,
               "closed_at": now if word == "done" else None}
        with self._lock:
            self._c.execute(
                "INSERT INTO open_items"
                " (id,project_id,title,body,state,owner,area,sort,comments,"
                "  created_at,updated_at,closed_at)"
                " VALUES (:id,:project_id,:title,:body,:state,:owner,:area,:sort,"
                " :comments,:created_at,:updated_at,:closed_at)", row)
            self._commit()
        return self.get_open_item(row["id"])

    OPEN_FIELDS = ("title", "body", "state", "owner", "area")

    def update_open_item(self, item_id: str, **fields) -> dict:
        was = self.get_open_item(item_id)
        if was is None:
            raise ValueError("no such item")
        sets, args = [], []
        for key in self.OPEN_FIELDS:
            if key not in fields:
                continue
            value = fields[key]
            if key == "state":
                value = str(value or "").strip().lower()
                if value not in OPEN_STATES:
                    raise ValueError(f"{value!r} is not a state"
                                     f" — try {', '.join(OPEN_STATES)}")
            elif key == "title":
                value = " ".join(str(value or "").split())[:MAX_OPEN_TITLE]
                if not value:
                    raise ValueError("an open item needs a title")
            elif key == "body":
                value = str(value or "").strip()[:MAX_OPEN_BODY]
            else:
                value = " ".join(str(value or "").split())[:60]
            sets.append(f"{key}=?")
            args.append(value)
        if not sets:
            return was
        sets.append("updated_at=?")
        args.append(time.time())
        if "state" in fields:
            # Closed when it closed, and cleared when it opens again: a date on
            # an item somebody reopened is a date that lies.
            sets.append("closed_at=?")
            args.append(time.time() if fields["state"] == "done" else None)
        args.append(item_id)
        with self._lock:
            self._c.execute(f"UPDATE open_items SET {', '.join(sets)} WHERE id=?", args)
            self._commit()
        return self.get_open_item(item_id)

    def comment_open_item(self, item_id: str, text: str, who: str = "you") -> dict:
        """One line under an item. `who` is said out loud because the two
        writers here are not the same voice: a note from the person is a decision and
        a note from the assistant is a finding."""
        item = self.get_open_item(item_id)
        if item is None:
            raise ValueError("no such item")
        said = str(text or "").strip()[:MAX_COMMENT]
        if not said:
            raise ValueError("a comment needs something in it")
        thread = [*item["comments"],
                  {"at": time.time(), "who": (who or "you").strip()[:40], "text": said}]
        with self._lock:
            self._c.execute("UPDATE open_items SET comments=?, updated_at=? WHERE id=?",
                            (json.dumps(thread[-MAX_COMMENTS:]), time.time(), item_id))
            self._commit()
        return self.get_open_item(item_id)

    def delete_open_item(self, item_id: str) -> None:
        with self._lock:
            self._c.execute("DELETE FROM open_items WHERE id=?", (item_id,))
            self._commit()

    def branches(self, project_id: str) -> list[dict]:
        rows = self._all(
            "SELECT * FROM branches WHERE project_id=? ORDER BY sort, kind",
            (project_id,))
        return [dict(r) for r in rows]

    def branch(self, project_id: str, kind: str) -> dict | None:
        r = self._one("SELECT * FROM branches WHERE project_id=? AND kind=?",
                      (project_id, kind))
        return dict(r) if r else None

    def ensure_branch(self, project_id: str, kind: str, name: str | None = None,
                      sort: int = 99) -> dict:
        with self._lock:
            found = self.branch(project_id, kind)
            if found:
                return found
            row = {"id": new_id(), "project_id": project_id, "kind": kind,
                   "name": name or BRANCH_NAMES.get(kind) or kind.replace("_", " ").title(),
                   "summary": "", "summary_at": None, "sort": sort, "created_at": time.time()}
            self._c.execute(
                "INSERT INTO branches (id,project_id,kind,name,summary,summary_at,sort,created_at)"
                " VALUES (:id,:project_id,:kind,:name,:summary,:summary_at,:sort,:created_at)", row)
            self._commit()
            return self.branch(project_id, kind)

    # ── the board ──────────────────────────────────────────────────────────

    def board(self, project_id: str) -> dict:
        """One project's board: its branches, and its cards by column in order."""
        with self._lock:
            project = self.get_project(project_id)
            if project is None:
                raise ValueError("no such project")
            rows = self._all(
                _CARD_SELECT
                + " WHERE c.project_id=? ORDER BY c.column, c.position", (project_id,))
            cards = [self._card(r) for r in rows]
            columns = {col: [c for c in cards if c["column"] == col] for col in COLUMNS}
            return {"project": project,
                    "branches": self._branch_views(project_id, cards),
                    "columns": columns}

    def cards(self, project_id: str | None = None) -> list[dict]:
        q = _CARD_SELECT
        args: tuple = ()
        if project_id:
            q += " WHERE c.project_id=?"
            args = (project_id,)
        q += " ORDER BY c.column, c.position"
        return [self._card(r) for r in self._all(q, args)]

    def get_card(self, card_id: str, agent: bool = True) -> dict | None:
        r = self._one(
            _CARD_SELECT
            + " WHERE c.id=?", (card_id,))
        return self._card(r, agent=agent) if r else None

    def card_by_ustabasi(self, ticket_id: int) -> dict | None:
        r = self._one(
            _CARD_SELECT
            + " WHERE c.ustabasi_id=?", (int(ticket_id),))
        return self._card(r) if r else None

    def create_card(self, project_id: str, title: str, summary: str = "",
                    branch: str = "engineering", column: str = "ice_box",
                    executor: str | None = None, machine: str | None = None,
                    repo: str | None = None, agent: dict | None = None,
                    ustabasi_id: int | None = None,
                    position: int | None = 0, *, assignee: str = "",
                    priority: Any = "none", labels: Any = None,
                    created_by: str = "", request_ref: str | None = None,
                    request_of: str = "", ticket_title: Any = "",
                    plan: dict | None = None) -> dict:
        """A card, from the human face alone.

        Everything but the project and the title is optional, which is the
        point: a card written
        down while talking is a line and nothing else, and the agent face is
        filled in later — or never, because nobody runs an agent on it.

        A new card lands at the **top** of its column by default. `ice_box` is
        where a thought goes so it is not lost and `queued` is a priority order,
        and in both the thing just written down is the thing on your mind. The
        import passes `None` instead, which is the bottom: those cards are
        older than the board and arrive oldest first.

        It takes the next number of its product (`seq`, said as DIV-12) and
        writes a `created` event saying who wrote it down: `created_by`, empty
        for a card the mirror made. `plan` is its planning marks
        (`PLAN_FIELDS`), checked as `edit_item` checks them; without it a card
        is a task in the backlog.
        """
        title = utf8.text(title or "").strip()
        if not title:
            raise ValueError("a card needs a title")
        if column not in COLUMNS:
            raise ValueError(f"no such column: {column}")
        if executor is not None and executor not in EXECUTORS:
            raise ValueError(f"no such executor: {executor}")
        project = self.get_project(project_id)
        if project is None:
            raise ValueError("no such project")
        b = self.branch(project_id, branch)
        if b is None:
            raise ValueError(f"no such branch: {branch}")
        agent = agent or {}
        marks = {"assignee": person_key(assignee), "priority": card_priority(priority),
                 "labels": json.dumps(card_labels(labels)),
                 "created_by": person_key(created_by), "request_ref": request_ref or None,
                 "request_of": request_of or "", "ticket_title": card_ticket_title(ticket_title)}
        now = time.time()
        row = {
            "id": new_id(), "project_id": project_id, "branch_id": b["id"],
            "column": column, "position": 0,
            "title": title[:MAX_TITLE], "summary": utf8.text(summary or "").strip()[:MAX_SUMMARY],
            "goal": (agent.get("goal") or "").strip(),
            "done_criteria": json.dumps(_lines(agent.get("done_criteria"))),
            "verify_cmd": (agent.get("verify_cmd") or "").strip(),
            "constraints": json.dumps(_lines(agent.get("constraints"))),
            "paths": json.dumps(_lines(agent.get("paths"))),
            "notes": (agent.get("notes") or "").strip(),
            "executor": executor, "machine": machine,
            "repo": repo or (project["repos"][0] if project["repos"] else None),
            "ustabasi_id": ustabasi_id, "agent_status": None, "agent_status_at": None,
            "agent_detail": "",
            "created_at": now, "updated_at": now, "moved_at": now,
            "seq": None, **marks,
        }
        draft = {"id": "", "project_id": project_id, "kind": "task", "epic_id": "",
                 "parent_id": "", "sprint_id": "", "start_at": None, "due_at": None}
        row.update(self._planning(draft, {k: v for k, v in (plan or {}).items()
                                          if k in PLAN_FIELDS})[0])
        cols = ",".join(row)
        vals = ",".join(":" + k for k in row)
        with self._lock:
            try:
                n = self._one("SELECT COUNT(*) FROM cards WHERE project_id=? AND column=?",
                              (project_id, column))[0]
                row["position"] = n if position is None else max(0, min(int(position), n))
                self._c.execute("UPDATE cards SET position = position + 1"
                                " WHERE project_id=? AND column=? AND position >= ?",
                                (project_id, column, row["position"]))
                row["seq"] = self._take_seq(project_id)
                self._c.execute(f"INSERT INTO cards ({cols}) VALUES ({vals})", row)
                self._event(row["id"], "created", row["created_by"],
                            {"column": column}, at=now)
            except sqlite3.Error:
                # A unique index said no (a ticket or a request that has its
                # card already): nothing of this attempt may be committed by
                # the next write, the positions it opened least of all.
                self._c.rollback()
                raise
            self._commit()
        return self.get_card(row["id"])

    def _take_seq(self, project_id: str) -> int:
        """The next number on a product, taken. Called under the lock, inside
        the write that uses it. Never lower than one already given, whatever
        `next_seq` says."""
        with self._lock:
            have = self._one("SELECT next_seq FROM projects WHERE id=?",
                             (project_id,))
            top = self._one("SELECT COALESCE(MAX(seq), 0) FROM cards WHERE project_id=?",
                            (project_id,))[0]
            seq = max(int(top) + 1, int((have[0] if have else None) or 1))
            self._c.execute("UPDATE projects SET next_seq=? WHERE id=?", (seq + 1, project_id))
            return seq

    def _event(self, card_id: str, kind: str, who: str, data: dict,
               at: float | None = None) -> dict:
        """One line of a card's history, written inside the caller's write."""
        if kind not in EVENT_KINDS:
            raise ValueError(f"no such event: {kind}")
        row = {"card_id": card_id, "at": at or time.time(), "kind": kind,
               "who": who or "", "data": json.dumps(data or {}, ensure_ascii=False)}
        with self._lock:
            cur = self._c.execute(
                "INSERT INTO card_events (card_id, at, kind, who, data)"
                " VALUES (:card_id, :at, :kind, :who, :data)", row)
            try:
                eid = cur.lastrowid
            finally:
                cur.close()
            if kind in CAPPED_EVENTS:
                self._c.execute(
                    "DELETE FROM card_events WHERE card_id=? AND kind=? AND id NOT IN"
                    " (SELECT id FROM card_events WHERE card_id=? AND kind=?"
                    " ORDER BY id DESC LIMIT ?)", (card_id, kind, card_id, kind, MAX_COMMENTS))
        return {"id": eid, "at": row["at"], "kind": kind, "who": row["who"],
                "data": data or {}}

    def add_event(self, card_id: str, kind: str, who: str, data: dict) -> dict:
        """One line of a card's history, on its own: a comment, an answer, a
        request's new state. Appended, never rewritten; of comments and of a
        request's states the newest `MAX_COMMENTS` are kept."""
        with self._lock:
            ev = self._event(card_id, kind, who, data)
            self._commit()
        return ev

    def events(self, card_id: str, limit: int = MAX_ACTIVITY) -> list[dict]:
        """The newest `limit` lines of a card's history, oldest first."""
        rows = self._all(
            "SELECT id, at, kind, who, data FROM card_events WHERE card_id=?"
            " ORDER BY id DESC LIMIT ?", (card_id, int(limit)))
        return [{"id": r["id"], "at": r["at"], "kind": r["kind"], "who": r["who"] or "",
                 "data": _json(r["data"], {})} for r in reversed(rows)]

    def request_states(self) -> dict[str, dict]:
        """The latest `request` event's values, by card: where each production
        request stands as this board last wrote it down."""
        rows = self._all(
            "SELECT card_id, data FROM card_events WHERE id IN"
            " (SELECT MAX(id) FROM card_events WHERE kind='request' GROUP BY card_id)"
        )
        return {r["card_id"]: _json(r["data"], {}) for r in rows}

    def request_state(self, card_id: str) -> dict | None:
        r = self._one(
            "SELECT data FROM card_events WHERE card_id=? AND kind='request'"
            " ORDER BY id DESC LIMIT 1", (card_id,))
        return _json(r["data"], {}) if r else None

    def start_owed(self, card_id: str) -> bool:
        """Whether a card in In Progress is there by a move that asked for it
        to be started: its last change of column was into In Progress, and it
        has not changed hands on the company board since.

        True right after such a move, and still true when the filing it asked
        for failed, which is how sending the same move again files it. Not
        true of a card that became the agent's while it was already sitting
        there: nobody moved an agent's card, so putting the column in order
        starts nothing."""
        r = self._one(
            "SELECT kind, data FROM card_events WHERE card_id=? AND kind IN"
            " ('moved', 'assignee') ORDER BY id DESC LIMIT 1", (card_id,))
        return (r is not None and r["kind"] == "moved"
                and _json(r["data"], {}).get("to") == "in_progress")

    def card_by_request(self, ref: str) -> dict | None:
        r = self._one(_CARD_SELECT + " WHERE c.request_ref=?", (ref,))
        return self._card(r) if r else None

    def people_keys(self) -> set[str]:
        """Every person the board names somewhere: who has a card, who wrote
        one down, who said something under one."""
        keys: set[str] = set()
        with self._lock:
            for sql in ("SELECT DISTINCT assignee FROM cards",
                        "SELECT DISTINCT created_by FROM cards",
                        "SELECT DISTINCT who FROM card_events"):
                keys.update(r[0] for r in self._all(sql) if r[0])
        return keys

    def move(self, card_id: str, column: str, position: int | None = None,
             who: str = "") -> dict:
        """Put a card in a column, at a place in it. The one human action.

        This is the only method that writes `column` or `position`, and nothing
        the mirror does calls it. That is the rule the whole board rests on: a
        worker that starts, stalls, asks or fails at four in the morning leaves
        every card exactly where it was left. (The writes are `_place`'s, which
        `edit_item` shares for the one edit that is also a move.)

        `position` is an index in the target column after the card has left
        wherever it was — `0` is the top, past the end is the bottom, and
        omitting it means the bottom of a column the card is arriving in and
        no move at all within the one it is already in.

        A move to another column is a `moved` event, `{from, to}`, by `who`:
        a person's key, or empty for the mirror following a ticket.
        """
        if column not in COLUMNS:
            raise ValueError(f"no such column: {column}")
        card = self.get_card(card_id)
        if card is None:
            raise ValueError("no such card")
        same = card["column"] == column
        if same and position is None:
            return card
        if position is not None:
            position = int(position)            # refused here, before anything is written
        with self._lock:
            self._place(card, column, position, who, time.time())
            self._commit()
        return self.get_card(card_id)

    def _place(self, card: dict, column: str, position: int | None, who: str,
               now: float) -> None:
        """`move`'s own writes, under the lock and inside the caller's write."""
        with self._lock:
            # Close the gap the card leaves behind, then open one where it goes.
            self._c.execute(
                "UPDATE cards SET position = position - 1"
                " WHERE project_id=? AND column=? AND position > ?",
                (card["project_id"], card["column"], card["position"]))
            n = self._one(
                "SELECT COUNT(*) FROM cards WHERE project_id=? AND column=? AND id!=?",
                (card["project_id"], column, card["id"]))[0]
            at = n if position is None else max(0, min(position, n))
            self._c.execute(
                "UPDATE cards SET position = position + 1"
                " WHERE project_id=? AND column=? AND position >= ? AND id!=?",
                (card["project_id"], column, at, card["id"]))
            self._c.execute(
                "UPDATE cards SET column=?, position=?, updated_at=?, moved_at=? WHERE id=?",
                (column, at, now, now, card["id"]))
            if card["column"] != column:
                self._event(card["id"], "moved", who, {"from": card["column"], "to": column},
                            at=now)

    def set_executor(self, card_id: str, executor: str | None,
                     machine: str | None = None) -> dict:
        """Who does this one, or nobody.

        Clearing it is an ordinary thing to do — a card whose agent was the
        wrong guess goes back to having none rather than to having `human` —
        so `None` is a value and not a missing argument.
        """
        if executor is not None and executor not in EXECUTORS:
            raise ValueError(f"no such executor: {executor}")
        if self.get_card(card_id) is None:
            raise ValueError("no such card")
        with self._lock:
            self._c.execute(
                "UPDATE cards SET executor=?, machine=COALESCE(?, machine), updated_at=?"
                " WHERE id=?", (executor, machine, time.time(), card_id))
            self._commit()
        return self.get_card(card_id)

    def update_card(self, card_id: str, **fields: Any) -> dict:
        """The faces, and the few marks that are not the column.

        This is how a card written down in one line grows an agent face: a goal
        and done criteria are filled in when somebody gets round to it, not
        when the card is made.

        `column` and `position` are not in the allowed set on purpose, and
        neither are `executor`, `ustabasi_id` or anything the mirror writes.
        They each have a method of their own, and a field that could be written
        from two places is how a status update ends up dragging a card.
        """
        human = {"title", "summary", "repo", "machine"}
        agent_text = {"goal", "verify_cmd", "notes"}
        agent_lists = {"done_criteria", "constraints", "paths"}
        out: dict[str, Any] = {}
        for k, v in fields.items():
            if k in human or k in agent_text:
                out[k] = utf8.text(v or "").strip()
            elif k in agent_lists:
                out[k] = json.dumps(_lines(v))
        if "title" in out:
            if not out["title"]:
                raise ValueError("a card needs a title")
            out["title"] = out["title"][:MAX_TITLE]
        if "summary" in out:
            out["summary"] = out["summary"][:MAX_SUMMARY]
        if not out:
            return self.get_card(card_id)
        out["updated_at"] = time.time()
        sets = ",".join(f"{k}=:{k}" for k in out)
        out["id"] = card_id
        with self._lock:
            self._c.execute(f"UPDATE cards SET {sets} WHERE id=:id", out)
            self._commit()
        return self.get_card(card_id)

    def edit_item(self, card_id: str, who: str = "", admin: bool = False,
                  **fields: Any) -> dict:
        """The company board's edit: the human face and the marks a board row
        carries — `title`, `summary`, `ticket_title`, `assignee` (`{kind:
        person|agent, key?}`), `priority`, `labels`. Only what is sent is
        touched.

        Each mark that changes is an event, `{from, to}`, by `who`; the face is
        not, because a title somebody fixed a typo in is not news. A card the
        queue already holds a ticket for stays the agent's: handing it to a
        person would leave a worker running on a card that says nobody is.

        Handed to the agent by anybody but the admin, a card goes to the top of
        `ice_box` in the same write, as one they create for the agent does: an
        agent's card is never anywhere else by their doing, not for a moment.
        """
        card = self.get_card(card_id)
        if card is None:
            raise ValueError("no such card")
        out: dict[str, Any] = {}
        events: list[tuple[str, dict]] = []
        if "title" in fields:
            title = " ".join(utf8.text(str(fields["title"] or "")).split())
            if not title:
                raise ValueError("a card needs a title")
            out["title"] = title[:MAX_TITLE]
        if "summary" in fields:
            out["summary"] = utf8.text(str(fields["summary"] or "")).strip()[:MAX_SUMMARY]
        if "ticket_title" in fields:
            out["ticket_title"] = card_ticket_title(fields["ticket_title"])
        if "assignee" in fields:
            executor, key = item_assignee(fields["assignee"], card["executor"])
            if card["ustabasi_id"] and executor != "coding_agent":
                raise ValueError("this card has a ticket in the queue; it stays the agent's")
            was = {"kind": "agent"} if is_agent_item(card) else {"kind": "person",
                                                                  "key": card["assignee"]}
            now = {"kind": "agent"} if executor == "coding_agent" else {"kind": "person",
                                                                        "key": key}
            if was != now:
                out["executor"], out["assignee"] = executor, key
                events.append(("assignee", {"from": was, "to": now}))
        if "priority" in fields:
            priority = card_priority(fields["priority"])
            if priority != card["priority"]:
                out["priority"] = priority
                events.append(("priority", {"from": card["priority"], "to": priority}))
        if "labels" in fields:
            labels = card_labels(fields["labels"])
            if labels != card["labels"]:
                out["labels"] = json.dumps(labels, ensure_ascii=False)
                events.append(("labels", {"from": card["labels"], "to": labels}))
        planned, said = self._planning(card, {k: fields[k] for k in PLAN_FIELDS if k in fields})
        out.update(planned)
        events += said
        if not out:
            return card
        out["updated_at"] = time.time()
        sets = ",".join(f"{k}=:{k}" for k in out)
        out["id"] = card_id
        with self._lock:
            self._c.execute(f"UPDATE cards SET {sets} WHERE id=:id", out)
            for kind, data in events:
                self._event(card_id, kind, who, data, at=out["updated_at"])
            if (not admin and out.get("executor") == "coding_agent"
                    and card["column"] != "ice_box"):
                self._place(card, "ice_box", 0, who, out["updated_at"])
            self._commit()
        return self.get_card(card_id)

    # ── planning: kinds, sprints, the backlog's order, meetings ───────────

    def _planning(self, card: dict, fields: dict) -> tuple[dict, list[tuple[str, dict]]]:
        """The planning marks `fields` changes on `card`, checked, as columns
        to write and the events that say so. Shared by `create_card` (a draft
        with no id yet) and `edit_item`.

        What a card is decides what it may hang on: an epic has no epic, no
        parent and no sprint; only a subtask has a parent, and it must; an
        epic, a parent and a sprint are of the same product, and a sprint that
        is closed takes nothing more.
        """
        with self._lock:
            kind = card_kind(fields["kind"]) if "kind" in fields else card["kind"]
            got = {k: (str(fields[k] or "") if k in fields else card[k])
                   for k in ("epic_id", "parent_id", "sprint_id")}
            if kind == "epic":
                if any(k in fields and got[k] for k in got):
                    raise ValueError("an epic has no epic, parent or sprint")
                got = dict.fromkeys(got, "")
            if kind == "subtask" and not got["parent_id"]:
                raise ValueError("a subtask needs the card it belongs to")
            if kind != "subtask" and got["parent_id"]:
                raise ValueError("only a subtask has a parent")
            if card["id"] and kind != card["kind"]:
                if card["kind"] == "epic" and self._c.execute(
                        "SELECT 1 FROM cards WHERE epic_id=? LIMIT 1", (card["id"],)).fetchone():
                    raise ValueError("this epic still has cards in it")
                if kind in ("epic", "subtask") and self._c.execute(
                        "SELECT 1 FROM cards WHERE parent_id=? LIMIT 1", (card["id"],)).fetchone():
                    raise ValueError("this card has subtasks of its own")
            for key, want in (("epic_id", ("epic",)), ("parent_id", ("story", "task", "bug"))):
                ref = got[key]
                if ref and ref != card[key]:
                    other = self.get_card(ref, agent=False)
                    if (other is None or other["id"] == card["id"]
                            or other["project_id"] != card["project_id"] or other["kind"] not in want):
                        raise ValueError(f"no such {'epic' if key == 'epic_id' else 'card'} on this product")
            if got["sprint_id"] and got["sprint_id"] != card["sprint_id"]:
                sprint = self.get_sprint(got["sprint_id"])
                if sprint is None or sprint["project_id"] != card["project_id"]:
                    raise ValueError("no such sprint on this product")
                if sprint["state"] == "closed":
                    raise ValueError("that sprint is closed")
            out: dict[str, Any] = {}
            events: list[tuple[str, dict]] = []
            if kind != card["kind"]:
                out["kind"] = kind
                events.append(("kind", {"from": card["kind"], "to": kind}))
            for key, event in (("epic_id", "epic"), ("parent_id", "parent"), ("sprint_id", "sprint")):
                if got[key] != card[key]:
                    out[key] = got[key]
                    events.append((event, {"from": card[key], "to": got[key]}))
            for key in ("start_at", "due_at"):
                if key in fields:
                    when = parse_when(fields[key])
                    if when != card[key]:
                        out[key] = when
            start = out.get("start_at", card["start_at"])
            due = out.get("due_at", card["due_at"])
            if start is not None and due is not None and due < start:
                raise ValueError("it cannot end before it starts")
            return out, events

    def plan(self, card_id: str, sprint_id: str, before: str | None = None,
             who: str = "") -> dict:
        """Put a card in a sprint, or in the backlog (`sprint_id` ''), in front
        of `before` there or at the end. The backlog's drag: the order of every
        list is written out again whole, which a list of a few hundred cards
        does not notice."""
        card = self.get_card(card_id, agent=False)
        if card is None:
            raise ValueError("no such card")
        if card["kind"] == "epic":
            raise ValueError("an epic is not planned into a sprint")
        sprint_id = str(sprint_id or "")
        if sprint_id != card["sprint_id"]:
            self._planning(card, {"sprint_id": sprint_id})        # checked, not written
        with self._lock:
            rows = self._c.execute(
                "SELECT id, rank, created_at FROM cards WHERE project_id=? AND sprint_id=?"
                " AND kind!='epic' AND id!=?", (card["project_id"], sprint_id, card_id)).fetchall()
            ids = [r[0] for r in sorted(rows, key=lambda r: plan_order(r[1], r[2]))]
            ids.insert(ids.index(before) if before in ids else len(ids), card_id)
            now = time.time()
            self._c.executemany("UPDATE cards SET rank=? WHERE id=?",
                                [(float(i), cid) for i, cid in enumerate(ids)])
            if sprint_id != card["sprint_id"]:
                self._c.execute("UPDATE cards SET sprint_id=?, updated_at=? WHERE id=?",
                                (sprint_id, now, card_id))
                self._event(card_id, "sprint", who, {"from": card["sprint_id"], "to": sprint_id},
                            at=now)
            self._commit()
        return self.get_card(card_id)

    def sprints(self, project_id: str | None = None) -> list[dict]:
        """A product's sprints, or every product's, newest first, each with
        how many of its cards are done: counted now while it runs, and as it
        ended once it is closed."""
        with self._lock:
            q, args = "SELECT * FROM sprints", ()
            if project_id:
                q, args = q + " WHERE project_id=?", (project_id,)
            rows = self._c.execute(q + " ORDER BY seq DESC", args).fetchall()
            counts = {r[0]: r[1:] for r in self._c.execute(
                "SELECT sprint_id, SUM(column='done'), SUM(column IN ('in_progress','review')),"
                " COUNT(*) FROM cards WHERE sprint_id!='' AND kind!='epic' GROUP BY sprint_id")}
            return [self._sprint(r, counts.get(r["id"])) for r in rows]

    def get_sprint(self, sprint_id: str) -> dict | None:
        with self._lock:
            r = self._c.execute("SELECT * FROM sprints WHERE id=?", (sprint_id,)).fetchone()
            if r is None:
                return None
            n = self._c.execute(
                "SELECT SUM(column='done'), SUM(column IN ('in_progress','review')), COUNT(*)"
                " FROM cards WHERE sprint_id=? AND kind!='epic'", (sprint_id,)).fetchone()
            return self._sprint(r, n)

    @staticmethod
    def _sprint(r: sqlite3.Row, n) -> dict:
        done, doing, total = (int(x or 0) for x in (n or (0, 0, 0)))
        if r["state"] == "closed":
            done, doing = int(r["done_count"] or 0), 0
            total = done + int(r["carried_count"] or 0)
        return {"id": r["id"], "project_id": r["project_id"], "seq": r["seq"],
                "name": r["name"], "goal": r["goal"] or "", "state": r["state"],
                "start_at": r["start_at"], "end_at": r["end_at"],
                "done": done, "doing": doing, "total": total,
                "carried": r["carried_count"], "started_at": r["started_at"],
                "closed_at": r["closed_at"]}

    def create_sprint(self, project_id: str, name: Any = "", goal: Any = "",
                      start_at: Any = None, end_at: Any = None) -> dict:
        """A planned sprint. Unnamed, it is "Sprint N"; undated, it starts where
        the product's last one ends and lasts `SPRINT_DAYS`."""
        if self.get_project(project_id) is None:
            raise ValueError("no such project")
        with self._lock:
            seq, last = self._c.execute(
                "SELECT COALESCE(MAX(seq), 0) + 1, MAX(end_at) FROM sprints WHERE project_id=?",
                (project_id,)).fetchone()
            start = parse_when(start_at)
            if start is None:
                start = last if last else time.time()
            end = parse_when(end_at)
            if end is None:
                end = start + SPRINT_DAYS * 86400
            if end < start:
                raise ValueError("a sprint cannot end before it starts")
            now = time.time()
            row = {"id": new_id(), "project_id": project_id, "seq": seq,
                   "name": sprint_name(name) or f"Sprint {seq}", "goal": sprint_goal(goal),
                   "start_at": start, "end_at": end, "state": "planned", "created_at": now}
            self._c.execute(f"INSERT INTO sprints ({','.join(row)})"
                            f" VALUES ({','.join(':' + k for k in row)})", row)
            self._commit()
        return self.get_sprint(row["id"])

    def update_sprint(self, sprint_id: str, **fields: Any) -> dict:
        """A sprint's name, goal and days; only what is sent."""
        sprint = self.get_sprint(sprint_id)
        if sprint is None:
            raise ValueError("no such sprint")
        out: dict[str, Any] = {}
        if "name" in fields:
            out["name"] = sprint_name(fields["name"]) or sprint["name"]
        if "goal" in fields:
            out["goal"] = sprint_goal(fields["goal"])
        for key in ("start_at", "end_at"):
            if key in fields:
                when = parse_when(fields[key])
                if when is None:
                    raise ValueError("a sprint has a start and an end")
                out[key] = when
        if out.get("end_at", sprint["end_at"]) < out.get("start_at", sprint["start_at"]):
            raise ValueError("a sprint cannot end before it starts")
        if out:
            sets = ",".join(f"{k}=:{k}" for k in out)
            with self._lock:
                self._c.execute(f"UPDATE sprints SET {sets} WHERE id=:id", {**out, "id": sprint_id})
                self._commit()
        return self.get_sprint(sprint_id)

    def start_sprint(self, sprint_id: str) -> dict:
        """A planned sprint, started: the one its product's board shows."""
        sprint = self.get_sprint(sprint_id)
        if sprint is None:
            raise ValueError("no such sprint")
        if sprint["state"] != "planned":
            raise ValueError("only a planned sprint can be started")
        with self._lock:
            if self._c.execute("SELECT 1 FROM sprints WHERE project_id=? AND state='active'",
                               (sprint["project_id"],)).fetchone():
                raise ValueError("this product already has an active sprint; complete it first")
            self._c.execute("UPDATE sprints SET state='active', started_at=? WHERE id=?",
                            (time.time(), sprint_id))
            self._commit()
        return self.get_sprint(sprint_id)

    def complete_sprint(self, sprint_id: str, to: str = "", who: str = "") -> dict:
        """Close the active sprint. What is done stays in it; what is not
        moves on to `to`, a planned sprint of the same product, or to the
        backlog (''), with a `sprint` event on each card that moved. The
        counts it ended with are kept on the sprint."""
        sprint = self.get_sprint(sprint_id)
        if sprint is None:
            raise ValueError("no such sprint")
        if sprint["state"] != "active":
            raise ValueError("only the active sprint can be completed")
        to = str(to or "")
        if to:
            target = self.get_sprint(to)
            if (target is None or target["project_id"] != sprint["project_id"]
                    or target["state"] != "planned"):
                raise ValueError("unfinished cards go to a planned sprint of this product, or to the backlog")
        with self._lock:
            rows = self._c.execute(
                "SELECT id, column, agent_status FROM cards WHERE sprint_id=? AND kind!='epic'",
                (sprint_id,)).fetchall()
            done = sum(1 for r in rows if r[1] == "done")
            left = [r[0] for r in rows if r[1] != "done" and r[2] != "cancelled"]
            now = time.time()
            for cid in left:
                self._c.execute("UPDATE cards SET sprint_id=?, updated_at=? WHERE id=?",
                                (to, now, cid))
                self._event(cid, "sprint", who, {"from": sprint_id, "to": to}, at=now)
            self._c.execute("UPDATE sprints SET state='closed', closed_at=?, done_count=?,"
                            " carried_count=? WHERE id=?", (now, done, len(left), sprint_id))
            self._commit()
        return self.get_sprint(sprint_id)

    def delete_sprint(self, sprint_id: str, who: str = "") -> None:
        """A planned sprint, gone; its cards go back to the backlog."""
        sprint = self.get_sprint(sprint_id)
        if sprint is None:
            raise ValueError("no such sprint")
        if sprint["state"] != "planned":
            raise ValueError("only a planned sprint can be deleted")
        with self._lock:
            now = time.time()
            for (cid,) in self._c.execute("SELECT id FROM cards WHERE sprint_id=?",
                                          (sprint_id,)).fetchall():
                self._c.execute("UPDATE cards SET sprint_id='', updated_at=? WHERE id=?", (now, cid))
                self._event(cid, "sprint", who, {"from": sprint_id, "to": ""}, at=now)
            self._c.execute("UPDATE meetings SET sprint_id='' WHERE sprint_id=?", (sprint_id,))
            self._c.execute("DELETE FROM sprints WHERE id=?", (sprint_id,))
            self._commit()

    def epic_progress(self) -> dict[str, dict]:
        """Every epic's cards, done and all, counted over the whole board."""
        with self._lock:
            return {r[0]: {"done": int(r[1] or 0), "total": int(r[2])} for r in self._c.execute(
                "SELECT epic_id, SUM(column='done'), COUNT(*) FROM cards WHERE epic_id!=''"
                " GROUP BY epic_id")}

    def meetings(self, project_id: str | None = None) -> list[dict]:
        """A product's meetings, or every product's, the latest first."""
        with self._lock:
            q, args = "SELECT * FROM meetings", ()
            if project_id:
                q, args = q + " WHERE project_id=?", (project_id,)
            return [self._meeting(r) for r in
                    self._c.execute(q + " ORDER BY at DESC, created_at DESC", args).fetchall()]

    def get_meeting(self, meeting_id: str) -> dict | None:
        with self._lock:
            r = self._c.execute("SELECT * FROM meetings WHERE id=?", (meeting_id,)).fetchone()
            return self._meeting(r) if r else None

    @staticmethod
    def _meeting(r: sqlite3.Row) -> dict:
        return {"id": r["id"], "project_id": r["project_id"], "title": r["title"],
                "at": r["at"], "sprint_id": r["sprint_id"] or "",
                "attendees": _json(r["attendees"], []), "points": _json(r["points"], []),
                "decisions": _json(r["decisions"], []), "created_by": r["created_by"] or "",
                "created_at": r["created_at"], "updated_at": r["updated_at"]}

    def _meeting_fields(self, project_id: str, fields: dict) -> dict:
        out: dict[str, Any] = {}
        if "title" in fields:
            title = " ".join(str(fields["title"] or "").split())[:MAX_MEETING_TITLE]
            if not title:
                raise ValueError("a meeting needs a title")
            out["title"] = title
        if "at" in fields:
            out["at"] = parse_when(fields["at"])
        if "sprint_id" in fields:
            sid = str(fields["sprint_id"] or "")
            sprint = self.get_sprint(sid) if sid else None
            if sid and (sprint is None or sprint["project_id"] != project_id):
                raise ValueError("no such sprint on this product")
            out["sprint_id"] = sid
        if "attendees" in fields:
            raw = fields["attendees"]
            if not isinstance(raw, (list, tuple)):
                raise ValueError("attendees are a list of people")
            out["attendees"] = json.dumps(list(dict.fromkeys(person_key(k) for k in raw if k)))
        return out

    def create_meeting(self, project_id: str, created_by: str = "", **fields: Any) -> dict:
        if self.get_project(project_id) is None:
            raise ValueError("no such project")
        row = {"title": "", "at": None, "sprint_id": "", "attendees": "[]",
               **self._meeting_fields(project_id, {"title": "", **fields})}
        now = time.time()
        row.update(id=new_id(), project_id=project_id, created_by=person_key(created_by),
                   points="[]", decisions="[]", created_at=now, updated_at=now)
        with self._lock:
            self._c.execute(f"INSERT INTO meetings ({','.join(row)})"
                            f" VALUES ({','.join(':' + k for k in row)})", row)
            self._commit()
        return self.get_meeting(row["id"])

    def update_meeting(self, meeting_id: str, **fields: Any) -> dict:
        """A meeting's title, time, sprint and attendees; only what is sent."""
        meeting = self.get_meeting(meeting_id)
        if meeting is None:
            raise ValueError("no such meeting")
        out = self._meeting_fields(meeting["project_id"], fields)
        if out:
            out["updated_at"] = time.time()
            sets = ",".join(f"{k}=:{k}" for k in out)
            with self._lock:
                self._c.execute(f"UPDATE meetings SET {sets} WHERE id=:id", {**out, "id": meeting_id})
                self._commit()
        return self.get_meeting(meeting_id)

    def meeting_entry(self, meeting_id: str, which: str, op: str, entry_id: str = "",
                      **fields: Any) -> dict:
        """Add, change or remove one talking point (`which` = points) or
        decision (decisions). Read and written back under the lock, so two
        people adding a point at once both keep theirs. A point is `{id, text,
        done, who}`, a decision `{id, text, item_id}`."""
        if which not in ("points", "decisions"):
            raise ValueError("a meeting has points and decisions")
        if op not in ("add", "update", "remove"):
            raise ValueError("an entry is added, updated or removed")
        with self._lock:
            r = self._c.execute(f"SELECT {which} FROM meetings WHERE id=?", (meeting_id,)).fetchone()
            if r is None:
                raise ValueError("no such meeting")
            entries: list[dict] = _json(r[0], [])
            if op == "add":
                if len(entries) >= MAX_ENTRIES:
                    raise ValueError(f"a meeting has at most {MAX_ENTRIES} of these")
                entry = {"id": new_id(), "text": ""}
                entry.update({"done": False, "who": ""} if which == "points" else {"item_id": ""})
                entries.append(entry)
            else:
                entry = next((e for e in entries if e.get("id") == entry_id), None)
                if entry is None:
                    raise ValueError("no such entry")
                if op == "remove":
                    entries.remove(entry)
            if op != "remove":
                if "text" in fields or op == "add":
                    text = " ".join(str(fields.get("text") or "").split())[:MAX_ENTRY]
                    if not text:
                        raise ValueError("it needs something in it")
                    entry["text"] = text
                if which == "points":
                    if "done" in fields:
                        entry["done"] = bool(fields["done"])
                    if "who" in fields:
                        entry["who"] = person_key(fields["who"])
                elif "item_id" in fields:
                    entry["item_id"] = str(fields["item_id"] or "")
            self._c.execute(f"UPDATE meetings SET {which}=?, updated_at=? WHERE id=?",
                            (json.dumps(entries, ensure_ascii=False), time.time(), meeting_id))
            self._commit()
        return self.get_meeting(meeting_id)

    def share_minutes(self, sender: str, to: list[str], minutes: dict) -> None:
        """Minutes from `sender` for each of `to`. What nobody read within
        `MINUTES_KEEP_S`, and past the newest `MINUTES_KEPT` of a person, goes:
        a Divan that stopped reading does not fill this one's disk."""
        now, body = time.time(), json.dumps(minutes, ensure_ascii=False)
        with self._lock:
            self._c.executemany("INSERT INTO minutes (to_key, from_key, body, at) VALUES (?, ?, ?, ?)",
                                [(person_key(k), person_key(sender), body, now) for k in to])
            self._c.execute("DELETE FROM minutes WHERE at < ?", (now - MINUTES_KEEP_S,))
            for key in to:
                self._c.execute("DELETE FROM minutes WHERE to_key=? AND seq NOT IN (SELECT seq FROM minutes"
                                " WHERE to_key=? ORDER BY seq DESC LIMIT ?)", (key, key, MINUTES_KEPT))
            self._commit()

    def minutes_for(self, key: str, since: int, limit: int = 20) -> list[dict]:
        """The minutes shared with `key` after `since`, the oldest first."""
        with self._lock:
            rows = self._c.execute("SELECT seq, from_key, body, at FROM minutes WHERE to_key=? AND seq>?"
                                   " ORDER BY seq LIMIT ?", (key, since, limit)).fetchall()
        return [{"seq": r["seq"], "from": r["from_key"], "minutes": _json(r["body"], {}), "at": r["at"]}
                for r in rows]

    def delete_meeting(self, meeting_id: str) -> None:
        with self._lock:
            self._c.execute("DELETE FROM meetings WHERE id=?", (meeting_id,))
            self._commit()

    def attach_ustabasi(self, card_id: str, ticket_id: int) -> dict:
        """Write the queue's number on the card, which is the agent's from then
        on. Said once, when it is filed.

        The mirror may have got there first. Filing is: hand the spec to the
        CLI, wait for it, then write the number back — and an `ustabasi.list`
        poll landing in that gap sees a ticket with no card and imports it,
        which is precisely what the mirror is for. Left alone that ends as two
        cards for one ticket and a unique index refusing the second, so the
        import's card is folded into the one somebody actually dragged. What it
        carries comes across: the status the queue had already reached, and
        whatever was said under it (a production request's ticket can have
        waited on a card of its own for longer than seconds, `golive`).

        A ticket that is on another production request's card stays there:
        `ValueError`, and nothing is written.
        """
        now = time.time()
        with self._lock:
            dup = self._one(
                "SELECT * FROM cards WHERE ustabasi_id=? AND id!=?",
                (int(ticket_id), card_id))
            if dup is not None and dup["request_ref"]:
                raise ValueError(f"ticket #{int(ticket_id)} is another request's")
            # A card dragged into In Progress and filed is a queued ticket in a
            # column the person chose. `agent_column` is set to what the status
            # would have chosen, so the next poll sees nothing has changed and
            # leaves the card under the thumb that put it there; the first real
            # change — a worker picking it up — moves it, and by then that is
            # the same column.
            status, detail, placed = "queued", "", STATUS_COLUMN["queued"]
            try:
                if dup is not None:
                    status = dup["agent_status"] or status
                    detail = dup["agent_detail"] or ""
                    placed = dup["agent_column"] or placed
                    self._c.execute("UPDATE card_events SET card_id=? WHERE card_id=?"
                                    " AND kind IN ('comment', 'answer')", (card_id, dup["id"]))
                    self._c.execute("DELETE FROM card_events WHERE card_id=?", (dup["id"],))
                    self._c.execute("DELETE FROM cards WHERE id=?", (dup["id"],))
                    # The gap it leaves, closed here rather than by `delete_card`:
                    # this lock is not re-entrant and the whole fold has to be one
                    # transaction, or a reader sees the board with neither card on
                    # it.
                    self._c.execute(
                        "UPDATE cards SET position = position - 1"
                        " WHERE project_id=? AND column=? AND position > ?",
                        (dup["project_id"], dup["column"], dup["position"]))
                self._c.execute(
                    "UPDATE cards SET ustabasi_id=?, executor='coding_agent', agent_status=?,"
                    " agent_detail=?, agent_status_at=?, agent_column=?, updated_at=? WHERE id=?",
                    (int(ticket_id), status, detail, now, placed, now, card_id))
            except sqlite3.Error:
                self._c.rollback()              # half a fold is not a fold
                raise
            self._commit()
        return self.get_card(card_id)

    def placed_by_hand(self, card_id: str, column: str) -> dict | None:
        """Remember that a person put this card where it is.

        The mirror moves a card when the ticket's status means another column,
        and it decides that by comparing the status against `agent_column` —
        where the mirror last placed it. So `column` is the column the ticket's
        status means now (`status_column`, or `ice_box` for a held one), not the
        one the finger chose: the next poll then sees nothing has changed and
        leaves the card under the thumb that put it there, and the first real
        move — a worker picking the ticket up — takes it from there.
        """
        with self._lock:
            self._c.execute(
                "UPDATE cards SET agent_column=?, updated_at=? WHERE id=?",
                (column, time.time(), card_id))
            self._commit()
        return self.get_card(card_id)

    def delete_card(self, card_id: str) -> None:
        card = self.get_card(card_id)
        if card is None:
            return
        with self._lock:
            self._c.execute("DELETE FROM cards WHERE id=?", (card_id,))
            # What hung on it does not hang on nothing: its epic's cards are
            # in none, and its subtasks are tasks of their own.
            self._c.execute("UPDATE cards SET epic_id='' WHERE epic_id=?", (card_id,))
            self._c.execute("UPDATE cards SET parent_id='', kind='task' WHERE parent_id=?",
                            (card_id,))
            self._c.execute(
                "UPDATE cards SET position = position - 1"
                " WHERE project_id=? AND column=? AND position > ?",
                (card["project_id"], card["column"], card["position"]))
            self._commit()

    # ── the mirror ─────────────────────────────────────────────────────────

    def sync_ustabasi(self, snapshot: dict, machine: str | None = None,
                      project_for: Callable[[str], str | None] | None = None) -> dict:
        """Take in what the queue just said, and write down only what is ours.

        Two jobs, and they are not the same one.

        The first is the **import**, and it happens once per ticket: a ticket
        this board has never seen becomes a card on its product's engineering
        branch, and its column is read off its current status — that is the one
        moment a status decides a column, because the tickets predate the board
        and have to land somewhere honest.

        The second is the **mirror**, and it happens on every poll forever
        after: the ticket's status, written onto the card as a mark — and, when
        the status has changed since the card was last placed, the card moved
        into the column that status means (`STATUS_COLUMN`). A ticket that is
        picked up, finishes or is cancelled while nobody is watching moves its
        own card, because nobody is going to drag forty of them by hand. A card
        the mirror has never placed (`agent_column` is NULL: one from before
        this rule) is placed on the first poll, which is the whole of the
        repair an older board needs.

        Neither of them creates a product, and neither writes anything else a
        person owns: no project row, no branch, not even a repository added to
        somebody's product because a ticket mentioned a folder inside it. The
        whole of what this writes is cards and the marks on them. What it cannot
        place goes to the holding place, and `filed` counts the cards it was
        able to move out of there afterwards, once a product claimed their path.

        A ticket that starts from a production request's branch carries the
        sender's words in its goal, so its card is that request's private one
        (`request_of`) from the write that makes it, and a card an older daemon
        made without the mark gets it here, before the read that asked is
        answered. Which card ends up holding the ticket is `golive`'s.
        """
        if not snapshot.get("available"):
            return {"imported": 0, "mirrored": 0, "filed": 0}
        imported = mirrored = filed = 0
        with self._sync:
            for ticket in snapshot.get("tickets") or []:
                card = self.card_by_ustabasi(ticket["id"])
                if card is None:
                    card = self._import_ticket(ticket, machine, project_for)
                    if card is None:
                        continue
                    imported += 1
                    continue
                request = request_of_base(ticket.get("from_branch") or ticket.get("base"))
                if request and not request_person(card):
                    self._keep_private(card["id"], request)
                if self._refile(card, ticket, project_for):
                    filed += 1
                    card = self.get_card(card["id"]) or card
                if self._mirror(card, ticket):
                    mirrored += 1
        return {"imported": imported, "mirrored": mirrored, "filed": filed}

    def _import_ticket(self, ticket: dict, machine: str | None,
                       project_for: Callable[[str], str | None] | None) -> dict | None:
        """A ticket this board has never seen, as a card.

        Null where somebody else got there first. The lock above keeps two
        passes of *this* process apart; a second daemon on the same database —
        a demo instance left running, a worktree's copy — is not something a
        lock in here can see, and the unique index is what says so. Losing that
        race is not an error: the card exists, which is what the import wanted.
        """
        project = self.project_for_ticket(ticket, project_for)
        branch = self._import_branch(project)
        if branch is None:
            # A product with no branch at all is one this import cannot sit on,
            # and adding one is a decision about a product. The holding place
            # has had its engineering branch since the migration.
            project = self.unfiled_project()
            branch = self._import_branch(project)
        status, detail = self._status_of(ticket)
        try:
            card = self.create_card(
                project["id"],
                title=(ticket.get("title") or f"ticket {ticket['id']}"),
                # The sentences the ticket was filed with, where it was filed
                # with any: `card.summary` is the plain-language description a
                # person reads, and it is the whole point of the box. A ticket
                # written without one falls back to what the brief opens on
                # (`opening`) — better than an empty box, and the reason that
                # box used to be full of file paths.
                summary=((ticket.get("summary") or "").strip()
                         or opening(ticket.get("goal") or "")),
                branch=branch["kind"],
                column=column_for(ticket),
                executor="coding_agent", machine=machine, repo=ticket.get("repo"),
                agent={"goal": ticket.get("goal") or "",
                       "done_criteria": ticket.get("done_criteria") or []},
                ustabasi_id=ticket["id"], position=None,
                request_of=request_of_base(ticket.get("from_branch") or ticket.get("base")))
        except sqlite3.IntegrityError:
            # The index refused it: the ticket has a card already.
            return None
        with self._lock:
            self._c.execute(
                "UPDATE cards SET agent_status=?, agent_status_at=?, agent_detail=?,"
                " agent_column=? WHERE id=?",
                (status, time.time(), detail, card["column"], card["id"]))
            self._commit()
        return self.get_card(card["id"])

    def _keep_private(self, card_id: str, request: str) -> None:
        """Mark a card as one production request's: the admin's and the
        sender's to read, and nobody else's."""
        with self._lock:
            self._c.execute("UPDATE cards SET request_of=? WHERE id=?", (request, card_id))
            self._commit()

    def _import_branch(self, project: dict) -> dict | None:
        """The branch an imported card lands on.

        Engineering, which every product gets on the day it is created — or, on
        a product somebody has rearranged, whichever branch it has first. The
        mirror does not add one: a face of a product is a decision too.
        """
        return (self.branch(project["id"], "engineering")
                or (self.branches(project["id"]) or [None])[0])

    def _refile(self, card: dict, ticket: dict,
                project_for: Callable[[str], str | None] | None) -> bool:
        """A card in the holding place, put on the board that now claims it.

        The one move the mirror is allowed, and it is not a move on anybody's
        board: a card lands in the holding place because no product owned its
        folder at the time, and the answer to that is usually somebody creating
        the product a day later. Without this the card would sit under "unfiled"
        for ever and the board it belongs to would look empty.

        Cards that are already on a product's board are never touched. That one
        is where a person put it, and the whole rule of this side is that the
        mirror does not move those.
        """
        if card["project_id"] != self.unfiled_project()["id"]:
            return False
        project = self.project_for_ticket(ticket, project_for)
        if project["id"] == card["project_id"]:
            return False
        return self.rehome(card, project)

    def rehome(self, card: dict, project: dict) -> bool:
        """A card out of the holding place, onto the product that claims it.

        The bottom of the column it is already in: the column was read off the
        ticket's status (or the request's state) when it was filed and is still
        the truest thing said about it, and the order of a column it is
        arriving in is not this side's to guess at. It takes that product's
        next number: a card in the holding place was never on anybody's board,
        so the number it had there was never said on one.
        """
        branch = self._import_branch(project)
        if branch is None:
            return False
        with self._lock:
            n = self._one(
                "SELECT COUNT(*) FROM cards WHERE project_id=? AND column=?",
                (project["id"], card["column"]))[0]
            seq = self._take_seq(project["id"])
            # Planned on no board of the new product: its sprint, epic and
            # parent were the old one's.
            self._c.execute(
                "UPDATE cards SET project_id=?, branch_id=?, position=?, seq=?, updated_at=?,"
                " sprint_id='', epic_id='', parent_id='',"
                " kind=CASE WHEN kind IN ('epic', 'subtask') THEN 'task' ELSE kind END"
                " WHERE id=?", (project["id"], branch["id"], n, seq, time.time(), card["id"]))
            self._c.execute("UPDATE cards SET epic_id='' WHERE epic_id=?", (card["id"],))
            self._c.execute("UPDATE cards SET parent_id='', kind='task' WHERE parent_id=?", (card["id"],))
            # …and the gap it left behind in the holding place.
            self._c.execute(
                "UPDATE cards SET position = position - 1"
                " WHERE project_id=? AND column=? AND position > ?",
                (card["project_id"], card["column"], card["position"]))
            self._commit()
        return True

    def _mirror(self, card: dict, ticket: dict) -> bool:
        """The ticket's status onto the card: the mark, and the column.

        The column moves only when the status has changed since the mirror
        last placed the card — `agent_column` is what it placed by — so a card
        somebody dragged in the meantime is not snapped back on the next poll
        for no reason, and *is* moved the moment the ticket actually goes
        somewhere. A card with no `agent_column` yet has never been placed:
        it is placed now, wherever its status says, which is how boards from
        before this rule come right on their first poll.

        Never the title: the card's is a person's, and what they renamed it to
        after it was filed stays theirs.
        """
        status, detail = self._status_of(ticket)
        target = column_for(ticket)
        # A card made before the human face had a default, or one whose sentences
        # were cleared: it gets the brief's opening on the next pass and keeps it
        # until somebody writes their own. Only into an empty box — the mirror
        # never writes over a person.
        if not (card["summary"] or "").strip():
            said = opening(ticket.get("goal") or "")
            if said:
                with self._lock:
                    self._c.execute("UPDATE cards SET summary=? WHERE id=?", (said, card["id"]))
                    self._commit()
                card = dict(card, summary=said)
        moved = False
        if card["agent_column"] != target:
            if card["column"] != target:
                # `move` takes the lock itself, and it is the one writer of
                # `column`/`position`: the mirror does not learn a second way.
                self.move(card["id"], target)
            moved = True
        if not moved and card["agent_status"] == status and card["agent_detail"] == detail:
            return False
        with self._lock:
            self._c.execute(
                "UPDATE cards SET agent_status=?, agent_detail=?, agent_status_at=?,"
                " agent_column=? WHERE id=?",
                (status, detail, time.time(), target, card["id"]))
            self._commit()
        return True

    @staticmethod
    def _status_of(ticket: dict) -> tuple[str, str]:
        """The queue's word for a ticket, in this side's word, with its line.

        `blocked` splits: a blocked ticket carrying an escalation is *asking*,
        and that is the whole of "waiting on you". One without is stopped and
        nobody has said why yet.

        A question Hermes still has (`held`, put on the ticket by the daemon
        from its record of the queue chat, `server._holds`) is not asking yet:
        the owner, 23 Dec 2026, "if I am not really needed, I do not want to
        see it". Its card reads as work in progress, `running` — the word every
        installed panel and phone already draws as such and counts as nobody's
        wait — until the question is handed to him.
        """
        raw = (ticket.get("status") or "").strip()
        question = (ticket.get("ask") or ticket.get("escalation") or "").strip()
        if raw == "blocked" and question and ticket.get("held"):
            return AGENT_STATUS["running"], ""
        if raw == "blocked":
            return (ASKING if question else BLOCKED), question
        return AGENT_STATUS.get(raw, raw or "queued"), question

    # ── rows into answers ──────────────────────────────────────────────────

    def _project(self, r: sqlite3.Row) -> dict:
        repos = [x["path"] for x in self._all(
            "SELECT path FROM project_repos WHERE project_id=? ORDER BY path",
            (r["id"],))]
        return {"id": r["id"], "name": r["name"], "slug": r["slug"],
                "key": r["key"] or "",
                "summary": r["summary"] or "", "kind": r["kind"] or "",
                "started_at": r["started_at"], "stage": r["stage"] or "",
                "sort": r["sort"],
                "archived": bool(r["archived"]), "hidden": bool(r["hidden"]),
                "company": bool(r["company"]),
                "admins_only": bool(r["admins_only"]),
                "repos": repos,
                "created_at": r["created_at"], "updated_at": r["updated_at"]}

    def _card(self, r: sqlite3.Row, agent: bool = False) -> dict:
        key = r["project_key"] if "project_key" in r.keys() else ""
        out = {
            "id": r["id"], "project_id": r["project_id"], "branch_id": r["branch_id"],
            "branch": r["branch"],
            "column": r["column"], "position": r["position"],
            "title": r["title"], "summary": r["summary"] or "",
            "executor": r["executor"], "machine": r["machine"], "repo": r["repo"],
            "ustabasi_id": r["ustabasi_id"],
            "agent_status": r["agent_status"], "agent_status_at": r["agent_status_at"],
            "agent_detail": r["agent_detail"] or "",
            "agent_column": r["agent_column"],
            "created_at": r["created_at"], "updated_at": r["updated_at"],
            "moved_at": r["moved_at"],
            # The company board's marks. `ref` is the number as it is said,
            # KEY-seq; null on a card the migration has not numbered yet.
            "seq": r["seq"],
            "ref": f"{key}-{r['seq']}" if key and r["seq"] is not None else None,
            "assignee": r["assignee"] or "",
            "priority": r["priority"] or "none",
            "labels": _json(r["labels"], []),
            "created_by": r["created_by"] or "",
            "request_ref": r["request_ref"],
            "request_of": r["request_of"] or "",
            "ticket_title": r["ticket_title"] or "",
            # Planning: what it is, the epic and the card it belongs to, the
            # sprint it is planned into ('' is the backlog), its place in that
            # list, and the days it spans on the roadmap.
            "kind": r["kind"] or "task",
            "epic_id": r["epic_id"] or "",
            "parent_id": r["parent_id"] or "",
            "sprint_id": r["sprint_id"] or "",
            "rank": r["rank"],
            "start_at": r["start_at"], "due_at": r["due_at"],
        }
        if agent:
            # The second face, and only where it was asked for. A board of forty
            # cards has no use for forty sets of constraints, and the rule that
            # agent text stays off the human face is easiest to keep when the
            # two travel separately.
            out["agent"] = {
                "goal": r["goal"] or "",
                "done_criteria": _json(r["done_criteria"], []),
                "verify_cmd": r["verify_cmd"] or "",
                "constraints": _json(r["constraints"], []),
                "paths": _json(r["paths"], []),
                "notes": r["notes"] or "",
            }
        return out

    def _branch_views(self, project_id: str, cards: list[dict]) -> list[dict]:
        """The branch cards of a project page.

        `summary` is whatever was written down for that branch and is usually
        empty: the real sources — the SEO nightly, PostHog, Sentry, the bill —
        are not connected yet, and a branch with nothing to say says nothing
        rather than a made-up number. `cards` is the one figure this side
        genuinely holds.
        """
        out = []
        for b in self.branches(project_id):
            mine = [c for c in cards if c["branch_id"] == b["id"]]
            out.append({
                "id": b["id"], "kind": b["kind"], "name": b["name"],
                "summary": b["summary"] or "", "summary_at": b["summary_at"],
                "cards": {col: sum(1 for c in mine if c["column"] == col) for col in COLUMNS},
                "open": sum(1 for c in mine if c["column"] != "done"),
            })
        return out

    # ── the line a project is read by ──────────────────────────────────────

    def project_view(self, project: dict) -> dict:
        """A project with its branches and one line saying where it stands.

        The line is counted, never guessed: how many agents are running on it,
        how many cards are waiting for a person, and how much is queued behind
        them. "Waiting on you" is the number the dashboard is really for — an
        agent that stopped to ask, one that was turned down, and every card
        whose executor is a person.
        """
        with self._lock:
            cards = self.cards(project["id"])
            running = sum(1 for c in cards if c["agent_status"] == "running")
            waiting = sum(1 for c in cards if _waiting(c))
            queued = sum(1 for c in cards if c["column"] == "queued")
            counts = {col: sum(1 for c in cards if c["column"] == col) for col in COLUMNS}
            return {**project,
                    "branches": self._branch_views(project["id"], cards),
                    # Its own history travels with it: a page that had to ask for it
                    # separately would draw a product's life one round trip after the
                    # product, which on a phone holding four computers is the timeline
                    # arriving last on every screen.
                    "milestones": self.milestones(project["id"]),
                    # …and so does what it is still waiting on. Same reason: a panel
                    # that asked for this separately would draw every product's
                    # blockers one round trip after the product.
                    "open_items": self.open_items(project["id"]),
                    "counts": counts, "running": running, "waiting": waiting,
                    "summary_line": _summary_line(running, waiting, queued)}

    # ── the whole board, for a phone holding several machines ──────────────

    def snapshot(self, machine: str) -> dict:
        """Everything this computer has to say about its board, in one answer.

        The phone is paired with several computers and the project is the
        context, not the machine — so every screen it draws is every machine at
        once, and it has to ask all of them. Asked project by project that is a
        dozen round trips per computer, and a laptop that is asleep costs a
        timeout for each one. One request per machine is the whole of the
        difference: it is asked on connect, when the app comes forward and on a
        slow timer, and a machine that does not answer costs one wait.

        Nothing here is merged or ranked. Which of two machines a project lives
        on, and what a stale one's numbers are worth, is the phone's to work out
        — it is the only party that knows how long ago each machine answered
        (`app/src/divan.ts`). This end's job is to say what is true here and to
        say which computer "here" is.

        `cards` is the open board and this month's finished work: everything
        outside `done`, plus what landed in `done` in the last `DONE_WINDOW_S`
        (Web12 W2 heads that column "this month"). Done grows for ever; the
        counts beside each project say how many are in it altogether, and
        nothing on a dashboard is drawn from a card finished last March.

        `unfiled` is the work no product has claimed, whole: a ticket
        out of a folder this computer's board knows nothing about is a card in
        the holding place, and it travels here so that it can be seen and filed
        rather than quietly waiting in a project nobody made. It is deliberately
        *not* in `projects`: it is in no project's count and on no product's
        board, because a strange folder is not a product, though a question or a
        stopped run on it still counts among what needs a person.

        `activity` is what git says about the repositories those products own —
        the one thing on the answer that is not the board. It is keyed by path
        and not by project so that a phone holding two machines can tell the
        same checkout on both from two halves of one product; which of its
        products each path belongs to is already in `projects`.
        """
        with self._lock:
            projects = self.list_projects()
            mine = {p["id"] for p in projects}
            # A card whose project has been archived belongs to a board nobody is
            # looking at: the lists have to agree, or the phone holds cards of a
            # project it was never told about.
            recent = time.time() - DONE_WINDOW_S
            cards = [c for c in self.cards()
                     if c["project_id"] in mine
                     and (c["column"] != "done" or (c["moved_at"] or 0) >= recent)]
            holder = self.unfiled_project()
            # All of them, `done` included, unlike the boards above. A card in the
            # holding place is not a card somebody has finished with — the column it
            # is in was read off a ticket's status and no person has ever looked at
            # it — so dropping the finished ones would be the one way a ticket out of
            # an unknown folder could still go unseen. The list stays short on its
            # own: a card leaves it as soon as a product claims its path.
            unfiled = self.cards(holder["id"])
            project_views = [self.project_view(p) for p in projects]
        names = {p["id"]: p["name"] for p in projects}
        names[holder["id"]] = holder["name"]
        repos = [path for p in projects for path in p["repos"]]
        return {
            "machine": machine,
            "projects": project_views,
            "cards": cards,
            "unfiled": unfiled,
            "unfiled_project_id": holder["id"],
            # Every agent actually at work on this computer, including one on a
            # card nothing has claimed: a worker is running whether or not the
            # board has worked out whose product it is.
            "agents": [self._agent_view(c, machine, names.get(c["project_id"], ""))
                       for c in cards + unfiled if c["agent_status"] == "running"],
            "activity": activity_of(repos),
            # …and what the code host says about those same repositories, which
            # is the one reading here that leaves the machine. Absent per path
            # where nobody could be asked, and an empty list where nothing is
            # open: the phone draws the two differently.
            "pulls": pulls_of(repos),
        }

    def company(self, under: str = "", *, admin: bool) -> tuple[list[dict], list[dict]]:
        """What the company board draws: every product, and the cards on them.
        Without `admin`, not the products that are for admins only (`sees`):
        the cards come from the products listed, so nothing under one is left.

        The holding place comes last, flagged `hidden`: a production request
        whose repository no product owns waits there, and it has to be
        somewhere the admin can see it. Without `admin`, of its cards only the
        requests and their tickets (`sees`). Done reaches back as far as on
        `snapshot` (`DONE_WINDOW_S`): the column is this month's, and the
        rest of a product's finished work is history rather than a board.

        Each product's `repos` are the names of its repositories, never their
        paths (`repo_names`, with `under` the folder they are checked out in):
        a person's daemon reads them to know which of its clones are the
        product's (`adopt_company`).
        """
        actor = {"admin": admin}
        with self._lock:
            shown = [p for p in self.list_projects() if sees(actor, p)]
            shown.append(self.unfiled_project())
            by_id = {p["id"]: p for p in shown}
            recent = time.time() - DONE_WINDOW_S
            # …and further back, what is done in a sprint that is still running,
            # so a long sprint's board and its count agree.
            running = {r[0] for r in self._c.execute("SELECT id FROM sprints WHERE state!='closed'")}
            cards = [c for c in self.cards()
                     if c["project_id"] in by_id and sees(actor, by_id[c["project_id"]], c)
                     and (c["column"] != "done" or (c["moved_at"] or 0) >= recent
                          or c["sprint_id"] in running)]
        return ([{"id": p["id"], "key": p["key"], "name": p["name"], "slug": p["slug"],
                  "summary": p["summary"], "kind": p["kind"], "sort": p["sort"],
                  "stage": p["stage"], "started_at": p["started_at"],
                  "hidden": p["hidden"], "repos": repo_names(p["repos"], under)}
                 for p in shown], cards)

    def adopt_company(self, products: list[dict], clones: dict[str, list[str]]) -> bool:
        """The company's products, as this board's read-only copies: what a
        person's daemon on a shared Mac makes of what its board socket says
        (`Server.sync_company`), so its home page lists them and its chats are
        filed under them. True when anything changed.

        Same id, slug and key as on the admin's board, so every screen and
        every chat here names the product the company board does. Their
        folders are this person's own clones of the product's repositories:
        `clones` is repository name -> paths here. A product the admin no
        longer says (archived, or for admins only now) is archived here rather
        than deleted and is nobody's folder any more: nothing lists it, files a
        chat under it (`project_repos`), or names it on a chat (`db._CHATS`);
        it comes back as it was when the admin says it again. One that would
        take the slug of a product of this daemon's own is left out, and that
        product stays as it is; one that would only take its key comes without
        a key here (the person's own product got it first, and the company
        board numbers the cards).
        """
        changed, seen = False, set()
        with self._lock:
            for p in products:
                seen.add(p["id"])
                row = self._one("SELECT * FROM projects WHERE id=?", (p["id"],))
                if row is not None and not row["company"]:
                    continue
                said = {k: p[k] for k in ("name", "slug", "key", "summary", "kind", "sort")}
                said.update(stage=p.get("stage", ""), started_at=p.get("started_at"))
                if said["key"] and self._one("SELECT 1 FROM projects WHERE key=? AND id!=?",
                                             (said["key"], p["id"])):
                    said["key"] = ""
                try:
                    if row is None:
                        now = time.time()
                        self._c.execute(
                            "INSERT INTO projects (id, name, slug, key, summary, kind, sort,"
                            " stage, started_at, archived, hidden, company, created_at, updated_at)"
                            " VALUES (:id, :name, :slug, :key, :summary, :kind, :sort,"
                            " :stage, :started_at, 0, 0, 1, :now, :now)",
                            {**said, "id": p["id"], "now": now})
                        changed = True
                    elif row["archived"] or any(row[k] != v for k, v in said.items()):
                        sets = ",".join(f"{k}=:{k}" for k in said)
                        self._c.execute(f"UPDATE projects SET {sets}, archived=0, updated_at=:now"
                                        " WHERE id=:id", {**said, "id": p["id"], "now": time.time()})
                        changed = True
                except sqlite3.IntegrityError:
                    continue
                paths = sorted({repo_path(x) for name in p["repos"] for x in clones.get(name, ())} - {""})
                have = sorted(r[0] for r in self._all(
                    "SELECT path FROM project_repos WHERE project_id=?", (p["id"],)))
                if paths != have:
                    self._c.execute("DELETE FROM project_repos WHERE project_id=?", (p["id"],))
                    self._c.executemany("INSERT OR IGNORE INTO project_repos (project_id, path)"
                                        " VALUES (?,?)", [(p["id"], x) for x in paths])
                    changed = True
            for row in self._all("SELECT id, archived FROM projects WHERE company=1"):
                if row["id"] in seen:
                    continue
                if not row["archived"]:
                    self._c.execute("UPDATE projects SET archived=1, updated_at=? WHERE id=?",
                                    (time.time(), row["id"]))
                    changed = True
                # Its clones too, or a chat opened in one would still be filed
                # under a product this person is no longer told of.
                if self._c.execute("DELETE FROM project_repos WHERE project_id=?",
                                   (row["id"],)).rowcount:
                    changed = True
            if changed:
                self._commit()
        return changed

    def _agent_view(self, card: dict, machine: str, project: str) -> dict:
        """An agent at work right now, as a line on a dashboard: who is doing
        what, on which machine.

        Only the ones actually running. A card that stopped to ask is waiting on
        a person rather than working, and it is read as a card — under "waiting
        on you", where somebody will answer it — not as an agent.

        `machine` falls back to the computer answering: a card that nobody
        assigned is being worked where it is, and a row that cannot say where
        its agent is running is no use on a screen whose whole subject is
        several machines.
        """
        return {"card_id": card["id"], "project_id": card["project_id"],
                "project": project, "branch": card["branch"], "title": card["title"],
                "executor": card["executor"], "machine": card["machine"] or machine,
                "status": card["agent_status"], "detail": card["agent_detail"],
                "since": card["agent_status_at"], "ustabasi_id": card["ustabasi_id"]}


# ── what git has to say about a product ──────────────────────────────────────
# The board says what is being worked on. It cannot say whether a product is
# alive: a project with an empty board and nine commits this week is busy, and
# one with four cards nobody has touched since August is not. That fact is in
# the repositories the product owns and nowhere else, so it is read out of them
# — by this end, because the repositories are here.
#
# Two figures and no third. What a product *earns* — the MRR, the DAU, the
# visits the frames put at the top of a project card — has no source connected
# yet, and a card with a made-up number on it is worse than a card with a gap.

#: How long a repository's history is believed for. A week's worth of commits
#: does not change between two polls a minute apart, and every miss is two
#: `git log` calls per repository on a computer that may have twenty.
_ACTIVITY_TTL = 300.0
_activity_cache: dict[str, tuple[float, dict | None]] = {}

#: Long enough that a repository on a network volume does not hold up a whole
#: snapshot, short enough that the phone's own wait (8 s for everything) is not
#: spent here.
_GIT_TIMEOUT_S = 3.0

#: What "finished in the last seven days" is counted over.
ACTIVITY_WINDOW_S = 7 * 24 * 3600


def repo_activity(path: str, now: float | None = None) -> dict | None:
    """When one repository last moved, and how much landed in it lately.

    `at` is the last commit's own time, `week` the commits of the last seven
    days and `today` those since midnight here — the two figures a project card
    carries and the one a dashboard counts "done today" out of.

    Commits, not merges and not tickets: a merge is one worker's work landing
    and so is a commit pushed straight to the branch, and this repository is run
    both ways. Nothing is guessed — `None` comes back for a path that is not a
    git repository, that is not there any more, or that git would not answer
    about, and a figure nobody could measure is then absent rather than zero.
    """
    now = now or time.time()
    hit = _activity_cache.get(path)
    if hit and now - hit[0] < _ACTIVITY_TTL:
        return hit[1]

    def run(*args: str) -> str | None:
        try:
            r = subprocess.run(("git", "-C", path, *args), capture_output=True,
                               text=True, timeout=_GIT_TIMEOUT_S)
        except Exception:
            return None
        return r.stdout if r.returncode == 0 else None

    out = run("log", "-1", "--format=%ct")
    if out is None:
        # Not a repository, gone, or a repository with no commit in it yet.
        # All three are "nothing to say", which is what the phone draws.
        info = None
    else:
        head = out.strip().splitlines()
        at = _float(head[0]) if head else None
        # One pass over the window, counted twice: the day is inside the week.
        midnight = datetime.fromtimestamp(now).replace(
            hour=0, minute=0, second=0, microsecond=0).timestamp()
        stamps = [t for t in (_float(x) for x in
                              (run("log", f"--since={int(now - ACTIVITY_WINDOW_S)}",
                                   "--format=%ct") or "").split())
                  if t is not None]
        info = {"at": at, "week": len(stamps),
                "today": sum(1 for t in stamps if t >= midnight)}
    _activity_cache[path] = (now, info)
    return info


#: How long the whole set of repositories may take on one snapshot. The phone
#: gives a machine eight seconds for *everything* and a computer here has twenty
#: products on it; twenty cold `git log` pairs on a spinning network volume is
#: how this request would come to be the one that times out. So it is a budget:
#: whatever is already known travels for free, new readings stop when the time is
#: up, and the rest arrive on the next poll — a card without a figure for a
#: minute, rather than a dashboard with nothing on it at all.
_BUDGET_S = 2.5


def activity_of(paths: list[str], now: float | None = None,
                budget_s: float = _BUDGET_S) -> dict[str, dict]:
    """The same, for every repository a machine's products own, keyed by path.

    Keyed by path rather than by project because the phone merges several
    machines: isghocam's site may be checked out on the studio and its API on
    the mini, and one product's figure is the union of its repositories. Two
    machines that hold the *same* checkout would otherwise have their commits
    counted twice, and a path is the only thing the two answers agree on.
    """
    now = now or time.time()
    out: dict[str, dict] = {}
    deadline = time.monotonic() + budget_s
    for path in dict.fromkeys(paths):
        hit = _activity_cache.get(path)
        cold = hit is None or now - hit[0] >= _ACTIVITY_TTL
        if cold and time.monotonic() >= deadline:
            # Out of time for a new reading. A reading from six minutes ago is
            # still worth sending — a week's commit count does not move in
            # minutes — and a path never read is absent until the next poll.
            info = hit[1] if hit else None
        else:
            info = repo_activity(path, now)
        if info is not None:
            out[path] = info
    return out


def _float(text: str | None) -> float | None:
    try:
        return float((text or "").strip())
    except (TypeError, ValueError):
        return None


# ── what the code host says about a repository ───────────────────────────────
# The board and the git history above are both *here*: this computer's database
# and this computer's checkouts. A pull request is neither. It lives on the code
# host, and the only thing on this machine that can ask about one is the `gh`
# already signed in for whoever runs this daemon — so this is the one reading on
# the snapshot that leaves the machine, and it is fenced accordingly.
#
#   * **Only a repository whose `origin` is on GitHub**, read out of the local
#     git config and nowhere else. No remote, no reading, no request.
#   * **Only where `gh` is installed and answers.** Where it is not, the map has
#     no entry for that path and the phone says the source is not connected —
#     which is a different sentence from "nothing is open", and the branch page
#     draws the two differently. An empty list is an answer; a missing entry is
#     the absence of one.
#   * **A refusal is remembered as long as an answer is.** A laptop with no
#     network must not spend part of every poll finding that out again, so
#     `None` is cached exactly like a reading.
#   * **And the whole set runs against a budget**, as the git readings do: the
#     phone allows a machine eight seconds for everything.
#
# Nothing here is written down. The cards, the board and the marks on them are
# the daemon's; what the code host says is read on the way past and cached in
# memory, because it is true for ten minutes and false the moment somebody
# merges something.

#: Long enough that a poll is not a request: pull requests do not change minute
#: to minute, and every miss is a call over the network per repository.
_PULLS_TTL = 600.0
_pulls_cache: dict[str, tuple[float, dict | None]] = {}

#: Shorter than git's, because this one can hang on DNS rather than on disk — and
#: because the git readings above have already had their share of the eight
#: seconds the phone allows a machine for the whole answer. One `gh` that is
#: slower than this is a slow network, and its answer arrives on the next poll.
_GH_TIMEOUT_S = 2.0

#: …and a smaller budget than the git readings have, for the same reason. It is
#: spent on new readings only; everything already known travels for free.
_PULLS_BUDGET_S = 1.5

#: How many of a repository's open pull requests travel. A phone draws the first
#: few on a branch page; a repository with forty open is a repository whose
#: fortieth is not news.
_PULLS_LIMIT = 10

#: A check run or a commit status that has finished badly. `gh` reports the two
#: in one list and they do not use the same word for it.
_FAILING = {"FAILURE", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE",
            "STALE", "ERROR"}

#: …and one that has not finished at all.
_PENDING = {"PENDING", "EXPECTED", "QUEUED", "IN_PROGRESS", "WAITING", "REQUESTED"}

_GH_REMOTE = re.compile(
    r"^(?:https://|git@|ssh://git@)github\.com[:/]+([^/]+)/(.+?)(?:\.git)?/?$")


def github_remote(path: str) -> str | None:
    """`owner/name` where this checkout's `origin` is on GitHub, else `None`.

    Read off the local git config, which is the whole point: a folder that is
    not a GitHub checkout is never the subject of a request, and working that
    out costs one `git` call rather than one round trip.
    """
    try:
        r = subprocess.run(("git", "-C", path, "remote", "get-url", "origin"),
                           capture_output=True, text=True, timeout=_GIT_TIMEOUT_S)
    except Exception:
        return None
    if r.returncode:
        return None
    m = _GH_REMOTE.match((r.stdout or "").strip())
    return f"{m.group(1)}/{m.group(2)}" if m else None


def _gh(path: str, *args: str) -> str | None:
    """`gh` in that checkout, or `None` where it is absent, slow or said no.

    The one seam in this file a test replaces: everything above it is local and
    can be stood up in a temporary folder, and this cannot.
    """
    if not shutil.which("gh"):
        return None
    env = {**os.environ, "GH_NO_UPDATE_NOTIFIER": "1", "GH_PROMPT_DISABLED": "1",
           "NO_COLOR": "1", "CLICOLOR": "0"}
    try:
        r = subprocess.run(("gh", *args), cwd=path, capture_output=True, text=True,
                           timeout=_GH_TIMEOUT_S, env=env)
    except Exception:
        return None
    return r.stdout if r.returncode == 0 else None


def _checks(rollup: Any) -> tuple[str | None, int]:
    """One pull request's checks, as a word and a count of what is failing.

    A word rather than the runs themselves: a phone draws `× 2 checks` and has
    no use for forty check names, and the ones that matter are the failing ones.
    `None` where the pull request has no checks at all, which is not the same as
    passing — a repository with no CI must not be drawn with a green tick.
    """
    if not isinstance(rollup, list) or not rollup:
        return (None, 0)
    failing = pending = 0
    for c in rollup:
        if not isinstance(c, dict):
            continue
        state = str(c.get("conclusion") or c.get("state") or "").upper()
        status = str(c.get("status") or "").upper()
        if state in _FAILING:
            failing += 1
        elif not state or state in _PENDING or (status and status != "COMPLETED"):
            pending += 1
    if failing:
        return ("failing", failing)
    if pending:
        return ("pending", 0)
    return ("passing", 0)


def _at(text: Any) -> float | None:
    """A code host's timestamp as seconds, or `None`."""
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def read_pulls(path: str, now: float | None = None) -> dict | None:
    """What is open on one repository, and how the checks on it stand.

    `{"at": when this was read, "open": [...]}`, newest first. `None` where
    nobody could be asked — not a GitHub checkout, no `gh`, not signed in, no
    network — and a repository with nothing open is the same answer with an
    empty list in it. The phone needs both: "nothing to review" and "nobody
    asked" are different things to see on a branch page.
    """
    now = now or time.time()
    if github_remote(path) is None:
        return None
    out = _gh(path, "pr", "list", "--state", "open", "--limit", str(_PULLS_LIMIT),
              "--json", "number,title,headRefName,isDraft,updatedAt,statusCheckRollup")
    if out is None:
        return None
    try:
        rows = json.loads(out or "[]")
    except Exception:
        return None
    if not isinstance(rows, list):
        return None
    open_: list[dict] = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        word, failing = _checks(r.get("statusCheckRollup"))
        open_.append({"number": int(r.get("number") or 0),
                      "title": str(r.get("title") or ""),
                      "branch": str(r.get("headRefName") or ""),
                      "draft": bool(r.get("isDraft")),
                      "checks": word, "failing": failing,
                      "at": _at(r.get("updatedAt"))})
    open_.sort(key=lambda p: -(p["at"] or 0))
    return {"at": now, "open": open_}


def pulls_of(paths: list[str], now: float | None = None,
             budget_s: float = _PULLS_BUDGET_S) -> dict[str, dict]:
    """The same for every repository a machine's products own, keyed by path.

    Keyed by path for the reason the git readings are: one product's answer is
    the union of its repositories, and the same checkout on two machines must
    not be read as two. Out of time is the same as not read yet — absent, and on
    the next poll.
    """
    now = now or time.time()
    out: dict[str, dict] = {}
    deadline = time.monotonic() + budget_s
    for path in dict.fromkeys(paths):
        hit = _pulls_cache.get(path)
        cold = hit is None or now - hit[0] >= _PULLS_TTL
        if cold and time.monotonic() >= deadline:
            info = hit[1] if hit else None
        else:
            info = read_pulls(path, now) if cold else hit[1]
            _pulls_cache[path] = (now, info)
        if info is not None:
            out[path] = info
    return out


def _waiting(card: dict) -> bool:
    """A card that needs a person before anything else happens to it."""
    if card["column"] == "done":
        return False
    if card["agent_status"] in (ASKING, BLOCKED, "failed"):
        return True
    return card["executor"] == "human" and card["column"] == "in_progress"


def _summary_line(running: int, waiting: int, queued: int) -> str:
    """One line, in whole words, with nothing in it that is zero."""
    parts = []
    if running:
        parts.append(f"{running} running")
    if waiting:
        parts.append(f"{waiting} waiting on you")
    if queued:
        parts.append(f"{queued} queued")
    return " · ".join(parts) or "nothing running"


# ── handing a card to the coding executor ────────────────────────────────────


def wants_ustabasi(card: dict) -> bool:
    """Is this the drag that starts a coding job?

    In progress, on the coding executor, and not already filed. Everything else
    — a card the branch agent has, a card that is yours, a card that was filed
    on an earlier drag and dragged back — is a move and nothing more.

    Necessary and not enough: the card has to have been moved there
    (`Board.start_owed`), or putting In Progress in order would start it.
    """
    return (card["column"] == "in_progress"
            and card["executor"] == "coding_agent"
            and not card["ustabasi_id"])


def wants_bumping(card: dict) -> bool:
    """…and is this the drag that asks for one the queue already has?

    In Progress, on the coding executor, already filed, and not yet started by
    the queue. That last part is what tells it apart from dragging a running
    card around, which is a move and nothing more.
    """
    return (card["column"] == "in_progress"
            and card["executor"] == "coding_agent"
            and bool(card["ustabasi_id"])
            and (card["agent_status"] or "queued") in ("queued", "blocked", "failed"))


#: What every ticket carries whether or not anybody wrote it on the card.
#:
#: A worker on this queue runs with nobody watching it, which makes one failure
#: mode worse here than anywhere else: a fix aimed at the symptom, reported as
#: done. Nobody re-reads a ticket that claimed success, so the claim has to be
#: earned at the time. These four are the part of `method/debugging.md` that has
#: to reach the worker rather than wait for it to go and read something — the
#: queue's prompt belongs to the other program, and the spec is the one thing
#: this side of the CLI writes. They go last, after the card's own, because a
#: constraint somebody typed for this ticket is the more specific instruction.
METHOD_CONSTRAINTS = (
    "Find the root cause before writing the fix; a change aimed at the symptom"
    " is not a fix.",
    "A fix you could not verify is not done. Reproduce the fault against the"
    " fixed code and say so, with the output.",
    "If three hypotheses have failed, stop and escalate instead of trying a"
    " fourth. Three failures mean the problem is not where it looks.",
    "If the change would touch more than five files, escalate before making it"
    " — that is a plan, not a bug fix.",
)


def _constraints(written) -> list[str]:
    """The card's own constraints, then the ones every ticket gets.

    A card that already says one of them verbatim — a re-filed ticket, a card
    copied from another — says it once.
    """
    out = [c for c in (written or [])]
    return out + [c for c in METHOD_CONSTRAINTS if c not in out]


def ticket_spec(card: dict, project: dict) -> dict:
    """The card, in the shape the queue's `add` takes.

    The agent face is what is sent, and the human face stands in for whatever
    it is missing: a card dragged straight out of the Ice Box has a title and
    two sentences and nothing else, and refusing to start it because nobody
    wrote a "goal" would make the drag a form. So the goal falls back to the
    summary and then to the title, and the one done criterion the queue insists
    on falls back to the title — which is, after all, what done means on a card
    somebody wrote in a sentence.

    The title is the card's own, in the owner's language like the rest of the
    board: the queue keeps it out of git (its branch slug is folded to ASCII
    and its merge commit names the worker's commit instead).

    The constraints are the card's own plus `METHOD_CONSTRAINTS`, which is the
    only place this daemon gets to say anything to the worker itself.
    """
    face = card.get("agent") or {}
    title = card["title"]
    summary = (card["summary"] or "").strip()
    goal = (face.get("goal") or "").strip() or summary or title
    done = list(face.get("done_criteria") or []) or [title]
    repo = card.get("repo") or (project.get("repos") or [None])[0]
    if not repo:
        raise ValueError("this project has no repository to work in")
    card_spec = {"goal": goal, "done_criteria": done,
                 "verify_cmd": (face.get("verify_cmd") or "").strip() or None,
                 "constraints": _constraints(face.get("constraints")),
                 "allowed": list(face.get("paths") or [])}
    notes = (face.get("notes") or "").strip()
    if notes:
        card_spec["notes"] = notes
    # No base: the queue's own default is the branch the checkout's main
    # follows (origin/main), else main, and a ticket landed there is pushed.
    return {"title": title, "repo": repo, "card": card_spec}


#: Filing is: read the card, decide, run a subprocess, write the number back —
#: and the decision is a long way from the write. Two devices dragging one card
#: into In Progress at the same moment would otherwise start two workers on it,
#: and two worktrees on one card is worse than any duplicate row. One lock for
#: the whole daemon: a filing is a human drag and a tenth of a second of
#: subprocess, so there is nothing here worth making finer.
_filing = asyncio.Lock()


async def file_with_ustabasi(board: Board, card_id: str,
                             is_allowed: Callable[[str], bool] | None = None,
                             *, demo: bool = False) -> dict:
    """Queue a card as a ticket and write the number it came back with.

    The write goes through that program's CLI rather than its database, for the
    same reason a note does: what "queue this" means — the row, the branch name,
    the lane, the priority — is its own sequence and copying it here would mean
    keeping two copies of it correct.

    `is_allowed` is the path fence, asked about the repository this is actually
    going to be run in — the card's, or the product's first. The handlers check
    a repository on the way in, and this checks it again on the way out: what
    goes through here starts an autonomous agent with a shell in that directory,
    and a path that reached the database by some route nobody has thought of yet
    must still not become a worktree.
    """
    if demo:
        raise Err("forbidden", "the ticket queue is not available in demo mode")
    async with _filing:
        card = board.get_card(card_id)
        if card is None:
            raise ValueError("no such card")
        # Re-read under the lock, not before it: the card may have been filed
        # by the drag this one was waiting behind.
        if card["ustabasi_id"]:
            return card
        project = board.get_project(card["project_id"])
        spec = ticket_spec(card, project or {})
        if is_allowed is not None and not is_allowed(spec["repo"]):
            raise ValueError("that folder is outside the allowed roots")
        ticket_id = await ustabasimod.add(spec)
        return board.attach_ustabasi(card_id, ticket_id)


#: One hold or release at a time, so the last drag of a card wins; and the ones still waiting
#: for the queue after their move was answered, which nothing else keeps alive.
_holding = asyncio.Lock()
_following: set[asyncio.Task] = set()
ANSWER_S = 5


async def _follow_backlog(board: Board, card: dict,
                          warn: Callable[..., None] | None) -> tuple[dict, str | None]:
    """Hold the ticket of a card that is now in the backlog, release that of one that left."""
    async with _holding:
        # Read under the lock: a hold waits for the queue's tick, and the card may have been
        # dragged on by then.
        card = board.get_card(card["id"]) or card
        column, placed = card["column"], card["agent_column"]
        held = placed == "ice_box"
        if (card["executor"] != "coding_agent" or card["agent_status"] in ("verified", "cancelled")
                or not (column == "ice_box" and not held
                        or column in ("queued", "in_progress") and held)):
            return card, None
        try:
            await (ustabasimod.release if held else ustabasimod.hold)(int(card["ustabasi_id"]))
            card = board.get_card(card["id"]) or card
            if card["agent_column"] == placed:      # else the mirror moved it, and will again
                # A held ticket's column is the backlog; one let go goes on in
                # the status it was held in, which the card still carries.
                now = status_column(card["agent_status"]) if held else "ice_box"
                card = board.placed_by_hand(card["id"], now) or card
            return card, None
        except (ValueError, OSError, sqlite3.Error) as exc:
            if warn:
                warn("divan: %s %s: %s", "releasing" if held else "holding", card["id"], exc)
            return board.get_card(card["id"]) or card, str(exc)


async def after_move(board: Board, card: dict,
                     is_allowed: Callable[[str], bool] | None = None,
                     warn: Callable[..., None] | None = None,
                     *, demo: bool = False,
                     ) -> tuple[dict, str | None, str | None]:
    """What a move starts, once the card is where the finger put it: the one
    filing rule, shared by `divan.card.move` and `board.item.move`.

    Into the backlog, a card with an unfinished ticket holds that ticket, however
    long it stays there (a running one is stopped); out of it to Queued or In
    Progress, the ticket goes on where it was. `agent_column` says it is held.

    Into In Progress on the coding executor, a card the queue already holds asks
    for it next (`wants_bumping`), and one it does not hold is filed
    (`wants_ustabasi`) — when a change of column is what put it there
    (`Board.start_owed`), not when it was only moved up or down in In Progress.
    Either can fail on its own — no queue here, the CLI saying no — and then the
    move stands and the second value says why: a card that springs back under a
    thumb is worse than one carrying a line saying why nothing started. The
    third value is the refusal's code where it has one.
    """
    error = code = None
    if demo:
        if wants_bumping(card) or (wants_ustabasi(card) and board.start_owed(card["id"])):
            return card, "the ticket queue is not available in demo mode", "forbidden"
        return card, None, None
    if card["ustabasi_id"]:
        task = asyncio.create_task(_follow_backlog(board, card, warn))
        _following.add(task)
        task.add_done_callback(_following.discard)
        done, _ = await asyncio.wait({task}, timeout=ANSWER_S)
        if not done:
            return card, None, None             # it goes on; the phone stops listening at 8 s
        card, error = task.result()
        if error or card["agent_column"] == "ice_box":
            return card, error, None
    if wants_bumping(card):
        # The queue already holds this one, so the drag cannot start it —
        # there are only so many slots, and what runs is the queue's decision.
        # What it can say is *which one is next*. The card stays where the
        # thumb put it (`agent_column`) until the ticket really moves.
        try:
            await ustabasimod.prioritise(int(card["ustabasi_id"]))
            board.placed_by_hand(card["id"], status_column(card["agent_status"]))
            card = board.get_card(card["id"]) or card
        except (ValueError, OSError, sqlite3.Error) as exc:
            if warn:
                warn("divan: prioritising %s: %s", card["id"], exc)
            error = str(exc)
    elif wants_ustabasi(card) and board.start_owed(card["id"]):
        try:
            card = await file_with_ustabasi(board, card["id"], is_allowed=is_allowed)
        except (ValueError, OSError, sqlite3.Error) as exc:
            # Every way the other program can decline, including not being
            # runnable at all, and every way the board can refuse to record
            # what it said.
            if warn:
                warn("divan: filing %s with ustabasi: %s", card["id"], exc)
            error = str(exc)
            code = exc.code if isinstance(exc, Err) else None
            card = board.get_card(card["id"]) or card
    return card, error, code
