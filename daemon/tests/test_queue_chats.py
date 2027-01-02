"""Every queue notification that needs the owner lands in a chat he can answer.

    uv run python -m pytest -q tests/test_queue_chats.py

A ticket filed from a chat (`card.origin_chat`) has always woken that chat.
Everything else the queue sent — a ticket filed from the CLI, the night watch,
triage, an escalation — reached Yakup only as a banner that opened the wall.
What is guarded here:

  * an origin-less ticket's notifications open one Hermes chat (chat.create, on
    the owner's accounts in the queue's order) and every later one is posted
    there (chat.send) — one create, two sends for two notifications;
  * a ticket with an origin chat still goes to that chat, and only there —
    except a question (`blocked`), which opens a '#N <title>' chat of its own,
    and the queue's housekeeping (`leftover`), which goes to a queue chat,
    for a ticket of any repo, and every later question for it goes there too;
  * the same notification read again after a restart opens no second chat and
    is not posted twice;
  * the message tells Hermes to lead with what Yakup has to do;
  * the queue's push asks the daemon for the chat and carries its id, and the
    banner says nothing more than it did;
  * the inbox hands each notification out with the chat it went to, and only
    what is the owner's (24 Dec 2026: what is not for him is not to reach him);
  * a queue chat opens out of sight, and its agent's reply puts it in the list
    with a push unless it is `[SILENT]` (the owner, 14 Dec 2026: no chat he can
    see unless he is needed); the queue's own banner for a hidden chat is held
    back.

The queue's database belongs to another program, so its tables are built here
by hand from its shape.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

import pytest

HOME = tempfile.mkdtemp(prefix="divan-queuechat-")
QUEUE = Path(tempfile.mkdtemp(prefix="divan-queuechat-q-"))
os.environ["DIVAN_HOME"] = HOME
os.environ["USTABASI_STATE_DIR"] = str(QUEUE / "state")
os.environ["USTABASI_CLI"] = str(QUEUE / "bin" / "ustabasi")
os.environ.pop("USTABASI_CONFIG", None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from divan import accounts as acct  # noqa: E402
from divan import push as pushmod  # noqa: E402
from divan import server as servermod  # noqa: E402
from divan import ustabasi as u  # noqa: E402
from divan.config import Config  # noqa: E402
from divan.server import Server  # noqa: E402

YAKUP, BEDRIYAN = "claude-759b47", "claude-37a8a4"


def queue_db(root: Path) -> sqlite3.Connection:
    (QUEUE / "state").mkdir(parents=True, exist_ok=True)
    (QUEUE / "bin").mkdir(parents=True, exist_ok=True)
    (QUEUE / "config.json").write_text(json.dumps({
        "owner_language": "tr",
        "claude_accounts": [{"name": "brynq", "dir": "/x/accounts/claude-ea4eb4"},
                            {"name": "yakup", "dir": f"/x/accounts/{YAKUP}"},
                            {"name": "bedriyan", "dir": f"/y/accounts/{BEDRIYAN}"}]}))
    db = QUEUE / "state" / "ustabasi.db"
    if db.exists():
        db.unlink()
    conn = sqlite3.connect(db)
    conn.executescript("""
    CREATE TABLE tickets (id INTEGER PRIMARY KEY, title TEXT, card TEXT, repo TEXT, status TEXT,
                          ask TEXT);
    CREATE TABLE notifications (id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id INTEGER, ts REAL,
                                kind TEXT, text TEXT);
    CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
    """)
    conn.executemany("INSERT INTO tickets VALUES (?,?,?,?,?,?)", [
        (1, "Fix the login", json.dumps({"goal": "g"}), str(root / "ledger"), "done", None),
        (2, "Pick a colour", json.dumps({"goal": "g", "origin_chat": "ORIGIN"}),
         str(root / "ledger"), "blocked", "Red or blue?"),
        (3, "Tidy scripts", json.dumps({"goal": "g"}), str(root / "loose"), "failed", None),
    ])
    conn.commit()
    return conn


def notify(conn, ticket, kind, text) -> int:
    cur = conn.execute("INSERT INTO notifications (ticket_id, ts, kind, text) VALUES (?,?,?,?)",
                       (ticket, 1.0, kind, text))
    conn.commit()
    return cur.lastrowid


@pytest.fixture()
def world(monkeypatch):
    root = Path(tempfile.mkdtemp(prefix="divan-queuechat-root-")).resolve()
    (root / "ledger").mkdir()
    (root / "loose").mkdir()
    # Another test file may have imported the daemon first, with its own
    # environment: the queue and the notice store are pointed here outright.
    monkeypatch.delenv("USTABASI_CONFIG", raising=False)
    monkeypatch.setattr(u, "STATE_DIR", QUEUE / "state")
    monkeypatch.setattr(u, "DB_PATH", QUEUE / "state" / "ustabasi.db")
    monkeypatch.setattr(u, "CLI", QUEUE / "bin" / "ustabasi")
    monkeypatch.setattr(Server, "NOTICE_STATE", root / "ustabasi-notices.json")
    conn = queue_db(root)
    cfg = Config.load()
    cfg.allowed_roots = [str(root)]
    cfg.save()

    def build() -> Server:
        srv = Server(Config.load())
        for aid in (YAKUP, BEDRIYAN):
            srv.accounts[aid] = acct.Account(id=aid, provider="claude", label=aid,
                                             home=str(root / ".acc" / aid))
        return srv

    srv = build()
    # One home for every test here, so each world's product has a name of its own.
    project = srv.db.divan.create_project(name=f"Ledger {root.name}", repos=[str(root / "ledger")])
    # Hermes is installed on every account in this world.
    monkeypatch.setattr(servermod.agents, "find", lambda aid, home=None, cwd=None: {"id": aid})
    calls: list[tuple[str, dict]] = []
    yield {"root": root, "conn": conn, "build": build, "srv": srv, "calls": calls,
           "project": project}
    conn.close()
    shutil.rmtree(root, ignore_errors=True)


def spy(srv: Server, calls: list) -> Server:
    """Count the client calls the follower makes; a send records, it starts no CLI."""
    real_create, real_update = srv.h_chat_create, srv.h_chat_update

    async def create(dev, d):
        calls.append(("chat.create", dict(d)))
        return await real_create(dev, d)

    async def update(dev, d):
        calls.append(("chat.update", dict(d)))
        return await real_update(dev, d)

    async def send(dev, d):
        calls.append(("chat.send", dict(d)))
        return {"accepted": True, "queued": 0}

    class Session:
        def __init__(self, cid):
            self.cid = cid

        async def send(self, text, attachments):
            calls.append(("origin.send", {"chat_id": self.cid, "text": text}))

    srv.h_chat_create, srv.h_chat_update, srv.h_chat_send = create, update, send
    srv.sessions.get = lambda cid: Session(cid)
    return srv


def named(calls, what):
    return [d for kind, d in calls if kind == what]


def test_origin_less_ticket_opens_one_hermes_chat_and_posts_every_notification(world):
    srv, conn, calls = spy(world["srv"], world["calls"]), world["conn"], world["calls"]
    start = u.newest_notification()
    notify(conn, 1, "blocked", "#1 ⛔ Fix the login — asks\nWhich provider?\n\nustabasi show 1")
    notify(conn, 1, "done", "#1 ✅ Fix the login — done")
    last = asyncio.run(srv._follow_pass(start))
    assert last == start + 2

    creates, sends = named(calls, "chat.create"), named(calls, "chat.send")
    assert len(creates) == 1 and len(sends) == 2
    c = creates[0]
    assert c["agent_id"] == "user:hermes"
    assert c["account_id"] == YAKUP            # yakup first, as the queue orders them
    assert c["cwd"] == str(world["root"] / "ledger")
    assert sends[0]["chat_id"] == sends[1]["chat_id"]
    chat = srv.db.get_chat(sends[0]["chat_id"])
    assert chat is not None and chat["agent_id"] == "user:hermes"
    assert chat["project_id"] == world["project"]["id"]
    assert "#1" in chat["title"]
    assert "Which provider?" in sends[0]["text"]
    assert not named(calls, "origin.send")


def origin_of_2(srv, conn, root) -> str:
    origin = srv.db.create_chat(provider="claude", model="opus", effort="high", perm_mode="bypass",
                                cwd=str(root), title="where it was filed")
    conn.execute("UPDATE tickets SET card=? WHERE id=2",
                 (json.dumps({"goal": "g", "origin_chat": origin["id"]}),))
    conn.commit()
    return origin["id"]


def test_ticket_with_origin_chat_goes_to_that_chat_only(world):
    srv, conn, calls = spy(world["srv"], world["calls"]), world["conn"], world["calls"]
    origin = origin_of_2(srv, conn, world["root"])
    start = u.newest_notification()
    notify(conn, 2, "done", "#2 ✅ Pick a colour — done\nBlue it is.")
    notify(conn, 2, "failed", "#2 ✖ Pick a colour — failed")
    asyncio.run(srv._follow_pass(start))
    assert not named(calls, "chat.create") and not named(calls, "origin.send")
    told = named(calls, "chat.send")
    assert [t["chat_id"] for t in told] == [origin, origin]
    assert "Blue it is." in told[0]["text"]



def test_a_red_ci_reaches_the_origin_as_a_notice_and_housekeeping_does_not(world):
    srv, conn, calls = spy(world["srv"], world["calls"]), world["conn"], world["calls"]
    origin = origin_of_2(srv, conn, world["root"])
    start = u.newest_notification()
    notify(conn, 2, "ci", "#2 \U0001F534 Pick a colour \u2014 pushed to main but CI is red: CI (failed).\n\n"
                          "Detail: ustabasi show 2")
    notify(conn, 2, "leftover", "#2 \U0001F9DF Pick a colour \u2014 1 process left behind. Look soon:")
    asyncio.run(srv._follow_pass(start))
    told = named(calls, "chat.send")
    assert [t["chat_id"] == origin for t in told] == [True, False]
    # The head the screens draw as a notice, and the news the first line carried.
    assert told[0]["text"].startswith("\U0001F514 ustabasi #2 CI is red: Pick a colour\n\n"
                                      "pushed to main but CI is red: CI (failed).\n\nYou filed")
    assert "Detail:" not in told[0]["text"]
    # The banner for the housekeeping opens the chat it went to, held back with it.
    assert asyncio.run(srv.h_ustabasi_notice_chat(None, {"ticket": 2, "kind": "leftover"})) == {
        "chat_id": told[1]["chat_id"], "hidden": True}
    # A title the queue cut at 70 characters is still read past.
    long = "Panel \u2014 make the notice card read the same on the phone and on the web panel"
    assert u._first_line_news(f"#7 x {long[:70]} \u2014 FAILED", long) == ""
    assert u._first_line_news("\U0001F512 reminder \u2014 divan: 2 finished", "") == ""

def test_the_pointer_to_the_queue_is_dropped_whatever_language_labels_it():
    # the queue words its lines in the owner's language (ustabasi/words.py): `Detail:` may be another word
    assert u._points_at_queue("ustabasi ls")
    assert u._points_at_queue("Detail: ustabasi show 2")
    assert u._points_at_queue("Detalle: ustabasi show 2")
    assert not u._points_at_queue('Answer: ustabasi note 2 "..."')
    assert not u._points_at_queue("Detalle: the branch is kept")


def test_a_question_opens_the_tickets_own_chat_not_the_origin(world):
    srv, conn, calls = spy(world["srv"], world["calls"]), world["conn"], world["calls"]
    origin = origin_of_2(srv, conn, world["root"])
    start = u.newest_notification()
    notify(conn, 2, "blocked", "#2 ⛔ Pick a colour\nRed or blue?")
    last = asyncio.run(srv._follow_pass(start))
    conn.execute("UPDATE tickets SET ask='Which shade?' WHERE id=2")
    conn.commit()
    notify(conn, 2, "blocked", "#2 ⛔ Pick a colour\nWhich shade?")
    asyncio.run(srv._follow_pass(last))
    creates, told = named(calls, "chat.create"), named(calls, "chat.send")
    assert [c["title"] for c in creates] == ["#2 Pick a colour"]
    assert len(told) == 2 and told[0]["chat_id"] == told[1]["chat_id"] != origin
    # Every chat title leads with its project (`session.with_project`).
    assert srv.db.get_chat(told[0]["chat_id"])["title"].endswith("· #2 Pick a colour")
    assert "Red or blue?" in told[0]["text"] and "ustabasi note 2" in told[0]["text"]
    assert "Which shade?" in told[1]["text"]
    # The banner for that question opens the same chat.
    assert asyncio.run(srv.h_ustabasi_notice_chat(None, {"ticket": 2, "kind": "blocked"})) == {
        "chat_id": told[0]["chat_id"], "hidden": True}


def test_a_question_on_a_repo_that_is_no_product_gets_its_own_chat(world):
    srv, conn, calls = spy(world["srv"], world["calls"]), world["conn"], world["calls"]
    conn.execute("UPDATE tickets SET ask='Keep or drop?' WHERE id=3")
    conn.commit()
    start = u.newest_notification()
    notify(conn, 3, "blocked", "#3 ⛔ Tidy scripts\nKeep or drop?")
    asyncio.run(srv._follow_pass(start))
    creates, told = named(calls, "chat.create"), named(calls, "chat.send")
    assert [c["title"] for c in creates] == ["#3 Tidy scripts"]
    assert creates[0]["title"] != srv.NOTICE_GENERAL
    assert creates[0]["cwd"] == str(world["root"] / "loose")
    chat = srv.db.get_chat(told[0]["chat_id"])
    assert chat["title"].endswith("· #3 Tidy scripts") and chat["project_set"] == 1   # Unfiled, by hand
    assert "Keep or drop?" in told[0]["text"]


def test_projectless_and_ticketless_share_the_general_chat(world):
    srv, conn, calls = spy(world["srv"], world["calls"]), world["conn"], world["calls"]
    start = u.newest_notification()
    notify(conn, 3, "failed", "#3 ✖ Tidy scripts — failed")
    notify(conn, None, "disk", "💾 2 GB left")
    notify(conn, None, "limit", "⏸ paused")             # asks nothing: no chat
    asyncio.run(srv._follow_pass(start))
    creates, sends = named(calls, "chat.create"), named(calls, "chat.send")
    assert len(creates) == 1 and creates[0]["title"] == srv.NOTICE_GENERAL
    assert len(sends) == 2 and sends[0]["chat_id"] == sends[1]["chat_id"]
    assert srv.db.get_chat(sends[0]["chat_id"])["project_set"] == 1   # Unfiled, by hand


def test_a_restart_turns_no_notification_into_a_second_chat(world):
    srv, conn, calls = spy(world["srv"], world["calls"]), world["conn"], world["calls"]
    start = u.newest_notification()
    notify(conn, 1, "blocked", "#1 ⛔ Fix the login\nWhich provider?")
    asyncio.run(srv._follow_pass(start))
    assert len(named(calls, "chat.create")) == 1 and len(named(calls, "chat.send")) == 1

    # A new process, and a cursor that never reached the disk: the same
    # notification is read again.
    again: list = []
    srv2 = spy(world["build"](), again)
    asyncio.run(srv2._follow_pass(start))
    assert named(again, "chat.create") == [] and named(again, "chat.send") == []
    # …and the ticket's next notification goes to the chat it already has.
    notify(conn, 1, "done", "#1 ✅ done")
    asyncio.run(srv2._follow_pass(start))
    assert named(again, "chat.create") == []
    assert [d["chat_id"] for d in named(again, "chat.send")] == [named(calls, "chat.send")[0]["chat_id"]]


def test_the_message_tells_hermes_to_lead_with_what_yakup_must_do(world):
    srv, conn, calls = spy(world["srv"], world["calls"]), world["conn"], world["calls"]
    start = u.newest_notification()
    notify(conn, 1, "done", "#1 ✅ Fix the login — done")
    asyncio.run(srv._follow_pass(start))
    sent = named(calls, "chat.send")[0]
    text = sent["text"]
    assert u.HIDDEN_RULE in text and sent["quiet"] is True
    assert "what Yakup has to do" in text and "nothing, FYI" not in text
    assert "Turkish" in text and "ustabasi note 1" in text
    assert "settle the question" not in text
    # A chat already in his list keeps the old wording.
    assert u.LEAD_WITH in u.notice_message({"ticket": 1, "kind": "done", "title": "t",
                                            "body": "", "ask": ""}, "tr")


def test_a_red_ci_is_for_the_chat_to_fix_not_to_report():
    f = {"ticket": 1, "kind": "ci", "title": "t", "body": "", "ask": ""}
    assert u.CI_RED in u.notice_message(f, "tr") and u.CI_RED in u.follow_message(f)
    done = dict(f, kind="done")
    assert u.CI_RED not in u.notice_message(done, "tr") + u.follow_message(done)


def test_what_no_ticket_is_the_reason_of_comes_with_what_to_do_about_it():
    for kind in ("flaky", "jam"):
        assert u.wants_chat(kind) and kind not in u.FOLLOW_KINDS
        said = u.notice_message({"ticket": None, "kind": kind, "title": "t", "body": "b", "ask": ""}, "tr")
        assert u.NOTICE_JOB[kind] in said


def hidden_chat(srv, calls, conn) -> str:
    start = u.newest_notification()
    notify(conn, 1, "blocked", "#1 ⛔ Fix the login\nWhich provider?")
    asyncio.run(srv._follow_pass(start))
    return named(calls, "chat.send")[0]["chat_id"]


def finish(srv, cid, *replies: str, failed: bool = False) -> None:
    """One turn: the agent's messages, then how it ended."""
    for reply in replies:
        srv.db.append_event(cid, "message.assistant", {"text": reply})
    srv.db.append_event(cid, "turn.error" if failed else "turn.done", {})


def test_a_queue_chat_stays_hidden_when_its_agent_says_silent(world):
    srv, conn, calls = spy(world["srv"], world["calls"]), world["conn"], world["calls"]
    pushed = []

    async def notify_(kind, chat):
        pushed.append(kind)
    srv.notify = notify_
    cid = hidden_chat(srv, calls, conn)
    chat = srv.db.get_chat(cid)
    assert chat["archived"] == 1 and chat["background"] == 1
    finish(srv, cid, "Checking the ticket.", "[SILENT]")
    asyncio.run(srv._surface_notices())
    assert srv.db.get_chat(cid)["archived"] == 1 and pushed == []
    # The next reply needs him: the chat is his now, with a push.
    finish(srv, cid, "Needs a decision: A or B?")
    asyncio.run(srv._surface_notices())
    chat = srv.db.get_chat(cid)
    assert chat["archived"] == 0 and chat["background"] == 0 and pushed == ["queue"]
    asyncio.run(srv._surface_notices())
    assert pushed == ["queue"]

    # Put away again, the next notice goes out of sight, and what it said
    # while in the list does not bring it back.
    srv.db.update_chat(cid, archived=1)
    start = u.newest_notification()
    notify(conn, 1, "done", "#1 ✅ Fix the login — done")
    asyncio.run(srv._follow_pass(start))
    assert named(calls, "chat.send")[-1]["quiet"] is True
    assert srv.db.get_chat(cid)["background"] == 1 and pushed == ["queue"]
    finish(srv, cid, "[SILENT]")
    asyncio.run(srv._surface_notices())
    assert srv.db.get_chat(cid)["archived"] == 1 and pushed == ["queue"]


def test_a_question_followed_by_a_silent_turn_is_still_shown(world):
    srv, conn, calls = spy(world["srv"], world["calls"]), world["conn"], world["calls"]
    srv.notify = lambda kind, chat: asyncio.sleep(0)
    cid = hidden_chat(srv, calls, conn)
    finish(srv, cid, "Which provider, Yakup?")
    finish(srv, cid, "[SILENT]")
    asyncio.run(srv._surface_notices())
    assert srv.db.get_chat(cid)["archived"] == 0


def test_a_reply_that_only_ends_in_silent_is_shown(world):
    srv, conn, calls = spy(world["srv"], world["calls"]), world["conn"], world["calls"]
    srv.notify = lambda kind, chat: asyncio.sleep(0)
    cid = hidden_chat(srv, calls, conn)
    finish(srv, cid, "Which provider, Yakup?\n[SILENT]")
    asyncio.run(srv._surface_notices())
    assert srv.db.get_chat(cid)["archived"] == 0


def test_a_failed_turn_in_a_hidden_queue_chat_is_shown(world):
    srv, conn, calls = spy(world["srv"], world["calls"]), world["conn"], world["calls"]
    srv.notify = lambda kind, chat: asyncio.sleep(0)
    cid = hidden_chat(srv, calls, conn)
    finish(srv, cid, failed=True)
    asyncio.run(srv._surface_notices())
    assert srv.db.get_chat(cid)["archived"] == 0


def test_the_banner_for_a_hidden_chat_is_held_back(world, monkeypatch):
    srv, conn, calls = spy(world["srv"], world["calls"]), world["conn"], world["calls"]
    got = asyncio.run(srv.h_ustabasi_notice_chat(None, {"ticket": 1, "kind": "blocked"}))
    assert got["chat_id"] and got["hidden"] is True

    async def protocol(cfg, typ, data):
        return got
    posted = []

    class Client:
        def __init__(self, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json):
            posted.extend(json)
    import divan.__main__ as mainmod
    monkeypatch.setattr(mainmod, "_protocol", protocol)
    monkeypatch.setattr(pushmod.httpx, "AsyncClient", Client)
    asyncio.run(pushmod.send_push(["ExponentPushToken[x]"], "t", "b",
                                  {"source": "ustabasi", "ticket": 1, "kind": "blocked"}))
    assert posted == []
    # A reminder never reaches the chat, so its banner still goes.
    assert asyncio.run(srv.h_ustabasi_notice_chat(None, {"ticket": 1, "kind": "reminder"}))[
        "hidden"] is False


#: Triage's question on #276 (23 Dec 2026), translated into English, the way the queue's
#: record keeps it — and the push it sent, which drops the context in front of a long
#: question (`notify.escalation_message` in the queue, through its `_tidy`). The chat used to
#: be handed the push.
Q276 = ("The Mac's lid is closed and it has nowhere to play sound, so the phone app closes at the "
        "first tap in the test; will you leave the lid open until the tests end, plug in headphones "
        "or a speaker, or shall we install a virtual sound output?")
PUSH_276 = ("#4 ⛔ Phone app: tests on the simulator — BLOCKED\n"
            "- …will you leave the lid open until the tests end, plug in headphones or a speaker, or "
            "shall we install a virtual sound output?\n\n"
            'Answer: ustabasi note 4 "..."\nDetail: ustabasi show 4')


def test_a_question_reaches_its_chat_whole_not_as_the_push_cut_it(world):
    srv, conn, calls = spy(world["srv"], world["calls"]), world["conn"], world["calls"]
    origin = srv.db.create_chat(provider="claude", model="opus", effort="high", perm_mode="bypass",
                                cwd=str(world["root"]), title="where it was filed")["id"]
    # The queue's own column, which this hand-made table had not needed until now.
    conn.execute("ALTER TABLE tickets ADD COLUMN escalation TEXT")
    conn.execute("INSERT INTO tickets (id, title, card, repo, status, ask, escalation) VALUES (?,?,?,?,?,?,?)",
                 (4, "Phone app: tests on the simulator", json.dumps({"goal": "g", "origin_chat": origin}),
                  str(world["root"] / "ledger"), "blocked", None, f"- {Q276}"))
    conn.commit()
    start = u.newest_notification()
    notify(conn, 4, "blocked", PUSH_276)
    asyncio.run(srv._follow_pass(start))
    told = named(calls, "chat.send")
    assert len(told) == 1 and told[0]["chat_id"] != origin
    assert f"- {Q276}" in told[0]["text"], told[0]["text"]
    assert "- …will you" not in told[0]["text"]
    # …and the chat it was filed from, were it the one told, would get the same whole question
    got, _ = u.followed(start)
    assert f"- {Q276}" in u.follow_message(got[0])


def test_a_question_is_settled_in_the_chat_before_it_is_put_to_yakup(world):
    srv, conn, calls = spy(world["srv"], world["calls"]), world["conn"], world["calls"]
    start = u.newest_notification()
    notify(conn, 1, "blocked", "#1 ⛔ Fix the login\nFix the broken test on main, or skip it?")
    asyncio.run(srv._follow_pass(start))
    text = named(calls, "chat.send")[0]["text"]
    assert "settle the question yourself" in text and "no answer without him" in text
    # its answer is not his: a plain note outranks the verifier
    assert 'ustabasi note 1 "…" --from hermes' in text


def test_accounts_skip_one_the_queue_knows_is_limited(world):
    world["conn"].execute("INSERT INTO meta VALUES ('limit_until:yakup', '99999999999')")
    world["conn"].commit()
    assert u.notice_accounts() == [BEDRIYAN, YAKUP]


def test_notice_chat_call_and_inbox_carry_the_chat(world):
    srv, conn, calls = spy(world["srv"], world["calls"]), world["conn"], world["calls"]
    # The push asks first, before the queue has recorded the notification…
    got = asyncio.run(srv.h_ustabasi_notice_chat(None, {"ticket": 1, "kind": "blocked"}))
    cid = got["chat_id"]
    assert cid and srv.db.get_chat(cid)
    assert asyncio.run(srv.h_ustabasi_notice_chat(None, {"ticket": 1, "kind": "reminder"}))["chat_id"] == cid
    assert asyncio.run(srv.h_ustabasi_notice_chat(None, {"ticket": 2, "kind": "done"}))["chat_id"] != cid
    # …then the follower posts into that same chat.
    start = u.newest_notification()
    nid = notify(conn, 1, "blocked", "#1 ⛔ Fix the login\nWhich provider?")
    asyncio.run(srv._follow_pass(start))
    assert len([c for c in named(calls, "chat.create") if "#1" in c["title"]]) == 1
    assert named(calls, "chat.send")[0]["chat_id"] == cid
    assert bell(srv)["items"] == [], "it is still Hermes's"
    srv.notify = lambda kind, chat: asyncio.sleep(0)
    finish(srv, cid, "Which provider is yours to say.")
    asyncio.run(srv._surface_notices())
    assert [(i["id"], i["chat"]) for i in bell(srv)["items"]] == [(nid, cid)]


def bell(srv, after: int = 0) -> dict:
    return asyncio.run(srv.h_ustabasi_notifications(None, {"after": after}))


def test_the_inbox_has_what_a_queue_chat_could_not_settle_and_nothing_else(world):
    srv, conn, calls = spy(world["srv"], world["calls"]), world["conn"], world["calls"]
    srv.notify = lambda kind, chat: asyncio.sleep(0)
    start = srv._followed_upto = u.newest_notification()
    # About no ticket, about one nobody filed from a chat, and what opens no chat at all.
    battery = notify(conn, None, "battery", "the Mac is not charging")
    done = notify(conn, 1, "done", "#1 ✅ Fix the login — done")
    for kind in u.QUIET_KINDS:
        notify(conn, 1, kind, f"a {kind}")
    assert bell(srv) == {"available": True, "items": [], "last": battery - 1}, "not read yet"
    srv._followed_upto = asyncio.run(srv._follow_pass(start))
    general, login = (srv.notice_chat_of(nid=n) for n in (battery, done))
    assert bell(srv)["items"] == [] and bell(srv)["last"] == battery - 1
    finish(srv, general, "[SILENT]")
    finish(srv, login, "The login works, but the key has to be yours.")
    asyncio.run(srv._surface_notices())
    got = bell(srv, battery - 1)
    assert [(i["id"], i["chat"]) for i in got["items"]] == [(done, login)]
    assert got["last"] == u.newest_notification(), "the settled one is not waited for"
    assert got["items"][0]["ts"] > 1.0, "new from when it became his"
    # The ticket's chat is in his list now and gets the next one in the open:
    # how the ticket ended is his at once, what is the agent's to do is not.
    notify(conn, 1, "ci", "#1 \U0001F534 Fix the login — CI is red")
    later = notify(conn, 1, "failed", "#1 ✖ Fix the login — failed")
    srv._followed_upto = asyncio.run(srv._follow_pass(done))
    assert [i["id"] for i in bell(srv)["items"]] == [later, done]


def test_a_notice_whose_chat_asks_him_for_approval_is_in_the_inbox(world):
    srv, conn = spy(world["srv"], world["calls"]), world["conn"]
    start = u.newest_notification()
    nid = notify(conn, None, "leftover", "a process was left behind")
    srv._followed_upto = asyncio.run(srv._follow_pass(start))
    srv.db.update_chat(srv.notice_chat_of(nid=nid), archived=0)
    asyncio.run(srv._surface_notices())
    assert [i["id"] for i in bell(srv)["items"]] == [nid]


def test_the_general_chat_in_his_list_is_left_alone_by_the_next_notice(world):
    srv, conn, calls = spy(world["srv"], world["calls"]), world["conn"], world["calls"]
    start = u.newest_notification()
    first = notify(conn, None, "auth", "main is signed out")
    asyncio.run(srv._follow_pass(start))
    shown = srv.notice_chat_of(nid=first)
    srv.db.update_chat(shown, archived=0)
    second = notify(conn, None, "battery", "the Mac is not charging")
    asyncio.run(srv._follow_pass(first))
    aside = srv.notice_chat_of(nid=second)
    assert aside != shown and srv.db.get_chat(aside)["archived"] == 1
    assert named(calls, "chat.send")[-1]["quiet"] is True


def test_a_notice_into_a_chat_put_away_by_hand_keeps_the_place_in_the_queue(world):
    # 24 Dec 2026: the cursor came back as that chat's last events, and the
    # follower and the board failed on it for eight hours.
    srv, conn = spy(world["srv"], world["calls"]), world["conn"]
    start = u.newest_notification()
    first = notify(conn, None, "auth", "main is signed out")
    asyncio.run(srv._follow_pass(start))
    cid = srv.notice_chat_of(nid=first)
    finish(srv, cid, "seen")
    srv.db.update_chat(cid, archived=1, background=0)
    second = notify(conn, None, "battery", "the Mac is not charging")
    assert asyncio.run(srv._follow_pass(first)) == second
    assert srv.notice_chat_of(nid=second) == cid


def test_a_ticket_a_hidden_queue_chat_filed_ends_there_out_of_sight(world):
    srv, conn, calls = spy(world["srv"], world["calls"]), world["conn"], world["calls"]
    srv.notify = lambda kind, chat: asyncio.sleep(0)
    hidden = hidden_chat(srv, calls, conn)
    conn.execute("UPDATE tickets SET card=? WHERE id=3", (json.dumps({"origin_chat": hidden}),))
    start = srv._followed_upto = u.newest_notification()
    nid = notify(conn, 3, "failed", "#3 ✖ Tidy scripts — failed")
    assert bell(srv)["items"] == [] and bell(srv)["last"] < nid, "it may still be his"
    srv._followed_upto = asyncio.run(srv._follow_pass(start))
    told = named(calls, "chat.send")[-1]
    assert told["chat_id"] == hidden and told["quiet"] is True and u.HIDDEN_RULE in told["text"]
    finish(srv, hidden, "[SILENT]")
    asyncio.run(srv._surface_notices())
    assert srv.db.get_chat(hidden)["archived"] == 1 and bell(srv)["items"] == []
    srv.db.update_chat(hidden, archived=0)          # shown later, for something else
    assert bell(srv)["items"] == [], "what was settled stays settled"


def test_the_inbox_has_how_a_ticket_of_his_chat_ended_but_not_its_red_ci(world):
    srv, conn, calls = spy(world["srv"], world["calls"]), world["conn"], world["calls"]
    origin = origin_of_2(srv, conn, world["root"])
    done = notify(conn, 2, "done", "#2 ✅ Pick a colour — done")
    notify(conn, 2, "ci", "#2 \U0001F534 Pick a colour — CI is red")
    assert [(i["id"], i["chat"]) for i in bell(srv)["items"]] == [(done, origin)]
    srv.db.update_chat(origin, archived=1)          # read and put away: still his chat
    assert [i["id"] for i in bell(srv)["items"]] == [done]
    srv.db.update_chat(origin, background=1)        # filed by an agent working out of sight
    assert bell(srv)["items"] == []


def test_a_notice_no_chat_could_be_opened_for_is_in_the_inbox(world):
    srv, conn = spy(world["srv"], world["calls"]), world["conn"]

    async def no_chat(cwd, title):
        raise RuntimeError("no account can open a chat")
    srv._open_hermes_chat = no_chat
    start = u.newest_notification()
    nid = notify(conn, None, "auth", "main is signed out")
    srv._followed_upto = asyncio.run(srv._follow_pass(start))
    assert [i["id"] for i in bell(srv)["items"]] == [nid]


def test_the_queue_push_carries_the_chat_id_and_nothing_more(monkeypatch):
    asked, posted = [], []

    async def protocol(cfg, typ, data):
        asked.append((typ, data))
        return {"chat_id": "CHAT-9"}

    class Client:
        def __init__(self, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json):
            posted.extend(json)

            class R:
                status_code = 200
                text = ""
            return R()

    import divan.__main__ as mainmod
    monkeypatch.setattr(mainmod, "_protocol", protocol)
    monkeypatch.setattr(pushmod.httpx, "AsyncClient", Client)
    data = {"source": "ustabasi", "ticket": 7, "kind": "blocked", "screen": "ustabasi"}
    asyncio.run(pushmod.send_push(["ExponentPushToken[x]"], "⛔ ustabasi #7", "Title — waiting for an answer", data))
    assert asked == [("ustabasi.notice_chat", {"ticket": 7, "kind": "blocked"})]
    assert posted[0]["data"] == {**data, "chat_id": "CHAT-9"}
    assert posted[0]["title"] == "⛔ ustabasi #7" and posted[0]["body"] == "Title — waiting for an answer"

    # A daemon's own push is never touched, and a daemon that is not there
    # costs the banner its chat, not the banner.
    asked.clear()
    posted.clear()
    asyncio.run(pushmod.send_push(["ExponentPushToken[x]"], "t", "b", {"chat_id": "C1", "kind": "done"}))
    assert asked == [] and posted[0]["data"] == {"chat_id": "C1", "kind": "done"}

    async def gone(cfg, typ, data):
        raise SystemExit("connection refused")
    monkeypatch.setattr(mainmod, "_protocol", gone)
    posted.clear()
    asyncio.run(pushmod.send_push(["ExponentPushToken[x]"], "t", "b", dict(data)))
    assert posted[0]["data"] == data


def test_a_notice_a_restart_is_still_taking_back_stays_hidden(world):
    # The daemon updated a second after the notice went in: every chat reads
    # idle at start, and before its turn was taken back the notice looked
    # like one nobody answered.
    srv, conn, calls = spy(world["srv"], world["calls"]), world["conn"], world["calls"]
    pushed = []

    async def notify_(kind, chat):
        pushed.append(kind)
    srv.notify = notify_
    cid = hidden_chat(srv, calls, conn)
    srv.db.append_event(cid, "message.user", {"text": "notice", "quiet": True})

    async def restart():
        back = asyncio.Event()
        srv._recovery_chats = {cid: asyncio.create_task(back.wait())}
        await srv._surface_notices()
        assert srv.db.get_chat(cid)["archived"] == 1 and pushed == []
        finish(srv, cid, "[SILENT]")
        back.set()
        await srv._recovery_chats[cid]
        await srv._surface_notices()
    asyncio.run(restart())
    assert srv.db.get_chat(cid)["archived"] == 1 and pushed == []


def test_a_notice_left_unanswered_is_shown(world):
    # Every account out: the turn ends with neither turn.done nor turn.error.
    srv, conn, calls = spy(world["srv"], world["calls"]), world["conn"], world["calls"]
    srv.notify = lambda kind, chat: asyncio.sleep(0)
    cid = hidden_chat(srv, calls, conn)
    srv.db.append_event(cid, "message.user", {"text": "notice", "quiet": True})
    srv.db.append_event(cid, "pool.exhausted", {})
    asyncio.run(srv._surface_notices())
    assert srv.db.get_chat(cid)["archived"] == 0


def test_queue_config_prefers_ustabasi_config_without_leaking_cli_keys(tmp_path, monkeypatch):
    custom_q = tmp_path / "custom_queue"
    state_q = tmp_path / "default_state"
    cli_repo = tmp_path / "cli_repo"
    for d in (custom_q, state_q, cli_repo / "bin"):
        d.mkdir(parents=True)
    # A real queue folder has ustabasi.db right beside its config.json while STATE_DIR differs.
    sqlite3.connect(custom_q / "ustabasi.db").close()
    (custom_q / "config.json").write_text(json.dumps({"chat_first_minutes": 12, "slots": 3}))
    (state_q / "config.json").write_text(json.dumps({"owner_language": "fr", "slots": 9}))
    (cli_repo / "config.json").write_text(json.dumps({
        "owner_language": "de", "chat_first_minutes": 99, "slots": 7,
    }))

    monkeypatch.setattr(u, "STATE_DIR", state_q)
    monkeypatch.setattr(u, "CLI", cli_repo / "bin" / "ustabasi")
    monkeypatch.setenv("USTABASI_CONFIG", str(custom_q / "config.json"))
    assert u._queue_config() == {"chat_first_minutes": 12, "slots": 3}
    assert u.chat_first_minutes() == 12.0
    assert u.owner_language() == ""

    # When USTABASI_CONFIG is unset, STATE_DIR/config.json wins whole over CLI's config.json.
    monkeypatch.delenv("USTABASI_CONFIG", raising=False)
    assert u._queue_config() == {"owner_language": "fr", "slots": 9}
    assert u.chat_first_minutes() == float(u.CHAT_FIRST_MINUTES)
