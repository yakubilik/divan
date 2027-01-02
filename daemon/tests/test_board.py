"""The company board (`board.*`): one check per thing it promises.

    python -m pytest -q tests/test_board.py

Short numbers said out loud (DIV-12), the board as one answer that can also say
"nothing changed", an item opened with its description, the agent's face, its
question and its history, the rights rule asked of every request, answering the
agent, the reads that keep it current, the migration of a live database, and
the protocol document. Production requests are `test_board_requests.py`.

The queue is a SQLite file and a stub CLI (`board_world.py`), as in
`scripts/test_divan.py`; nothing here talks to the network or starts a model.
"""
from __future__ import annotations

import asyncio
import logging
import re
import sqlite3
import time
from pathlib import Path

from board_world import ADMIN, OLD_TABLES, person, run, world  # noqa: F401

from divan import divan as divanmod
from divan.db import DB

ROOT = Path(__file__).resolve().parents[2]
RID = "20261206-101500-a1b2c3"


def old_database(path: Path, cards_per_project: dict[str, int]) -> list[tuple]:
    """A database as the previous daemon left it: the old projects and cards
    tables, the rest of today's schema, products with their engineering
    branch, and cards spread over every column. Each card's `created_at` runs
    against the order it sits in, so "oldest first" is not "top first".
    Answers every card as (id, project, column, position, created_at)."""
    conn = sqlite3.connect(path)
    conn.executescript(OLD_TABLES)
    conn.executescript(divanmod.SCHEMA)        # the tables that did not change
    out, n = [], 0
    for i, (slug, count) in enumerate(cards_per_project.items()):
        pid, bid = f"p{i}", f"b{i}"
        conn.execute("INSERT INTO projects (id,name,slug,created_at,updated_at)"
                     " VALUES (?,?,?,?,?)", (pid, slug.title(), slug, 10.0 + i, 10.0 + i))
        conn.execute("INSERT INTO branches (id,project_id,kind,name,created_at)"
                     " VALUES (?,?,'engineering','Engineering',1.0)", (bid, pid))
        positions = {c: 0 for c in divanmod.COLUMNS}
        for k in range(count):
            n += 1
            column = divanmod.COLUMNS[k % len(divanmod.COLUMNS)]
            at = 1000.0 - n                    # written later, but older
            row = (f"c{n:03d}", pid, bid, column, positions[column], f"card {n}", at)
            conn.execute("INSERT INTO cards (id,project_id,branch_id,column,position,title,"
                         "created_at,updated_at,moved_at) VALUES (?,?,?,?,?,?,?,?,?)",
                         (*row, at, at))
            positions[column] += 1
            out.append((row[0], pid, column, row[4], at))
    conn.commit()
    conn.close()
    return out


# ── 1 ────────────────────────────────────────────────────────────────────────

def test_every_card_has_a_short_number_within_its_product(world, tmp_path):
    # Cards that were already there are numbered oldest first, product by
    # product, by the migration.
    path = tmp_path / "older.sqlite"
    cards = old_database(path, {"divan": 3, "grikoc": 2})
    old = DB(path).divan
    for pid in ("p0", "p1"):
        mine = sorted((c for c in cards if c[1] == pid), key=lambda c: c[4])
        assert [old.get_card(c[0])["seq"] for c in mine] == list(range(1, len(mine) + 1))
    assert [p["key"] for p in old.list_projects()] == ["DIV", "GRI"]

    async def main():
        board = world.board
        divan = board.create_project("Divan", repos=[str(world.root / "divan")])
        grikoc = board.create_project("Grikoc", repos=[str(world.root / "grikoc")])
        # The same three letters again get a digit: a number names one card.
        assert (divan["key"], grikoc["key"], board.create_project("Divanhane")["key"]) \
            == ("DIV", "GRI", "DIV2")
        one = (await world.call("board.item.create",
                                {"project_id": divan["id"], "title": "one"}))["item"]
        two = (await world.call("board.item.create",
                                {"project_id": divan["id"], "title": "two"}))["item"]
        await world.call("board.item.create", {"project_id": grikoc["id"], "title": "first"})
        snap = await world.call("board.snapshot")
        refs = {i["title"]: i["ref"] for i in snap["items"]}
        assert (refs["one"], refs["two"], refs["first"]) == ("DIV-1", "DIV-2", "GRI-1")
        # A number is never given twice, even once its card is gone.
        board.delete_card(two["id"])
        three = (await world.call("board.item.create",
                                  {"project_id": divan["id"], "title": "three"}))["item"]
        assert (one["ref"], three["ref"]) == ("DIV-1", "DIV-3")

    run(main())


# ── 2 ────────────────────────────────────────────────────────────────────────

def test_the_snapshot_is_the_whole_board_or_nothing_changed(world):
    async def main():
        board = world.board
        divan = board.create_project("Divan", repos=[str(world.root / "divan")])
        world.ticket(1, "Merge it", str(world.root / "divan"), "blocked",
                     escalation="Shall I merge it by hand?")
        await world.call("board.snapshot")                      # the mirror files it: DIV-1
        mine = (await world.call("board.item.create", {
            "project_id": divan["id"], "title": "Pick the domain",
            "assignee": {"kind": "person", "key": "bedirhan"},
            "priority": "high", "labels": ["identity"]}))["item"]
        world.request("mira", RID, "divan", title="Dark mode")
        snap = await world.call("board.snapshot")             # the daemon's own caller
        assert snap["home"] == world.srv.cfg.host_name
        assert snap["you"] == {"key": "yakup", "name": "Yakup", "admin": True}
        assert snap["admin"] == {"key": "yakup", "name": "Yakup"}
        assert [p["key"] for p in snap["people"]][:4] == ["yakup", "bedirhan", "mira", "deniz"]
        assert {"id": divan["id"], "key": "DIV", "name": "Divan", "slug": "divan", "summary": "",
                "kind": "", "sort": 0, "stage": "", "started_at": None, "hidden": False,
                "repos": ["divan"]} in snap["projects"]
        items = {i["title"]: i for i in snap["items"]}
        agent, person_item, request = items["Merge it"], items["Pick the domain"], items["Dark mode"]
        assert {k: agent[k] for k in ("ref", "column", "position", "priority", "labels",
                                      "assignee", "status", "asking", "waiting_approval")} == {
            "ref": "DIV-1", "column": "in_progress", "position": 0, "priority": "none",
            "labels": [], "assignee": {"kind": "agent"}, "status": "asking", "asking": True,
            "waiting_approval": False}
        assert {k: person_item[k] for k in ("ref", "column", "priority", "labels", "assignee",
                                            "status", "asking")} == {
            "ref": mine["ref"], "column": "ice_box", "priority": "high", "labels": ["identity"],
            "assignee": {"kind": "person", "key": "bedirhan", "name": "bedirhan"},
            "status": None, "asking": False}
        assert (request["waiting_approval"], request["assignee"]) == (True, None)
        # Asked again with the revision it holds, and nothing has changed.
        assert await world.call("board.snapshot", {"since": snap["rev"]}) == {
            "rev": snap["rev"], "same": True}
        await world.call("board.comment", {"item_id": mine["id"], "text": "on it"})
        again = await world.call("board.snapshot", {"since": snap["rev"]})
        assert again["rev"] != snap["rev"] and len(again["items"]) == 3

    run(main())


# ── 3 ────────────────────────────────────────────────────────────────────────

def test_an_item_opens_with_its_faces_question_request_and_history(world):
    world.srv._board_clock = lambda: 0.0          # the mirror runs on the first read only

    async def main():
        board = world.board
        divan = board.create_project("Divan", repos=[str(world.root / "divan")])
        now = time.time()
        world.ticket(1, "Merge it", str(world.root / "divan"), "blocked",
                     escalation="Shall I merge it by hand?",
                     goal="Merge the branch onto main. Keep both changes.")
        world.event(1, now - 80, "start", "worker round 1 pid 7 model opus account main")
        world.event(1, now - 60, "blocked", "could not merge")
        snap = await world.call("board.snapshot")
        item = next(i for i in snap["items"] if i["title"] == "Merge it")
        await world.call("board.item.update", {"item_id": item["id"], "priority": "urgent"})
        await world.call("board.comment", {"item_id": item["id"], "text": "Looks right."})
        await world.call("board.answer", {"item_id": item["id"], "text": "Yes"})
        got = await world.call("board.item.get", {"item_id": item["id"]})
        assert got["summary"] == "Merge the branch onto main. Keep both changes."
        assert got["agent"] == {"goal": "Merge the branch onto main. Keep both changes.",
                                "done_criteria": ["it works"]}
        assert got["question"]["text"] == "Shall I merge it by hand?"
        assert got["request"] is None
        kinds = [e["kind"] for e in got["activity"]]
        assert kinds == ["step", "created", "priority", "comment", "answer"], kinds
        assert [e["at"] for e in got["activity"]] == sorted(e["at"] for e in got["activity"])
        assert got["activity"][0]["data"]["stage"] == "worker"
        assert got["activity"][2]["data"] == {"from": "none", "to": "urgent"}
        assert got["activity"][3]["who"] == "yakup"

        # A request: its block for the admin and the person who sent it, and
        # nobody else reads the item at all.
        card = world.request("mira", RID, "divan", title="Dark mode", why="Teachers at night.")
        for actor in (ADMIN, person("mira")):
            block = (await world.call("board.item.get", {"item_id": card["id"]}, actor))["request"]
            assert (block["person"], block["what_and_why"], block["state"]) == (
                "mira", "Teachers at night.", "new")
        assert (await world.call("board.item.get", {"item_id": card["id"]},
                                 person("deniz")))["error"] == "not_allowed"
        mine = (await world.call("board.item.create", {"project_id": divan["id"],
                                                       "title": "A person's"}))["item"]
        got = await world.call("board.item.get", {"item_id": mine["id"]})
        assert (got["agent"], got["question"], got["request"]) == (None, None, None)

    run(main())


# ── 4 ────────────────────────────────────────────────────────────────────────

def test_rights_every_request_as_admin_assignee_creator_and_another(world):
    """Four people, four kinds of item, every `board.*` request. Expected
    answers are written out by hand from the rule in the ticket, not computed
    with `divan.may`, so the two have to agree."""
    async def main():
        board = world.board
        divan = board.create_project("Divan", repos=[str(world.root / "divan")])
        world.ticket(1, "Agent work", str(world.root / "divan"), "blocked", escalation="Which?")
        await world.call("board.snapshot")
        items = {
            # a person's, written down by mira for bedirhan
            "assigned": board.create_card(divan["id"], "assigned", created_by="mira",
                                          assignee="bedirhan", executor="human"),
            # a person's, written down by mira for nobody yet
            "unassigned": board.create_card(divan["id"], "unassigned", created_by="mira",
                                            executor="human"),
            "agent": board.card_by_ustabasi(1),
            # the agent's, written down by mira: still the admin's to move
            "agent_by_creator": board.create_card(divan["id"], "for the agent",
                                                  created_by="mira", executor="coding_agent"),
            # mira's own production request
            "request": world.request("mira", RID, "divan"),
        }
        people = {"admin": ADMIN, "assignee": person("bedirhan"), "creator": person("mira"),
                  "other": person("deniz")}
        everyone = set(people)
        readers = {"assigned": everyone, "unassigned": everyone, "agent": everyone,
                   "agent_by_creator": everyone, "request": {"admin", "creator"}}
        editors = {"assigned": {"admin", "assignee"}, "unassigned": {"admin", "creator"},
                   "agent": {"admin"}, "agent_by_creator": {"admin"}, "request": {"admin"}}
        expected = {
            "board.item.get": readers, "board.comment": readers,
            "board.item.update": editors, "board.item.move": editors,
            "board.answer": {k: {"admin"} for k in items},
            "board.request.decide": {k: {"admin"} for k in items},
        }
        data = {
            "board.item.get": lambda c: {},
            "board.comment": lambda c: {"text": "a word"},
            "board.item.update": lambda c: {"priority": "low"},
            "board.item.move": lambda c: {"column": c["column"]},
            "board.answer": lambda c: {"text": "yes"},
            "board.request.decide": lambda c: {"decision": "reject", "note": "not now"},
        }
        wrong = []
        for typ, allowed in expected.items():
            for name, card in items.items():
                for who, actor in people.items():
                    got = await world.call(typ, {"item_id": card["id"], **data[typ](card)}, actor)
                    refused = isinstance(got, dict) and got.get("error") == "not_allowed"
                    if refused == (who in allowed[name]):
                        wrong.append(f"{typ} on {name} as {who}: {got}")
        # Reading the board: a request is not on anybody else's.
        for who, actor in people.items():
            snap = await world.call("board.snapshot", {}, actor)
            seen = {i["id"] for i in snap["items"]}
            for name, card in items.items():
                if (card["id"] in seen) != (who in readers[name]):
                    wrong.append(f"board.snapshot shows {name} to {who}: {card['id'] in seen}")
        # Everyone creates; only the admin's new item lands outside the Backlog.
        for who, actor in people.items():
            for kind in ({"kind": "person"}, {"kind": "agent"}):
                got = await world.call("board.item.create", {
                    "project_id": divan["id"], "title": f"by {who}", "column": "queued",
                    "assignee": kind}, actor)
                column = got.get("item", {}).get("column")
                if column != ("queued" if who == "admin" else "ice_box"):
                    wrong.append(f"board.item.create {kind['kind']} as {who}: {got}")
        assert not wrong, "\n".join(wrong)

    run(main())


# ── 5 ────────────────────────────────────────────────────────────────────────

def test_the_admins_answer_reaches_the_queue_and_the_activity(world):
    async def main():
        world.board.create_project("Divan", repos=[str(world.root / "divan")])
        world.ticket(1, "Merge it", str(world.root / "divan"), "blocked",
                     escalation="Shall I merge it by hand?")
        snap = await world.call("board.snapshot")
        item = snap["items"][0]
        got = await world.call("board.answer", {"item_id": item["id"], "text": "Yes, by hand"})
        assert got["event"]["kind"] == "answer"
        assert world.notes(1) == ["Yes, by hand"]          # the queue's own note
        activity = (await world.call("board.item.get", {"item_id": item["id"]}))["activity"]
        assert [(e["kind"], e["who"], e["data"]) for e in activity if e["kind"] == "answer"] == [
            ("answer", "yakup", {"text": "Yes, by hand"})]
        # The note put the ticket back in the queue: it asks nothing now.
        again = await world.call("board.answer", {"item_id": item["id"], "text": "Again"})
        assert again["error"] == "not_asking"
        assert world.notes(1) == ["Yes, by hand"]

    run(main())


# ── 7 ────────────────────────────────────────────────────────────────────────

def test_the_backlog_holds_a_cards_ticket_until_it_leaves(world, monkeypatch):
    def queue_status():
        conn = sqlite3.connect(world.queue_db)
        status = conn.execute("SELECT status FROM tickets WHERE id=1").fetchone()[0]
        conn.close()
        return status

    async def main():
        world.srv._board_clock = lambda: next(ticks)            # every read mirrors the queue
        ticks = iter(range(0, 10_000, 100))
        world.board.create_project("Divan", repos=[str(world.root / "divan")])
        world.ticket(1, "Agent work", str(world.root / "divan"), "running")
        item = (await world.call("board.snapshot"))["items"][0]

        async def moved(request, id_field, column):
            got = await world.call(request, {id_field: item["id"], "column": column})
            assert got["error"] is None
            seen = (await world.call("board.snapshot"))["items"][0]["column"]
            return queue_status(), seen

        for request, id_field in (("board.item.move", "item_id"), ("divan.card.move", "card_id")):
            assert await moved(request, id_field, "ice_box") == ("held", "ice_box")
            assert await moved(request, id_field, "queued") == ("queued", "queued")
            # Dragged on to go next, or let go straight into In Progress: the
            # ticket waits for a worker, and its card waits where it was put.
            assert await moved(request, id_field, "in_progress") == ("queued", "in_progress")
            assert await moved(request, id_field, "ice_box") == ("held", "ice_box")
            assert await moved(request, id_field, "in_progress") == ("queued", "in_progress")
        # Dragged back out while the hold still waits for the queue: the last drag wins.
        await asyncio.gather(*(world.call("board.item.move", {"item_id": item["id"], "column": c})
                               for c in ("ice_box", "queued")))
        assert queue_status() == "queued"
        # A queue in the middle of a long pass: the move is answered, the hold comes after.
        monkeypatch.setattr(divanmod, "ANSWER_S", 0)
        await world.call("board.item.move", {"item_id": item["id"], "column": "ice_box"})
        assert queue_status() == "queued"
        await asyncio.gather(*divanmod._following)
        assert queue_status() == "held"
        # What is finished is not held: the card moves and the ticket is left alone.
        world.status(1, "done")
        await world.call("board.snapshot")
        assert await moved("board.item.move", "item_id", "ice_box") == ("done", "ice_box")

    run(main())


# ── 7b ───────────────────────────────────────────────────────────────────────

def test_board_reads_keep_it_current_at_a_bounded_cost(world, caplog):
    clock = [1000.0]
    world.srv._board_clock = lambda: clock[0]
    world.srv.golive.clock = lambda: clock[0]
    mirrors, reads = [], []
    real_mirror, real_run = world.srv._mirrored_queue, world.srv.golive._run

    async def counted_mirror(git=True):
        mirrors.append(clock[0])
        return await real_mirror(git)

    async def counted_run(args, timeout):
        reads.append(clock[0])
        return await real_run(args, timeout)

    world.srv._mirrored_queue = counted_mirror
    world.srv.golive._run = counted_run

    async def main():
        world.board.create_project("Divan", repos=[str(world.root / "divan")])
        world.ticket(1, "Agent work", str(world.root / "divan"), "queued")
        column = lambda snap: snap["items"][0]["column"]               # noqa: E731
        assert column(await world.call("board.snapshot")) == "queued"
        world.status(1, "running")                     # a worker picks it up
        clock[0] += 4
        assert column(await world.call("board.snapshot")) == "queued"   # within 5 s
        clock[0] += 1
        assert column(await world.call("board.snapshot")) == "in_progress"
        clock[0] += 10
        await world.call("board.snapshot")
        assert mirrors == [1000.0, 1005.0, 1015.0]
        assert reads == [1000.0, 1015.0]               # at most every 15 s

    with caplog.at_level(logging.WARNING, logger="rac.golive"):
        run(main())
    # No divan-people here: no request cards, one line in the log, and every
    # board read answered all the same.
    said = [r for r in caplog.records if "production requests" in r.getMessage()]
    assert len(said) == 1


# ── 8 ────────────────────────────────────────────────────────────────────────

def test_the_migration_keeps_every_card_where_it_was(tmp_path):
    path = tmp_path / "live-shape.sqlite"
    cards = old_database(path, {"navi": 40, "grikoc": 20, "divan": 16})
    assert len(cards) == 76
    db = DB(path)
    board = db.divan
    after = {c["id"]: c for c in board.cards()}
    assert len(after) == 76
    assert {c[0]: (c[1], c[2], c[3]) for c in cards} == {
        cid: (c["project_id"], c["column"], c["position"]) for cid, c in after.items()}
    # Every one numbered, none twice, and the next card takes the next number.
    for pid, count in (("p0", 40), ("p1", 20), ("p2", 16)):
        assert sorted(c["seq"] for c in after.values() if c["project_id"] == pid) \
            == list(range(1, count + 1))
    assert board.create_card("p2", "new")["ref"] == "DIV-17"
    # …and a second start changes nothing.
    again = DB(path).divan
    assert {c["id"]: (c["column"], c["position"], c["seq"]) for c in again.cards()} == {
        c["id"]: (c["column"], c["position"], c["seq"]) for c in board.cards()}


# ── 9 ────────────────────────────────────────────────────────────────────────

def test_the_protocol_document_describes_every_board_request():
    doc = (ROOT / "docs" / "PROTOCOL.md").read_text()
    server = (ROOT / "daemon" / "divan" / "server.py").read_text()
    requests = ["board." + name.replace("_", ".")
                for name in re.findall(r"async def h_board_(\w+)\(", server)]
    # The pattern read every handler: one name per definition, and some found.
    assert requests and len(requests) == server.count("async def h_board_")
    missing = [r for r in requests if f"`{r}`" not in doc]
    assert not missing, missing
    start = server.index("# ── the company board")
    board_code = server[start:server.index("\n    @staticmethod", start)]
    codes = set(re.findall(r'Err\("(\w+)"', board_code))
    assert {"not_allowed", "not_asking", "no_such_item"} <= codes
    assert not [c for c in codes if f"`{c}`" not in doc]
    fields = set(divanmod.item_view({"id": "x", "project_id": "p", "title": "t",
                                     "column": "ice_box", "position": 0}))
    shape = re.search(r"An item is `\{([^}]*)\}`", doc)
    assert shape and {f.strip() for f in shape.group(1).split(",")} == fields
    assert "`key`" in doc and re.search(r"`divan\.project\.update` \| `\{[^`]*key\?", doc)
