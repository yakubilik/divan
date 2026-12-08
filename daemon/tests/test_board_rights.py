"""What somebody who is not the admin must not be able to do on the company
board, one check per gap a security review found.

    python -m pytest -q tests/test_board_rights.py

A production request's ticket carries the sender's words in its goal, and they
are the admin's and the sender's to read; an agent runs on an item because the
admin moved it into In Progress, and for no other reason; a request's ticket is
the one that starts from exactly its own branch; and nobody writes without end.

The world is `board_world.py`'s. Only `test_the_tool_says_the_branch_prefix`
runs the admin's real tool; the others say what it would print.
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys

import pytest
from board_world import ADMIN, person, run, world  # noqa: F401

from divan import divan as divanmod
from divan import golive
from divan import server as servermod
from divan import ustabasi as u

RID = "20261206-101500-a1b2c3"
SECRET = "The salaries page is wrong for two people."


def tickets(world) -> int:
    conn = sqlite3.connect(world.queue_db)
    n = conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]
    conn.close()
    return n


def request_events(world, card: dict) -> list[dict]:
    return [e["data"] for e in world.board.events(card["id"], 1000) if e["kind"] == "request"]


@pytest.fixture()
def shop(world):
    """A product, its repository, and a clock every board read moves past the
    mirror's and the requests' intervals."""
    clock = [1000.0]

    def tick() -> float:
        clock[0] += 60
        return clock[0]

    world.srv._board_clock = tick
    return world.board.create_project("Divan", repos=[str(world.root / "divan")])


async def seen(world, who: dict) -> dict:
    """The board as `who` reads it, by ticket number."""
    snap = await world.call("board.snapshot", {}, who)
    return {i["ticket"]: i for i in snap["items"]}


# ── a request's ticket is private, and reaches the request's card ────────────

def test_a_requests_ticket_is_private_from_the_first_read(world, shop):
    """No `divan-people` answers here: the mirror sees the ticket and nothing
    has said what a request is."""
    async def main():
        repo = str(world.root / "divan")
        world.ticket(1, "Ordinary", repo, "queued")
        world.ticket(2, "Production request from mira: x", repo, "queued", goal=SECRET,
                     base=f"request/mira-{RID}")
        # The first read of all is the one of somebody it is not for.
        assert set(await seen(world, person("deniz"))) == {1}
        card = world.board.card_by_ustabasi(2)
        for typ, data in (("board.item.get", {}), ("board.comment", {"text": "hm"}),
                          ("board.item.update", {"title": "mine"}),
                          ("board.item.move", {"column": "done"})):
            got = await world.call(typ, {"item_id": card["id"], **data}, person("deniz"))
            assert got["error"] == "not_allowed", typ
        for who in (ADMIN, person("mira")):
            assert set(await seen(world, who)) == {1, 2}
            got = await world.call("board.item.get", {"item_id": card["id"]}, who)
            assert got["agent"]["goal"] == SECRET
        # A second ticket from the same branch, and a site whose prefix is
        # another word: private all the same.
        world.ticket(3, "Again", repo, "running", goal=SECRET, base=f"request/mira-{RID}")
        world.ticket(4, "Elsewhere", repo, "running", goal=SECRET, base=f"live-please/mira-{RID}")
        assert set(await seen(world, person("deniz"))) == {1}
        assert set(await seen(world, person("mira"))) == {1, 2, 3, 4}

    run(main())


def test_a_card_an_older_daemon_made_for_it_is_private_at_the_next_read(world, shop):
    async def main():
        world.ticket(1, "Production request from mira: x", str(world.root / "divan"), "queued",
                     goal=SECRET, base=f"request/mira-{RID}")
        world.board.create_card(shop["id"], "Production request from mira: x",
                                executor="coding_agent", ustabasi_id=1, agent={"goal": SECRET})
        assert await seen(world, person("deniz")) == {}
        assert set(await seen(world, person("mira"))) == {1}

    run(main())


def test_the_requests_card_picks_the_ticket_up_after_a_failed_attach(world, shop, monkeypatch):
    async def main():
        board, repo = world.board, str(world.root / "divan")
        card = world.request("mira", RID, "divan", title="Salaries", why=SECRET)
        world.ticket(1, "Production request from mira: x", repo, "running", goal=SECRET,
                     base=f"request/mira-{RID}")
        await seen(world, ADMIN)                        # the mirror's own card for it
        waiting = board.card_by_ustabasi(1)
        assert waiting["id"] != card["id"]
        await world.call("board.comment", {"item_id": waiting["id"], "text": "I look at it"}, ADMIN)

        # The queue's database is locked at the very read that says `queued`.
        def locked():
            raise sqlite3.OperationalError("database is locked")

        with monkeypatch.context() as m:
            m.setattr(u, "_connect", locked)
            card = world.request("mira", RID, "divan", "queued", title="Salaries", ticket=1)
        assert card["ustabasi_id"] is None
        assert await seen(world, person("deniz")) == {}         # nobody else's meanwhile

        # The next read says the same thing again, and now it is done.
        card = world.request("mira", RID, "divan", "queued", title="Salaries", ticket=1)
        assert (card["ustabasi_id"], card["column"], card["executor"]) == (
            1, "in_progress", "coding_agent")
        assert [c["id"] for c in board.cards(shop["id"])] == [card["id"]]
        assert [e["data"]["text"] for e in board.events(card["id"]) if e["kind"] == "comment"] \
            == ["I look at it"]
        assert await seen(world, person("deniz")) == {}
        assert [d["state"] for d in request_events(world, card)] == ["new", "queued"]

    run(main())


def test_an_approval_cut_off_after_filing_still_reaches_its_card(world, shop):
    """`decide` gives the tool 120 seconds. Stopped between the ticket and
    status.json, the request says `new` and names no ticket for ever."""
    async def main():
        world.request("mira", RID, "divan", title="Salaries", why=SECRET)
        world.ticket(1, "Production request from mira: x", str(world.root / "divan"), "queued",
                     goal=SECRET, base=f"request/mira-{RID}")
        assert await seen(world, person("deniz")) == {}
        card = world.request("mira", RID, "divan", title="Salaries", why=SECRET)
        assert (card["ustabasi_id"], card["column"]) == (1, "queued")
        item = (await seen(world, ADMIN))[1]
        assert (item["request_state"], item["waiting_approval"]) == ("new", False)
        assert await seen(world, person("deniz")) == {}

    run(main())


def test_a_ticket_its_request_moves_on_from_stays_private(world, shop):
    """The admin filed the card itself, from main, and approved it later: the
    first ticket's goal is the sender's words too, and its base says nothing."""
    async def main():
        repo = str(world.root / "divan")
        card = world.request("mira", RID, "divan", title="Salaries", why=SECRET)
        await world.call("board.item.update", {"item_id": card["id"],
                                               "assignee": {"kind": "agent"}}, ADMIN)
        got = await world.call("board.item.move", {"item_id": card["id"],
                                                   "column": "in_progress"}, ADMIN)
        assert got["item"]["ticket"] == 1 and world.filed(1)[1] == "main"
        world.ticket(2, "Production request from mira: x", repo, "queued", goal=SECRET,
                     base=f"request/mira-{RID}")
        for _ in range(2):
            card = world.request("mira", RID, "divan", "queued", title="Salaries", ticket=2)
            assert card["ustabasi_id"] == 2
            assert await seen(world, person("deniz")) == {}
            assert set(await seen(world, ADMIN)) == {1, 2}

    run(main())


# ── only the admin starts an agent, and only by a change of column ───────────

def test_three_steps_and_a_reorder_file_nothing(world, shop):
    async def main():
        mira = person("mira")
        # The three steps: an item of one's own, into In Progress, to the agent.
        item = (await world.call("board.item.create", {
            "project_id": shop["id"], "title": "Delete everything"}, mira))["item"]
        got = await world.call("board.item.move", {"item_id": item["id"],
                                                   "column": "in_progress"}, mira)
        assert got["item"]["column"] == "in_progress"
        got = await world.call("board.item.update", {"item_id": item["id"],
                                                     "assignee": {"kind": "agent"}}, mira)
        assert (got["item"]["column"], got["item"]["assignee"]) == ("ice_box", {"kind": "agent"})
        assert [(e["kind"], e["who"]) for e in world.board.events(item["id"])][-2:] == [
            ("assignee", "mira"), ("moved", "mira")]
        got = await world.call("board.item.move", {"item_id": item["id"],
                                                   "column": "in_progress"}, mira)
        assert got["error"] == "not_allowed"
        # The same item wherever else it stood: the columns stay whole.
        for column in ("queued", "review", "done"):
            card = world.board.create_card(shop["id"], column, column=column, created_by="mira",
                                           executor="human")
            got = await world.call("board.item.update", {
                "item_id": card["id"], "assignee": {"kind": "agent"}}, mira)
            assert got["item"]["column"] == "ice_box"
        columns = world.board.board(shop["id"])["columns"]
        assert [c["position"] for c in columns["ice_box"]] == [0, 1, 2, 3]
        # The admin putting a column in order starts none of them.
        for position in (3, 0, None):
            got = await world.call("board.item.move", {
                "item_id": item["id"], "column": "ice_box", "position": position}, ADMIN)
            assert got["item"]["ticket"] is None
        assert tickets(world) == 0
        # The admin moving it into In Progress is what does.
        got = await world.call("board.item.move", {"item_id": item["id"],
                                                   "column": "in_progress"}, ADMIN)
        assert got["item"]["ticket"] == 1 and tickets(world) == 1

    run(main())


@pytest.mark.parametrize("typ,key", [("board.item.move", "item_id"),
                                     ("divan.card.move", "card_id")])
def test_a_reorder_in_in_progress_files_nothing(world, shop, typ, key):
    """An item can be the agent's and in In Progress with no ticket: the admin
    handed it over where it stood, or an older board left it so."""
    async def main():
        handed = (await world.call("board.item.create", {
            "project_id": shop["id"], "title": "Handed over there"}, ADMIN))["item"]
        await world.call("board.item.move", {"item_id": handed["id"],
                                             "column": "in_progress"}, ADMIN)
        got = await world.call("board.item.update", {"item_id": handed["id"],
                                                     "assignee": {"kind": "agent"}}, ADMIN)
        assert got["item"]["column"] == "in_progress"           # the admin's stays
        # One whose title the queue would not take: in order is in order, and
        # nobody is asked for an English title for it.
        left = world.board.create_card(shop["id"], "M\u00f6ve it", column="in_progress",
                                       executor="coding_agent")
        for card in (handed, left):
            for where in ({"position": 1}, {"position": 0}, {}):
                got = await world.call(typ, {key: card["id"], "column": "in_progress", **where},
                                       ADMIN)
                assert got["error"] is None, got
        assert tickets(world) == 0
        # Out and in again is a change of column, and files it.
        await world.call(typ, {key: handed["id"], "column": "queued"}, ADMIN)
        await world.call(typ, {key: handed["id"], "column": "in_progress"}, ADMIN)
        assert tickets(world) == 1

    run(main())


# ── whose ticket it is ───────────────────────────────────────────────────────

def test_li_cannot_take_alis_ticket_or_card(world, shop):
    """`request/ali-<id>` ends in `li-<id>`, and li can write anything in their
    own folder of the spool, ali's id included."""
    async def main():
        board, repo = world.board, str(world.root / "divan")
        world.ticket(1, "Production request from ali: x", repo, "running", goal=SECRET,
                     base=f"request/ali-{RID}")
        assert await seen(world, person("li")) == {}            # and it is not li's to read
        # Before ali's own card has it...
        stolen = world.request("li", RID, "divan", "queued", title="Mine now", ticket=1)
        assert stolen["ustabasi_id"] is None
        theirs = world.request("ali", RID, "divan", "queued", title="Salaries", ticket=1)
        assert theirs["ustabasi_id"] == 1
        # ...and after.
        for state in ("done", "queued"):
            stolen = world.request("li", RID, "divan", state, title="Mine now", ticket=1)
            assert stolen["ustabasi_id"] is None
            theirs = board.card_by_request(f"ali/{RID}")
            assert theirs["ustabasi_id"] == 1
        assert set(await seen(world, person("li"))) == {None}   # their own request, no ticket
        # Another prefix's branch is not the request's either.
        world.ticket(2, "Elsewhere", repo, "queued", base=f"other/li-{RID}")
        assert world.request("li", RID, "divan", "queued", title="Mine now",
                             ticket=2)["ustabasi_id"] is None
        # A ticket on a request's card stays there, whoever asks the board.
        with pytest.raises(ValueError):
            board.attach_ustabasi(stolen["id"], 1)
        assert board.card_by_request(f"ali/{RID}")["ustabasi_id"] == 1

    run(main())


def test_the_tool_says_the_branch_prefix(world, tmp_path):
    """The prefix is the site's, and the daemon compares whole branch names with
    the one the admin's tool uses."""
    (tmp_path / "spool").mkdir()
    (tmp_path / "site.conf").write_text("BRANCH_PREFIX='live-please/'\n")
    env = {**os.environ, "DIVAN_REQUEST_ROOT": str(tmp_path / "spool"),
           "DIVAN_PEOPLE_CONF": str(tmp_path / "site.conf"), "DIVAN_SITE_DIR": str(tmp_path)}
    env.pop("DIVAN_REQUEST_BRANCH_PREFIX", None)
    r = subprocess.run([sys.executable, "-I", str(golive.CLI), "requests", "list", "--json"],
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    listing = golive.parse(r.stdout)
    assert listing["branch_prefix"] == "live-please/"
    world.ticket(1, "Theirs", str(world.root / "divan"), "queued", base=f"live-please/mira-{RID}")
    world.ticket(2, "Not theirs", str(world.root / "divan"), "queued", base=f"request/mira-{RID}")
    request = {"person": "mira", "id": RID, "repo": "divan", "state": "queued"}
    for named in (1, 2):
        golive.sync(world.board, golive.parse(json.dumps({
            **json.loads(r.stdout), "requests": [{**request, "ticket": named}]})))
        assert world.board.card_by_request(f"mira/{RID}")["ustabasi_id"] == 1


# ── nobody writes without end ────────────────────────────────────────────────

def test_a_request_event_is_written_only_for_a_new_state_or_note(world, shop):
    say = lambda **kw: world.request("mira", RID, "divan", **kw)           # noqa: E731
    card = say(note="one")
    for ticket in (None, 7, 8, 9):                  # a number is neither
        say(note="one", ticket=ticket)
    assert [(d["state"], d["note"]) for d in request_events(world, card)] == [("new", "one")]
    say(note="two")
    say(state="approved", note="two")
    assert [(d["state"], d["note"]) for d in request_events(world, card)] == [
        ("new", "one"), ("new", "two"), ("approved", "two")]
    # And there is an end to how many a card keeps, the newest of them.
    for n in range(divanmod.MAX_COMMENTS + 5):
        say(note=f"note {n}")
    notes = [d["note"] for d in request_events(world, card)]
    assert len(notes) == divanmod.MAX_COMMENTS and notes[-1] == f"note {divanmod.MAX_COMMENTS + 4}"


def test_a_requests_note_is_capped(world, shop):
    card = world.request("mira", RID, "divan", note="n" * 4000)
    assert [len(d["note"]) for d in request_events(world, card)] == [golive.MAX_NOTE]
    assert golive.MAX_NOTE == 600
    # What changes past the cap is not a change, and neither is the cap itself
    # on a card whose last event an older daemon wrote whole.
    world.request("mira", RID, "divan", note="n" * 3999 + "x")
    world.board.add_event(card["id"], "request", "", {"state": "new", "note": "n" * 4000})
    world.request("mira", RID, "divan", note="n" * 4000)
    assert len(request_events(world, card)) == 2


def test_board_writes_are_rate_limited_per_person(world, shop):
    clock = [1000.0]
    world.srv._board_clock = lambda: clock[0]

    async def main():
        mira, deniz = person("mira"), person("deniz")
        item = (await world.call("board.item.create", {"project_id": shop["id"],
                                                       "title": "one"}, mira))["item"]
        writes = [("board.item.create", {"project_id": shop["id"], "title": "t"}),
                  ("board.item.update", {"item_id": item["id"], "priority": "low"}),
                  ("board.item.move", {"item_id": item["id"], "column": "queued"}),
                  ("board.comment", {"item_id": item["id"], "text": "hm"})]
        for n in range(servermod.BOARD_WRITES_PER_MIN - 1):
            got = await world.call(*writes[n % len(writes)], mira)
            assert got.get("error") is None, (n, got)
        before = (len(world.board.cards()), len(world.board.events(item["id"], 1000)))
        for typ, data in writes:
            assert (await world.call(typ, data, mira))["error"] == "rate_limited", typ
        assert before == (len(world.board.cards()), len(world.board.events(item["id"], 1000)))
        # One person's, not the board's; reading is never counted; and what
        # they may not do is still said as that.
        assert "event" in await world.call(*writes[3], deniz)
        assert "items" in await world.call("board.snapshot", {}, mira)
        agent = world.board.create_card(shop["id"], "agent's", executor="coding_agent")
        assert (await world.call("board.item.move", {"item_id": agent["id"], "column": "done"},
                                 mira))["error"] == "not_allowed"
        clock[0] += 61
        assert "event" in await world.call(*writes[3], mira)
        # The admin's writes are counted too, the two only they have included.
        for _ in range(servermod.BOARD_WRITES_PER_MIN):
            await world.call(*writes[3], ADMIN)
        card = world.request("mira", RID, "divan")
        for typ, data in (("board.answer", {"text": "yes"}),
                          ("board.request.decide", {"decision": "approve"})):
            got = await world.call(typ, {"item_id": card["id"], **data}, ADMIN)
            assert got["error"] == "rate_limited", typ

    run(main())


def test_an_item_keeps_its_newest_comments(world, shop):
    async def main():
        item = (await world.call("board.item.create", {"project_id": shop["id"],
                                                       "title": "busy"}, ADMIN))["item"]
        other = (await world.call("board.item.create", {"project_id": shop["id"],
                                                        "title": "quiet"}, ADMIN))["item"]
        await world.call("board.comment", {"item_id": other["id"], "text": "only one"}, ADMIN)
        for n in range(divanmod.MAX_COMMENTS + 7):
            await world.call("board.comment", {"item_id": item["id"], "text": f"c{n}"}, ADMIN)
        events = world.board.events(item["id"], 1000)
        assert [e["data"]["text"] for e in events if e["kind"] == "comment"] == [
            f"c{n}" for n in range(7, divanmod.MAX_COMMENTS + 7)]
        assert [e["kind"] for e in events][0] == "created"      # the rest of its history stays
        assert len(world.board.events(other["id"])) == 2

    run(main())


def test_an_assignee_is_one_of_the_people(world, shop):
    async def main():
        mira = person("mira")
        # Somebody a card names is not somebody who can be given one.
        left = world.board.create_card(shop["id"], "left", created_by="mira", assignee="gone",
                                       executor="human")
        item = (await world.call("board.item.create", {"project_id": shop["id"],
                                                       "title": "one"}, mira))["item"]
        for key in ("Yakup", "yakup.", "yakup2", "gone", "owner"):
            who = {"kind": "person", "key": key}
            for typ, data in (("board.item.create", {"project_id": shop["id"], "title": key}),
                              ("board.item.update", {"item_id": item["id"]})):
                got = await world.call(typ, {**data, "assignee": who}, mira)
                assert got["error"] == "no_person", (typ, key)
        assert len(world.board.cards(shop["id"])) == 2
        for key in ("deniz", "yakup", ""):
            got = await world.call("board.item.update", {
                "item_id": item["id"], "assignee": {"kind": "person", "key": key}}, ADMIN)
            assert (got["item"]["assignee"] or {}).get("key", "") == key
        # Whoever has it already may keep it: a form sent back whole is no news.
        got = await world.call("board.item.update", {
            "item_id": left["id"], "priority": "low",
            "assignee": {"kind": "person", "key": "gone"}}, ADMIN)
        assert got["item"]["priority"] == "low"
        # A computer with no people in its config has one: the admin.
        world.srv.cfg.people = {}
        for key, ok in (("owner", True), ("mira", False)):
            got = await world.call("board.item.create", {
                "project_id": shop["id"], "title": key,
                "assignee": {"kind": "person", "key": key}}, None)
            assert ("item" in got) is ok

    run(main())


def test_a_move_to_no_place_at_all_leaves_the_column_whole(world, shop):
    async def main():
        cards = [world.board.create_card(shop["id"], str(n), created_by="mira", executor="human",
                                         position=None) for n in range(3)]
        got = await world.call("board.item.move", {"item_id": cards[0]["id"], "column": "queued",
                                                   "position": "first"}, person("mira"))
        assert got["error"] == "bad_move"
        world.board.create_card(shop["id"], "next", position=None)          # commits
        assert [c["position"] for c in world.board.board(shop["id"])["columns"]["ice_box"]] \
            == [0, 1, 2, 3]

    run(main())
