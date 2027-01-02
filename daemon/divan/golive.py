"""Production requests, as cards on the company board.

A person who wants their prototype live sends a request (`divan-request send`,
docs/MULTIUSER.md) and the admin answers it with `divan-people requests`. This
keeps exactly one card per request on the board and moves it as the request
moves: waiting for approval in the Backlog, a rejection in Done, an approval's
ticket on the very same card — so the queue's mirror follows that card from
then on instead of making a second one.

Everything a request says was written by another user's agent, so it is data
from outside and is handled as such:

  * it is read only through that tool's own `requests list --json`, run from
    this daemon's checkout, never by opening the spool, and no module of
    ops/people is imported here;
  * every field is checked against the same patterns the tool uses and kept
    as plain text; nothing in it is followed, opened or run;
  * the ticket on its card is one that starts from exactly the request's own
    branch, `<prefix><person>-<id>`, which only the admin's tool makes: a
    person can write their own status.json, and must not be able to claim
    somebody else's ticket. So the queue says which ticket is a request's, and
    the number in status.json only chooses where there are several.

Until a ticket is on its request's card it is on one the queue mirror made,
which only the admin and the sender read (`divan.request_of_base`). Every read
tries again, so a queue that could not be read once, or an approval that was
cut off after it filed the ticket, costs a wait and nothing else.

No site pack, no spool, no checkout of ops/people or a tool that fails: no
request cards, one log line, and the board read that asked goes on as if
nothing had been asked.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sqlite3
import sys
import time
from pathlib import Path

from . import divan as divanmod
from . import ustabasi as ustabasimod
from .processes import owned

log = logging.getLogger("rac.golive")

#: The admin's tool, in the checkout this daemon runs from. Absent from an
#: installed wheel, which is then simply a computer with no requests.
CLI = Path(__file__).resolve().parents[2] / "ops" / "people" / "divan-people"

#: How often a board read may ask for the list. A request is a person waiting
#: on an answer for hours, not seconds; the board is polled every few seconds.
READ_EVERY_S = 15.0
LIST_TIMEOUT_S = 15.0
#: An approval imports a git bundle and files a ticket.
DECIDE_TIMEOUT_S = 120.0
#: How much of the tool's own words a refusal carries.
MAX_WORDS = 2000
#: How much of a request's note the board takes and keeps: a comment's worth.
#: The sender can write the file it is read from.
MAX_NOTE = divanmod.MAX_COMMENT
#: What a request's branch begins with where the tool does not say
#: (`requests.branch_prefix` of the site pack, whose default this is).
BRANCH_PREFIX = "request/"

# The tool's own patterns (ops/people/requests_admin.py), said again here
# because that module is not imported into the daemon.
PERSON_RE = re.compile(r"^[a-z][a-z0-9]{1,14}$")
ID_RE = re.compile(r"^[0-9]{8}-[0-9]{6}-[0-9a-f]{6}$")
REPO_RE = divanmod.REPO_NAME

DECISIONS = ("approve", "reject")
#: What names a request as it was read (`requests list --json`): an approval
#: that carries it is refused by the tool if the request has changed since.
DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")

#: Where a request's card goes when its state changes. `queued` is the column
#: its ticket's status puts it in, once the ticket is on the card.
COLUMN_OF = {"new": "ice_box", "approved": "ice_box", "rejected": "done",
             "queued": "queued", "done": "done"}


class Refused(Exception):
    """The tool said no, or could not be asked. The message is its own words."""


def _text(value, limit: int) -> str:
    return value[:limit] if isinstance(value, str) else ""


def parse(out: str) -> dict:
    """`requests list --json`'s answer, every field checked: `{projects,
    branch_prefix, requests}`. A request that does not hold up is left out, as
    the tool itself leaves out one it cannot read."""
    try:
        raw = json.loads(out)
    except ValueError:
        raise Refused("requests list --json did not answer JSON") from None
    if not isinstance(raw, dict) or not isinstance(raw.get("requests"), list):
        raise Refused("requests list --json answered something else")
    projects = raw.get("projects")
    if not (isinstance(projects, str) and os.path.isabs(projects)):
        projects = str(Path.home() / "projects")
    requests: list[dict] = []
    for r in raw["requests"]:
        if not isinstance(r, dict):
            continue
        person, rid, repo, state = r.get("person"), r.get("id"), r.get("repo"), r.get("state")
        if not (isinstance(person, str) and PERSON_RE.match(person)
                and isinstance(rid, str) and ID_RE.match(rid)
                and isinstance(repo, str) and REPO_RE.match(repo)
                and state in divanmod.REQUEST_STATES):
            continue
        ticket = r.get("ticket")
        if not (isinstance(ticket, int) and not isinstance(ticket, bool) and ticket > 0):
            ticket = None
        requests.append({
            "ref": f"{person}/{rid}", "person": person, "id": rid, "repo": repo,
            "branch": _text(r.get("branch"), 100),
            "title": " ".join(_text(r.get("title"), 200).split()) or rid,
            "what_and_why": _text(r.get("what_and_why"), 20000),
            "preview_note": _text(r.get("preview_note"), 2000),
            "state": state, "note": _text(r.get("note"), MAX_NOTE), "ticket": ticket,
            "commit": r["commit"] if isinstance(r.get("commit"), str) and re.match(r"^[0-9a-f]{40,64}$", r["commit"]) else "",
            "digest": r["digest"] if isinstance(r.get("digest"), str) and DIGEST_RE.match(r["digest"]) else "",
        })
    return {"projects": projects, "requests": requests,
            "branch_prefix": _text(raw.get("branch_prefix"), 100) or BRANCH_PREFIX}


def _file(board: divanmod.Board, r: dict, project: dict, clone: str) -> dict | None:
    """The card a request has not got yet. None where another pass made it."""
    branch = (board.branch(project["id"], "engineering")
              or (board.branches(project["id"]) or [None])[0])
    if branch is None:
        project = board.unfiled_project()
        branch = board.branch(project["id"], "engineering")
    try:
        return board.create_card(
            project["id"], title=r["title"],
            summary=divanmod.opening(r["what_and_why"]),
            branch=branch["kind"], column=COLUMN_OF[r["state"]],
            executor=None, repo=clone, created_by=r["person"], request_ref=r["ref"])
    except sqlite3.IntegrityError:
        return None


def _attach(board: divanmod.Board, card: dict, r: dict, mine: list[int],
            queue: set[int]) -> dict:
    """The request's ticket onto its card, where it is not there yet.

    `mine` is the tickets that start from the request's own branch, oldest
    first. The one the request names is its ticket; a card with none takes the
    newest, because an approval cut off after filing named nothing. Where the
    mirror saw the ticket first and made a card of its own, `attach_ustabasi`
    folds that one into this, so there is never a second card for one ticket.
    """
    had = card["ustabasi_id"]
    if r["ticket"] in mine:
        ticket = r["ticket"]
    elif mine and not had:
        ticket = mine[-1]
    else:
        return card
    if ticket == had:
        return card
    try:
        now = board.attach_ustabasi(card["id"], ticket)
    except ValueError:                  # it is on another request's card
        return card
    if had in queue:
        # The ticket it had was filed with the same person's words. It keeps a
        # card, and that card is made here so that the mirror, which would see
        # an ordinary ticket with none, does not make one everybody reads.
        board.create_card(card["project_id"], title=card["title"], branch=card["branch"],
                          column=card["column"], executor="coding_agent",
                          machine=card["machine"], repo=card["repo"], ustabasi_id=had,
                          request_of=r["ref"], position=None)
    return now


def _follow(board: divanmod.Board, card: dict, r: dict, who: str, mine: list[int],
            queue: set[int]) -> bool:
    """The request onto its card: its ticket, a `request` event when its state
    or note changed, and the card moved when the state did or the ticket came.
    A card somebody dragged in between stays there until the state next
    changes, as a ticket's card does."""
    had = card["ustabasi_id"]
    card = _attach(board, card, r, mine, queue)
    attached = card["ustabasi_id"] != had
    last = board.request_state(card["id"]) or {}
    changed = last.get("state") != r["state"]
    said = changed or (last.get("note") or "")[:MAX_NOTE] != r["note"]
    if said:
        board.add_event(card["id"], "request", who,
                        {"state": r["state"], "note": r["note"], "ticket": r["ticket"]})
    if changed or attached:
        if card["ustabasi_id"] and r["state"] not in ("rejected", "done"):
            target = card["agent_column"] or "queued"
        else:
            target = COLUMN_OF[r["state"]]
        if card["column"] != target:
            board.move(card["id"], target, who=who)
    return said or attached


def sync(board: divanmod.Board, listing: dict, decided_by: dict | None = None) -> dict:
    """Every request in `listing` as exactly one card.

    On the product that owns `<projects>/<repo>` (`Board.project_for_repo`),
    else in the holding place until a product claims that folder. Held under
    the mirror's lock: a ticket being attached here is one the queue mirror
    may be importing at the same moment.

    A queue that cannot be read now leaves every ticket where it is, says why
    in `queue_error`, and keeps the rest going: the next read attaches them.
    """
    decided_by = decided_by or {}
    made = changed = 0
    error = ""
    tickets: dict[str, list[int]] = {}
    with board.mirror_lock:
        try:
            tickets = ustabasimod.tickets_by_base()
        except (sqlite3.Error, OSError) as exc:
            error = f"the queue could not be read: {exc}"
        queue = {t for ids in tickets.values() for t in ids}
        holder = board.unfiled_project()
        for r in listing["requests"]:
            clone = os.path.join(listing["projects"], r["repo"])
            home = board.project_for_repo(clone) or holder
            card = board.card_by_request(r["ref"])
            if card is None:
                card = _file(board, r, home, clone)
                if card is None:
                    continue
                made += 1
            elif card["project_id"] == holder["id"] and home["id"] != holder["id"]:
                board.rehome(card, home)
                card = board.get_card(card["id"]) or card
            mine = tickets.get(f"{listing['branch_prefix']}{r['person']}-{r['id']}") or []
            if _follow(board, card, r, decided_by.get(r["ref"], ""), mine, queue):
                changed += 1
    return {"made": made, "changed": changed, "queue_error": error}


class GoLive:
    """The board's reader of production requests, one per daemon."""

    def __init__(self, board: divanmod.Board, cli: Path | None = None):
        self.board = board
        self.cli = Path(cli) if cli else CLI
        self.python = sys.executable
        #: When the list was last asked for, on this clock. A test turns it.
        self.clock = time.monotonic
        #: The last list read, by `person/id`: what `board.item.get` shows of a
        #: request. Memory only; the next read after a restart fills it.
        self.requests: dict[str, dict] = {}
        #: The folder the products' repositories are checked out in, as the
        #: tool last said (`parse`): what a repository's name is read against.
        self.projects = str(Path.home() / "projects")
        self._read_at: float | None = None
        self._reading = asyncio.Lock()
        self._deciding = asyncio.Lock()
        self._said: str | None = None

    async def _run(self, args: list[str], timeout: float) -> str:
        """The tool, with `args`; its output, or `Refused` with its words."""
        if not self.cli.is_file():
            raise Refused(f"there is no {self.cli}")
        async with owned(self.python, "-I", str(self.cli), *args,
                         stdin=asyncio.subprocess.DEVNULL,
                         stdout=asyncio.subprocess.PIPE,
                         stderr=asyncio.subprocess.PIPE) as proc:
            try:
                out, err = await asyncio.wait_for(proc.communicate(), timeout)
            except asyncio.TimeoutError:
                raise Refused(f"divan-people {' '.join(args[:2])} did not answer"
                              f" in {int(timeout)} s") from None
            code = proc.returncode
        if code != 0:
            words = (err or out or b"").decode(errors="replace").strip()
            raise Refused(words[-MAX_WORDS:] or f"divan-people {' '.join(args[:2])} failed")
        return out.decode(errors="replace")

    def _say(self, words: str) -> None:
        """One log line per thing going wrong, not one per board read."""
        if words != self._said:
            log.warning("production requests: %s", words)
            self._said = words

    async def read(self, force: bool = False, decided_by: dict | None = None) -> bool:
        """Read the list and bring the cards up to date, at most every
        `READ_EVERY_S` unless `force`. True when it read; never raises.

        A read already under way is not waited for: the board read that
        started it waits for its answer, and every other one goes on with
        the cards as they are rather than queueing behind a slow tool."""
        if self._reading.locked() and not force:
            return False
        async with self._reading:
            now = self.clock()
            if (not force and self._read_at is not None
                    and now - self._read_at < READ_EVERY_S):
                return False
            self._read_at = now
            try:
                listing = parse(await self._run(["requests", "list", "--json"],
                                                LIST_TIMEOUT_S))
                self.requests = {r["ref"]: r for r in listing["requests"]}
                self.projects = listing["projects"]
                done = await asyncio.to_thread(sync, self.board, listing, decided_by)
            except Exception as exc:                       # noqa: BLE001 — never a failed read
                self._say(str(exc) or exc.__class__.__name__)
                return False
            if done["queue_error"]:
                self._say(done["queue_error"])
            else:
                self._said = None
            return True

    async def decide(self, ref: str, decision: str, note: str = "", digest: str = "") -> str:
        """`requests approve|reject ID [--note NOTE] [--digest D]`: what the
        tool printed, or `Refused` with its own words. One decision at a time.

        An approval is of the request as it was shown: `digest` is the one the
        caller was given with it (`block`), else the one of the last read, and
        the tool refuses when request.json or the bundle has changed since."""
        if decision not in DECISIONS:
            raise ValueError("a decision is approve or reject")
        if digest and not DIGEST_RE.match(digest):
            raise ValueError("a digest is 64 hex digits")
        args = ["requests", decision, ref] + (["--note", note] if note else [])
        seen = digest or (self.requests.get(ref) or {}).get("digest", "")
        if decision == "approve":
            if not seen:
                raise Refused(f"read {ref} first before approving it")
            args += ["--digest", seen]
        async with self._deciding:
            return await self._run(args, DECIDE_TIMEOUT_S)

    def block(self, card: dict, recorded: dict | None = None) -> dict:
        """A request card's request, as `board.item.get` shows it to the admin
        and the person who sent it: the last read, or what the board wrote
        down of it where nothing has been read since the start."""
        ref = card["request_ref"]
        person, _, rid = ref.partition("/")
        r = self.requests.get(ref)
        rec = recorded or {}
        return {"ref": ref, "person": person, "id": rid,
                "repo": (r or {}).get("repo", ""), "branch": (r or {}).get("branch", ""),
                "title": (r or {}).get("title") or card["title"],
                "what_and_why": (r or {}).get("what_and_why", ""),
                "preview_note": (r or {}).get("preview_note", ""),
                "commit": (r or {}).get("commit", ""),
                "digest": (r or {}).get("digest", ""),
                "state": r["state"] if r else rec.get("state"),
                "note": r["note"] if r else (rec.get("note") or ""),
                "ticket": r["ticket"] if r else rec.get("ticket")}
