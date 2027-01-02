"""A computer with a company board on it, for the `board.*` tests.

Not a test module: `test_board.py` and `test_board_requests.py` import it. It is
the same world `scripts/test_divan.py` builds — the queue as a SQLite file and a
stub CLI, because that database belongs to another program — with a real
`Server` on a database of its own, so every test starts from an empty board.

The stub CLI takes the things the daemon and `divan-people requests` ask
of the real one: `add --json -` (filing a card), `add --repo ... --base ...`
(filing an approved request), `note ID TEXT` (answering a ticket), and `hold`,
`release` and `priority` (a filed card into the backlog and out of it).
"""
from __future__ import annotations

import asyncio
import json
import sqlite3
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from divan import golive  # noqa: E402
from divan import server as servermod  # noqa: E402
from divan import ustabasi as u  # noqa: E402
from divan.config import Config  # noqa: E402
from divan.errors import Err  # noqa: E402
from divan.server import Server  # noqa: E402

#: The queue's tables, as `scripts/test_divan.py` writes them out.
QUEUE_SCHEMA = """
CREATE TABLE tickets (id INTEGER PRIMARY KEY, title TEXT, status TEXT, stage TEXT,
  round INTEGER, repo TEXT, branch TEXT, base_branch TEXT, worktree TEXT, run_dir TEXT,
  created_at REAL, updated_at REAL, started_at REAL, finished_at REAL,
  card TEXT, escalation TEXT, verdict TEXT, notes TEXT);
CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id INTEGER, ts REAL,
  kind TEXT, msg TEXT);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
"""

QUEUE_CLI = """#!{python}
import json, sqlite3, sys, time
conn = sqlite3.connect({db!r})
args, now = sys.argv[1:], time.time()
if args[:2] == ["add", "--json"]:
    spec = json.loads(sys.stdin.read())
    title, repo, base, card = spec["title"], spec["repo"], spec.get("base_branch") or "main", dict(spec["card"])
    if spec.get("from_branch"):
        card["from_branch"] = spec["from_branch"]
    if spec.get("from_commit"):
        card["from_commit"] = spec["from_commit"]
elif args[:1] == ["add"]:
    flags, done, i = {{}}, [], 1
    while i < len(args):
        if args[i] == "--done":
            done.append(args[i + 1])
        else:
            flags[args[i]] = args[i + 1]
        i += 2
    title, repo, base = flags["--title"], flags["--repo"], flags.get("--base") or "main"
    card = {{"goal": flags.get("--goal", ""), "summary": flags.get("--summary", ""),
             "done_criteria": done}}
    if flags.get("--from"):
        card["from_branch"] = flags["--from"]
    if flags.get("--from-commit"):
        card["from_commit"] = flags["--from-commit"]
elif args[:1] == ["cancel"]:
    tid = int(args[1])
    row = conn.execute("SELECT status FROM tickets WHERE id=?", (tid,)).fetchone()
    if row is None:
        sys.exit("no such ticket")
    if row[0] == "done":
        sys.exit("#%d is already done" % tid)
    conn.execute("UPDATE tickets SET status='cancelled', finished_at=?, updated_at=? WHERE id=?", (now, now, tid))
    conn.commit()
    print("#%d cancelled" % tid)
    sys.exit(0)
elif args[:1] == ["note"]:
    tid = int(args[1])
    row = conn.execute("SELECT notes FROM tickets WHERE id=?", (tid,)).fetchone()
    if row is None:
        sys.exit("no such ticket")
    notes = json.loads(row[0] or "[]") + [args[2]]
    conn.execute("UPDATE tickets SET notes=?, escalation='', status='queued', updated_at=?"
                 " WHERE id=?", (json.dumps(notes), now, tid))
    conn.commit()
    print("#%d noted" % tid)
    sys.exit(0)
elif args[:1] in (["hold"], ["release"], ["priority"]):
    status = {{"hold": "held", "release": "queued"}}.get(args[0])
    if status:
        conn.execute("UPDATE tickets SET status=? WHERE id=?", (status, int(args[1])))
        conn.commit()
    sys.exit(0)
else:
    sys.exit("usage: add | note | hold | release | priority")
tid = conn.execute("SELECT COALESCE(MAX(id), 0) FROM tickets").fetchone()[0] + 1
conn.execute("INSERT INTO tickets (id,title,status,stage,round,repo,branch,base_branch,worktree,"
             "run_dir,created_at,updated_at,started_at,finished_at,card,escalation,verdict,notes)"
             " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
             (tid, title, "queued", "worker", 1, repo, None, base, None, None, now, now,
              None, None, json.dumps(card), "", None, "[]"))
conn.commit()
print("#%d queued: %s  (worker opus, verifier opus)" % (tid, title))
"""

#: The board's two tables as they were before the company board: what a
#: database written by the previous daemon holds. The other tables did not
#: change and come from the current schema.
OLD_TABLES = """
CREATE TABLE projects (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, slug TEXT NOT NULL UNIQUE,
  summary TEXT DEFAULT '', kind TEXT DEFAULT '', started_at REAL, stage TEXT DEFAULT '',
  sort INTEGER DEFAULT 0, archived INTEGER DEFAULT 0, hidden INTEGER DEFAULT 0,
  created_at REAL, updated_at REAL);
CREATE TABLE cards (
  id TEXT PRIMARY KEY, project_id TEXT NOT NULL, branch_id TEXT NOT NULL,
  column TEXT NOT NULL, position INTEGER NOT NULL, title TEXT NOT NULL,
  summary TEXT DEFAULT '', goal TEXT DEFAULT '', done_criteria TEXT DEFAULT '[]',
  verify_cmd TEXT DEFAULT '', constraints TEXT DEFAULT '[]', paths TEXT DEFAULT '[]',
  notes TEXT DEFAULT '', executor TEXT, machine TEXT, repo TEXT, ustabasi_id INTEGER,
  agent_status TEXT, agent_status_at REAL, agent_detail TEXT DEFAULT '',
  agent_column TEXT, created_at REAL, updated_at REAL, moved_at REAL);
CREATE UNIQUE INDEX idx_cards_ustabasi ON cards(ustabasi_id) WHERE ustabasi_id IS NOT NULL;
"""

ADMIN = {"key": "yakup", "name": "Yakup", "admin": True}


def person(key: str) -> dict:
    return {"key": key, "name": key, "admin": False}


@dataclass
class World:
    srv: Server
    root: Path
    queue_db: Path
    tmp: Path

    @property
    def board(self):
        return self.srv.db.divan

    def ticket(self, tid: int, title: str, repo: str, status: str, *,
               escalation: str = "", base: str = "main", goal: str = "g") -> None:
        conn = sqlite3.connect(self.queue_db)
        now = time.time()
        conn.execute(
            "INSERT INTO tickets (id,title,status,stage,round,repo,branch,base_branch,worktree,"
            "run_dir,created_at,updated_at,started_at,finished_at,card,escalation,verdict,notes)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (tid, title, status, "worker", 1, repo, None, base, None, None, now - 100, now,
             now - 90, None, json.dumps({"goal": goal, "done_criteria": ["it works"]}),
             escalation, None, "[]"))
        conn.commit()
        conn.close()

    def status(self, tid: int, status: str, escalation: str = "") -> None:
        conn = sqlite3.connect(self.queue_db)
        conn.execute("UPDATE tickets SET status=?, escalation=?, updated_at=? WHERE id=?",
                     (status, escalation, time.time(), tid))
        conn.commit()
        conn.close()

    def event(self, tid: int, ts: float, kind: str, msg: str) -> None:
        conn = sqlite3.connect(self.queue_db)
        conn.execute("INSERT INTO events (ticket_id, ts, kind, msg) VALUES (?,?,?,?)",
                     (tid, ts, kind, msg))
        conn.commit()
        conn.close()

    def filed(self, tid: int) -> tuple[str, str]:
        """What the queue was handed: a ticket's title and the branch it starts from."""
        conn = sqlite3.connect(self.queue_db)
        row = conn.execute("SELECT title, base_branch, card FROM tickets WHERE id=?", (tid,)).fetchone()
        conn.close()
        start = (json.loads(row[2] or "{}").get("from_branch") or row[1]) if row else ""
        return (row[0], start) if row else ("", "")

    def notes(self, tid: int) -> list[str]:
        conn = sqlite3.connect(self.queue_db)
        row = conn.execute("SELECT notes FROM tickets WHERE id=?", (tid,)).fetchone()
        conn.close()
        return json.loads(row[0] or "[]")

    def request(self, person: str, rid: str, repo: str, state: str = "new", *,
                title: str = "A request", why: str = "Because.", note: str = "",
                ticket: int | None = None) -> dict:
        """One request as `divan-people requests list --json` prints it, put
        on the board the way a board read puts it there."""
        listing = golive.parse(json.dumps({"projects": str(self.root), "requests": [{
            "person": person, "id": rid, "repo": repo, "branch": "dark", "title": title,
            "what_and_why": why, "preview_note": "the panel in dark colours",
            "state": state, "note": note, "ticket": ticket}]}))
        self.srv.golive.requests.update({r["ref"]: r for r in listing["requests"]})
        golive.sync(self.board, listing)
        return self.board.card_by_request(f"{person}/{rid}")

    async def call(self, typ: str, data: dict | None = None, actor: dict | None = None):
        """A request as the device of `actor` sends it: the handler's answer,
        or `{"error": code}` for a refusal. The actor is the one argument a
        later ticket's per-person socket passes differently; with none, the
        daemon's own answer to "who is asking" is used."""
        self.srv.__dict__.pop("_board_actor", None)
        if actor is not None:
            self.srv._board_actor = lambda dev: dict(actor)
        handler = getattr(self.srv, "h_" + typ.replace(".", "_"))
        try:
            return await handler(None, dict(data or {}))
        except Err as exc:
            return {"error": exc.code, "message": str(exc)}


@pytest.fixture()
def world(monkeypatch, tmp_path):
    tmp = tmp_path.resolve()
    root = tmp / "projects"
    for name in ("divan", "grikoc"):
        (root / name).mkdir(parents=True)
    queue = tmp / "queue"
    queue.mkdir()
    queue_db = queue / "ustabasi.db"
    conn = sqlite3.connect(queue_db)
    conn.executescript(QUEUE_SCHEMA)
    conn.commit()
    conn.close()
    cli = queue / "ustabasi"
    cli.write_text(QUEUE_CLI.format(python=sys.executable, db=str(queue_db)))
    cli.chmod(0o755)
    (queue / "supervisor.heartbeat").write_text("")
    monkeypatch.setattr(u, "STATE_DIR", queue)
    monkeypatch.setattr(u, "DB_PATH", queue_db)
    monkeypatch.setattr(u, "HEARTBEAT", queue / "supervisor.heartbeat")
    monkeypatch.setattr(u, "CLI", cli)
    # …and its config, whatever this shell names: none.
    monkeypatch.setenv("USTABASI_CONFIG", str(tmp / "ustabasi.json"))
    # A database of this test's own: every test starts from an empty board.
    monkeypatch.setattr(servermod, "DB_PATH", tmp / "divan.sqlite")
    cfg = Config.load()
    cfg.demo = False
    cfg.allowed_roots = [str(root)]
    cfg.people = {"yakup": [], "bedirhan": [], "mira": [], "deniz": []}
    cfg.owner_name = "Yakup"
    srv = Server(cfg)
    # No `divan-people` here unless a test points at one, and the products'
    # repositories are checked out in `root`, as that tool would say.
    srv.golive.cli = tmp / "no-divan-people"
    srv.golive.projects = str(root)
    yield World(srv=srv, root=root, queue_db=queue_db, tmp=tmp)
    # An open database is three file descriptors until pytest ends, and launchd
    # gives a process 256 of them for the whole suite.
    srv.db._c.close()


def run(coro):
    return asyncio.run(coro)
