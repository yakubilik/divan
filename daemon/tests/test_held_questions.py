"""A question Hermes can settle is never shown to the owner.

    uv run python -m pytest -q tests/test_held_questions.py

The owner, 23 Dec 2026: "if I am not really needed, I do not want to see it."
A ticket that blocks on a question has its notification put in a hidden queue
chat, where Hermes settles it with `ustabasi note` and ends on `[SILENT]`. The
board used to turn every blocked question into `asking` at once, and every
screen that draws `asking` called the owner: the question window, 'Needs you',
the amber counts, a browser banner. Guarded here:

  * a question Hermes answers with a note and `[SILENT]` is never `asking` at
    any poll in between, and nothing is pushed;
  * each of the four ways a question is handed over (a turn that needs the
    owner, no chat for it, `ustabasi escalate`, the cap) makes the card
    `asking` with the whole question, with one push and not two;
  * a second question on a ticket is held again, and a restart neither shows a
    held question nor hides a handed one;
  * a held question is still on the ticket for whoever opens it, and an answer
    sent from there reaches the ticket.

The queue is a SQLite file and a stub CLI (`board_world.py`) with the columns
and tables a question needs added: `ask`, `notifications`.
"""
from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import time
from pathlib import Path

import pytest

from board_world import run, world  # noqa: F401  (the fixture)

from divan import ustabasi as u
from divan.server import Server

#: A question long enough that a phone's copy would cut it: the board must
#: show it whole.
QUESTION = ("The Mac's lid is closed and it has nowhere to play sound, so the phone app closes at "
            "the first tap in the test; will you leave the lid open until the tests end, plug in "
            "headphones or a speaker, or shall we install a virtual sound output?")
TID = 7


class Queue:
    """The queue's side of a question: block, escalate, answer."""

    def __init__(self, path: Path):
        self.path = path
        conn = sqlite3.connect(path)
        conn.executescript("""
        ALTER TABLE tickets ADD COLUMN ask TEXT;
        CREATE TABLE notifications (id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id INTEGER,
                                    ts REAL, kind TEXT, text TEXT);
        """)
        conn.commit()
        conn.close()

    def sql(self, query: str, args=()) -> int:
        conn = sqlite3.connect(self.path)
        cur = conn.execute(query, args)
        conn.commit()
        conn.close()
        return cur.lastrowid

    def block(self, tid: int, question: str = QUESTION) -> int:
        """What the supervisor's `_escalate` writes, in one go: the block and its notification."""
        now = time.time()
        self.sql("UPDATE tickets SET status='blocked', ask=?, escalation=?, finished_at=? WHERE id=?",
                 (question, f"- {question}", now, tid))
        self.sql("INSERT INTO events (ticket_id, ts, kind, msg) VALUES (?,?,?,?)",
                 (tid, now, "blocked", "the worker asked"))
        return self.sql("INSERT INTO notifications (ticket_id, ts, kind, text) VALUES (?,?,?,?)",
                        (tid, now, "blocked", f"#{tid} ⛔ Sound in tests — BLOCKED\n- {question}"))

    def escalate(self, tid: int) -> int:
        """What `ustabasi escalate N` writes: the question again, as the owner's."""
        now = time.time()
        self.sql("INSERT INTO events (ticket_id, ts, kind, msg) VALUES (?,?,?,?)",
                 (tid, now, "escalated", "handed to the owner"))
        return self.sql("INSERT INTO notifications (ticket_id, ts, kind, text) VALUES (?,?,?,?)",
                        (tid, now, "blocked", f"#{tid} ⛔ Sound in tests — BLOCKED\n💬 not mine"))

    def answer(self, tid: int) -> None:
        """`ustabasi note N "…" --from hermes`: the ticket goes back in the queue."""
        self.sql("UPDATE tickets SET status='queued', escalation='', ask='' WHERE id=?", (tid,))

    def newest(self) -> int:
        conn = sqlite3.connect(self.path)
        n = conn.execute("SELECT COALESCE(MAX(id), 0) FROM notifications").fetchone()[0]
        conn.close()
        return n


@pytest.fixture()
def held(world, monkeypatch):  # noqa: F811
    monkeypatch.setattr(Server, "NOTICE_STATE", world.tmp / "ustabasi-notices.json")
    monkeypatch.setattr(Server, "FOLLOW_STATE", world.tmp / "ustabasi-follow.json")
    q = Queue(world.queue_db)
    world.ticket(TID, "Sound in tests", str(world.root / "divan"), "running")
    h = Harness(world, q)
    h.wire(world.srv)
    return h


class Harness:
    def __init__(self, world, q: Queue):  # noqa: F811
        self.world, self.q = world, q
        self.pushes: list[str] = []      # the daemon's own pushes, by chat title
        self.sends: list[dict] = []      # what was put in a queue chat
        self.after = q.newest()          # the follower's place in the queue

    def wire(self, srv: Server) -> None:
        """A chat send records the notice as the real one does and starts no CLI;
        a chat opens without an account; a push is written down."""
        async def send(dev, d):
            self.sends.append(dict(d))
            srv.db.append_event(d["chat_id"], "message.user", {"text": d["text"],
                                                               "quiet": bool(d.get("quiet"))})
            srv.db.update_chat(d["chat_id"], status="running")    # the turn has started
            return {"accepted": True, "queued": 0}

        async def open_chat(cwd, title):
            return srv.db.create_chat(provider="claude", model="opus", effort="high",
                                      perm_mode="bypass", cwd=cwd, title=title, background=1)

        async def notify(kind, chat):
            self.pushes.append(str(chat.get("title") or ""))

        srv.h_chat_send, srv._open_hermes_chat, srv.notify = send, open_chat, notify
        srv._followed_upto = self.after

    @property
    def srv(self) -> Server:
        return self.world.srv

    def follow(self) -> None:
        """One pass of the follower: what the queue sent, then the chats' turns."""
        self.after = run(self.srv._follow_pass(self.after))
        self.srv._followed_upto = self.after
        self.world.tmp.joinpath("ustabasi-follow.json").write_text(json.dumps({"after": self.after}))

    def surface(self) -> None:
        run(self.srv._surface_notices())

    def chat(self) -> dict:
        cid = self.srv._notices()["chats"][f"ticket:{TID}"]
        return self.srv.db.get_chat(cid)

    def turn(self, *replies: str, end: str = "turn.done") -> None:
        """Hermes's turn in the ticket's queue chat: what he said, then how it ended."""
        cid = self.chat()["id"]
        for reply in replies:
            self.srv.db.append_event(cid, "message.assistant", {"text": reply})
        if end:
            self.srv.db.append_event(cid, end, {})
            self.srv.db.update_chat(cid, status="idle")

    def poll(self) -> dict:
        """What a screen reads: the wall's ticket, the board's card, the bell's item."""
        wall = run(self.srv.h_ustabasi_list(None, {}))
        ticket = next(t for t in wall["tickets"] if t["id"] == TID)
        card = self.srv.db.divan.card_by_ustabasi(TID)
        bell = run(self.srv.h_ustabasi_notifications(None, {}))
        return {"status": card["agent_status"], "detail": card["agent_detail"],
                "ticket": ticket["status"], "held": bool(ticket.get("held")),
                "bell": bell["items"]}

    def banner_held_back(self, kind: str = "blocked", **extra) -> bool:
        """Whether the queue's own push for this notification is held back by the daemon."""
        return run(self.srv.h_ustabasi_notice_chat(None, {"ticket": TID, "kind": kind, **extra}))[
            "hidden"]


def test_a_question_hermes_settles_is_never_asking_and_pushes_nothing(held):
    seen = [held.poll()]
    assert seen[0]["status"] == "running"
    held.q.block(TID)
    seen.append(held.poll())                    # before the follower has read it
    assert held.banner_held_back()              # the queue's banner for it stays away
    held.follow()                               # in a hidden queue chat, quietly
    assert held.chat()["archived"] == 1 and held.sends[-1]["quiet"] is True
    seen.append(held.poll())
    held.turn("Checking the ticket.", end="")   # Hermes at work, no end yet
    held.surface()
    seen.append(held.poll())
    held.q.answer(TID)
    held.turn("[SILENT]")
    held.surface()
    held.follow()
    seen.append(held.poll())
    assert [s["status"] for s in seen] == ["running", "running", "running", "running", "queued"]
    assert all(s["ticket"] != "blocked" for s in seen), "the wall's red count stays as it was"
    assert all(s["bell"] == [] for s in seen), "the bell is given nothing to list or count"
    assert all(s["held"] for s in seen[1:4])
    assert held.chat()["archived"] == 1 and held.pushes == []


@pytest.mark.parametrize("ending", ["a reply", "an error", "no reply"])
def test_a_turn_that_needs_the_owner_hands_the_question_over_with_one_push(held, ending):
    held.q.block(TID)
    held.follow()
    if ending == "a reply":
        held.turn("Yakup has to pick: lid open, headphones, or a virtual output.")
    elif ending == "an error":
        held.turn(end="turn.error")
    else:
        held.turn(end="pool.exhausted")         # every account out: no turn.done
    assert held.poll()["status"] == "running"   # until the chat's turn is read
    held.surface()
    seen = held.poll()
    assert (seen["status"], seen["detail"], seen["ticket"]) == ("asking", QUESTION, "blocked")
    assert len(seen["bell"]) == 1 and not seen["held"]
    assert held.chat()["archived"] == 0 and held.pushes == [held.chat()["title"]]
    held.surface()
    held.follow()
    assert held.pushes == [held.chat()["title"]], "one push, not two"


def test_the_bell_is_given_a_question_only_once_it_is_handed_over(held):
    held.q.block(TID)
    held.follow()
    nid = held.q.newest()
    held.q.sql("INSERT INTO notifications (ticket_id, ts, kind, text) VALUES (?,?,?,?)",
               (None, time.time(), "limit", "every account is at its limit"))
    first = run(held.srv.h_ustabasi_notifications(None, {}))
    assert first["items"] == [] and first["last"] == nid - 1, "asked for again, past what came later"
    before = time.time()
    held.turn("Yakup has to pick: lid open, headphones, or a virtual output.")
    held.surface()
    then = run(held.srv.h_ustabasi_notifications(None, {"after": first["last"]}))
    assert [i["id"] for i in then["items"]] == [nid] and then["last"] == held.q.newest()
    # Both clients count by `ts`: it is new now, however long Hermes had it.
    assert before <= then["items"][0]["ts"] <= time.time()
    again = run(held.srv.h_ustabasi_notifications(None, {}))
    assert again["items"][0]["ts"] == then["items"][0]["ts"], "and is not new a second time"


def test_an_escalated_question_is_in_the_bell_once(held):
    held.q.block(TID)
    held.follow()
    held.q.escalate(TID)
    assert [i["id"] for i in held.poll()["bell"]] == [held.q.newest()]
    held.follow()
    assert [i["id"] for i in held.poll()["bell"]] == [held.q.newest()]


def test_in_a_chat_he_has_in_his_list_the_question_is_his_once_the_turn_ends(held):
    held.q.block(TID)
    held.follow()
    held.srv.db.update_chat(held.chat()["id"], archived=0)    # he opened it
    held.surface()
    assert held.poll()["status"] == "running"                 # the agent is still on it
    held.turn("Lid open, headphones, or a virtual output?")
    held.surface()
    seen = held.poll()
    assert (seen["status"], seen["detail"]) == ("asking", QUESTION)
    held.surface()
    assert held.pushes == [held.chat()["title"]]


def test_a_question_that_reaches_no_chat_is_handed_over_with_one_push(held):
    async def no_chat(cwd, title):
        raise RuntimeError("no account can open a chat")
    held.srv._open_hermes_chat = no_chat
    held.q.block(TID)
    assert held.banner_held_back(), "the follower is the one that pushes"
    held.follow()
    seen = held.poll()
    assert (seen["status"], seen["detail"], seen["ticket"]) == ("asking", QUESTION, "blocked")
    assert held.pushes == [f"#{TID} Sound in tests"]
    held.follow()
    held.surface()
    assert len(held.pushes) == 1


def test_escalate_hands_the_question_over_with_its_own_push_only(held):
    held.q.block(TID)
    held.follow()
    held.q.escalate(TID)
    seen = held.poll()
    assert (seen["status"], seen["detail"], seen["ticket"]) == ("asking", QUESTION, "blocked")
    # The escalation's own banner is the one push: the daemon lets it through.
    assert not held.banner_held_back(handed=True)
    told = len(held.sends)
    held.follow()
    assert len(held.sends) == told, "Hermes is not told the question a second time"
    assert held.chat()["archived"] == 0, "his chat is in the list, without a push of its own"
    held.turn("I escalated it: the sound question is Yakup's.")
    held.surface()
    assert held.pushes == []
    assert held.poll()["status"] == "asking"


def test_the_cap_hands_a_question_over_that_a_silent_turn_left_open(held):
    # The cap is the queue's `chat_first_minutes` (45 by default, the test
    # below); two seconds here, so the test can wait it out.
    held.world.tmp.joinpath("ustabasi.json").write_text(json.dumps({"chat_first_minutes": 2 / 60}))
    held.q.block(TID)
    held.follow()
    held.turn("[SILENT]")                       # answered nothing, the ticket still blocked
    held.surface()
    assert held.poll()["status"] == "running"
    assert held.poll()["bell"] == []
    time.sleep(2.1)
    seen = held.poll()
    assert (seen["status"], seen["detail"], seen["ticket"]) == ("asking", QUESTION, "blocked")
    assert len(seen["bell"]) == 1
    held.follow()
    held.surface()
    # The queue's first reminder, at the same moment, is the one push; the
    # daemon sends none of its own and lets that banner through.
    assert held.pushes == [] and not held.banner_held_back("reminder")


def test_a_turn_that_needs_him_after_the_reminder_adds_no_second_push(held):
    held.world.tmp.joinpath("ustabasi.json").write_text(json.dumps({"chat_first_minutes": 1 / 60}))
    held.q.block(TID)
    held.follow()
    time.sleep(1.1)
    # The cap passed: the queue's first reminder went out, its banner let through.
    held.q.sql("INSERT INTO notifications (ticket_id, ts, kind, text) VALUES (?,?,?,?)",
               (TID, time.time(), "reminder", f"#{TID} ⏰ Sound in tests — still waiting"))
    assert held.poll()["status"] == "asking"
    held.turn("Yakup has to pick: lid open, headphones, or a virtual output.")
    held.surface()
    assert held.chat()["archived"] == 0, "the chat is in his list, with what Hermes said"
    assert held.pushes == [], "the reminder was the push"


def test_a_second_question_on_a_handed_ticket_is_held_again(held):
    held.q.block(TID, "Lid open or headphones?")
    held.follow()
    held.turn("This one is Yakup's.")
    held.surface()
    assert held.poll()["status"] == "asking"
    held.q.answer(TID)                          # he answered; the worker goes on…
    held.q.sql("UPDATE tickets SET status='running' WHERE id=?", (TID,))
    assert held.poll()["status"] == "running"
    time.sleep(0.01)
    held.q.block(TID)                           # …and stops on a new question
    assert held.poll()["status"] == "running"
    held.follow()
    held.surface()
    seen = held.poll()
    assert seen["status"] == "running" and seen["held"]
    assert held.pushes == [held.chat()["title"]], "only the first question's push"


def test_a_restart_neither_shows_a_held_question_nor_hides_a_handed_one(held):
    held.world.ticket(8, "Pick a colour", str(held.world.root / "divan"), "running")
    held.q.block(TID)
    held.q.block(8, "Red or blue?")
    held.follow()
    cid8 = held.srv._notices()["chats"]["ticket:8"]
    held.srv.db.append_event(cid8, "message.assistant", {"text": "Red or blue is Yakup's call."})
    held.srv.db.append_event(cid8, "turn.done", {})
    held.srv.db.update_chat(cid8, status="idle")
    held.turn("[SILENT]")                       # #7: Hermes said nothing yet
    held.surface()
    assert held.poll()["status"] == "running"
    assert held.srv.db.divan.card_by_ustabasi(8)["agent_status"] == "asking"
    assert len(held.pushes) == 1
    held.pushes.clear()
    # The daemon goes and comes back on the same home: the notice state and
    # the follower's place are on disk; nothing is in memory any more.
    held.srv.db._c.close()
    held.world.srv = Server(held.srv.cfg)
    held.wire(held.world.srv)
    held.world.srv._followed_upto = None
    assert held.poll()["status"] == "running"
    assert held.world.srv.db.divan.card_by_ustabasi(8)["agent_status"] == "asking"
    held.surface()
    assert held.poll()["status"] == "running" and held.pushes == []


def test_a_held_question_stays_on_the_ticket_and_an_answer_reaches_it(held):
    held.q.block(TID)
    held.follow()
    assert held.poll()["status"] == "running"
    card = held.srv.db.divan.card_by_ustabasi(TID)
    got = run(held.srv.h_divan_card_get(None, {"card_id": card["id"]}))
    assert got["ticket"]["held"] is True and got["ticket"]["status"] == "running"
    assert got["ticket"]["ask"] == QUESTION, "readable on the card for whoever opens it"
    run(held.srv.h_ustabasi_note(None, {"id": TID, "text": "Install the virtual output."}))
    assert held.world.notes(TID) == ["Install the virtual output."]
    assert held.poll()["status"] == "queued"


def test_a_held_question_leaves_its_card_in_its_column(held):
    """Hermes having the question is not the ticket put aside: the card stays where the work
    is, and a drag out of the backlog has nothing to release."""
    held.poll()
    before = held.srv.db.divan.card_by_ustabasi(TID)["column"]
    assert before == "in_progress"
    held.q.block(TID)
    held.follow()
    for _ in range(2):                          # the board's read and the wall's both mirror
        assert held.poll()["held"] is True
        card = held.srv.db.divan.card_by_ustabasi(TID)
        assert (card["column"], card["agent_column"]) == (before, before)


def test_the_cap_is_the_queues_chat_first_minutes(world, monkeypatch):  # noqa: F811
    queue_cfg = Path(__file__).resolve().parents[2] / "ustabasi" / "ustabasi" / "config.py"
    default = re.search(r'"chat_first_minutes":\s*(\d+)', queue_cfg.read_text())
    assert default and int(default.group(1)) == u.CHAT_FIRST_MINUTES == 45
    assert u.chat_first_minutes() == 45
    (world.tmp / "ustabasi.json").write_text(json.dumps({"chat_first_minutes": 5}))
    assert u.chat_first_minutes() == 5

