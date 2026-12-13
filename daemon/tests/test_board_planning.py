"""Planning on the company board: kinds of card, epics, subtasks, sprints, the
backlog's order and meetings, through the `board.*` requests.

    python -m pytest -q tests/test_board_planning.py
"""
from __future__ import annotations

import sqlite3

from board_world import ADMIN, OLD_TABLES, person, run, world  # noqa: F401

from divan import divan as divanmod
from divan.db import DB


def test_kinds_hang_on_what_they_may(world):
    async def main():
        p = world.board.create_project("Divan", repos=[str(world.root / "divan")])["id"]
        new = lambda **kw: world.call("board.item.create", {"project_id": p, **kw}, ADMIN)  # noqa: E731
        epic = (await new(title="Board planning", kind="epic"))["item"]
        story = (await new(title="Tabs", kind="story", epic_id=epic["id"]))["item"]
        assert story["kind"] == "story" and story["epic_id"] == epic["id"]
        # A subtask needs its card, and only a subtask has one.
        assert (await new(title="x", kind="subtask"))["error"] == "bad_card"
        assert (await new(title="x", parent_id=story["id"]))["error"] == "bad_card"
        sub = (await new(title="Peek", kind="subtask", parent_id=story["id"]))["item"]
        # An epic hangs on nothing, a card hangs on no other product's epic,
        # and an epic with cards in it stays one.
        upd = lambda i, **kw: world.call("board.item.update", {"item_id": i, **kw}, ADMIN)  # noqa: E731
        assert (await upd(epic["id"], epic_id=story["id"]))["error"] == "bad_card"
        assert (await upd(sub["id"], parent_id=epic["id"]))["error"] == "bad_card"
        assert (await upd(epic["id"], kind="task"))["error"] == "bad_card"
        g = world.board.create_project("Grikoc", repos=[str(world.root / "grikoc")])["id"]
        other = (await world.call("board.item.create", {"project_id": g, "title": "e", "kind": "epic"},
                                  ADMIN))["item"]
        assert (await upd(story["id"], epic_id=other["id"]))["error"] == "bad_card"
        # Freed from its card, a subtask is a task again, and both are history.
        got = (await upd(sub["id"], kind="task", parent_id=""))["item"]
        assert got["kind"] == "task" and got["parent_id"] == ""
        kinds = [e["kind"] for e in world.board.events(sub["id"])]
        assert kinds[-2:] == ["kind", "parent"]
        snap = await world.call("board.snapshot", {}, ADMIN)
        shown = {i["id"]: i for i in snap["items"]}
        assert shown[epic["id"]]["progress"] == {"done": 0, "total": 1}
        # A card the queue mirror makes is a task in the backlog.
        world.ticket(1, "Agent work", str(world.root / "divan"), "queued")
        world.srv._board_mirrored_at = None
        snap = await world.call("board.snapshot", {}, ADMIN)
        agent = next(i for i in snap["items"] if i["ticket"] == 1)
        assert (agent["kind"], agent["sprint_id"]) == ("task", "")

    run(main())


def test_a_sprint_from_planned_to_closed(world):
    async def main():
        p = world.board.create_project("Divan", repos=[str(world.root / "divan")])["id"]
        mk = lambda t: world.board.create_card(p, t, executor="human")  # noqa: E731
        a, b, c = mk("a"), mk("b"), mk("c")
        s15 = (await world.call("board.sprint.create", {"project_id": p, "goal": "Plan"}, ADMIN))["sprint"]
        s16 = (await world.call("board.sprint.create", {"project_id": p}, ADMIN))["sprint"]
        assert (s15["name"], s16["name"]) == ("Sprint 1", "Sprint 2")
        assert s16["start_at"] == s15["end_at"]
        # The backlog's drag: into the sprint, in front of one already there.
        for card, before in ((a, None), (b, None), (c, a["id"])):
            got = await world.call("board.item.plan", {"item_id": card["id"], "sprint_id": s15["id"],
                                                       "before": before}, ADMIN)
            assert got["item"]["sprint_id"] == s15["id"]
        snap = await world.call("board.snapshot", {}, ADMIN)
        planned = sorted((i for i in snap["items"] if i["sprint_id"] == s15["id"]),
                         key=lambda i: divanmod.plan_order(i["rank"], i["created_at"]))
        assert [i["title"] for i in planned] == ["c", "a", "b"]
        assert (await world.call("board.sprint.start", {"sprint_id": s15["id"]}, ADMIN))["sprint"]["state"] == "active"
        got = await world.call("board.sprint.start", {"sprint_id": s16["id"]}, ADMIN)
        assert got["error"] == "bad_sprint"                  # one active at a time
        world.board.move(a["id"], "done")
        done = (await world.call("board.sprint.complete", {"sprint_id": s15["id"], "to": s16["id"]},
                                 ADMIN))["sprint"]
        assert (done["state"], done["done"], done["carried"], done["total"]) == ("closed", 1, 2, 3)
        assert world.board.get_card(b["id"])["sprint_id"] == s16["id"]
        assert world.board.get_card(a["id"])["sprint_id"] == s15["id"]
        # A closed sprint takes nothing more; deleting a planned one empties it.
        got = await world.call("board.item.plan", {"item_id": b["id"], "sprint_id": s15["id"]}, ADMIN)
        assert got["error"] == "bad_card"
        assert await world.call("board.sprint.delete", {"sprint_id": s16["id"]}, ADMIN) == {}
        assert world.board.get_card(b["id"])["sprint_id"] == ""

    run(main())


def test_rights_on_sprints_and_meetings(world):
    async def main():
        p = world.board.create_project("Divan", repos=[str(world.root / "divan")])["id"]
        mira, deniz = person("mira"), person("deniz")
        got = await world.call("board.sprint.create", {"project_id": p}, mira)
        assert got["error"] == "not_allowed"
        sprint = (await world.call("board.sprint.create", {"project_id": p}, ADMIN))["sprint"]
        for typ in ("board.sprint.update", "board.sprint.start", "board.sprint.delete"):
            assert (await world.call(typ, {"sprint_id": sprint["id"], "goal": "x"}, mira))["error"] == "not_allowed"
        # Anyone writes a meeting down; its writer and the people at it change it.
        m = (await world.call("board.meeting.create", {
            "project_id": p, "title": "Weekly planning", "at": "2026-12-15T10:00",
            "attendees": ["bedirhan"], "sprint_id": sprint["id"]}, mira))["meeting"]
        assert m["created_by"] == "mira" and m["attendees"] == ["bedirhan"]
        assert (await world.call("board.meeting.create", {
            "project_id": p, "title": "x", "attendees": ["nobody"]}, mira))["error"] == "no_person"
        entry = lambda actor, **kw: world.call("board.meeting.entry", {"meeting_id": m["id"], **kw}, actor)  # noqa: E731
        assert (await entry(deniz, list="points", op="add", text="hi"))["error"] == "not_allowed"
        got = await entry(person("bedirhan"), list="points", op="add", text="Roadmap: weeks or months")
        point = got["meeting"]["points"][0]
        got = await entry(mira, list="points", op="update", entry_id=point["id"], done=True, who="yakup")
        assert got["meeting"]["points"][0] | {"id": ""} == {"id": "", "text": "Roadmap: weeks or months",
                                                            "done": True, "who": "yakup"}
        got = await entry(ADMIN, list="decisions", op="add", text="Roadmap opens on months")
        decision = got["meeting"]["decisions"][0]
        made = await world.call("board.meeting.card", {"meeting_id": m["id"], "entry_id": decision["id"]}, mira)
        assert made["item"]["title"] == "Roadmap opens on months" and made["item"]["column"] == "ice_box"
        assert made["meeting"]["decisions"][0]["item_id"] == made["item"]["id"]
        again = await world.call("board.meeting.card", {"meeting_id": m["id"], "entry_id": decision["id"]}, mira)
        assert again["error"] == "bad_meeting"
        snap = await world.call("board.snapshot", {}, deniz)
        assert [x["id"] for x in snap["meetings"]] == [m["id"]]
        assert [s["id"] for s in snap["sprints"]] == [sprint["id"]]
        assert (await world.call("board.meeting.delete", {"meeting_id": m["id"]}, deniz))["error"] == "not_allowed"
        assert await world.call("board.meeting.delete", {"meeting_id": m["id"]}, mira) == {}

    run(main())


def test_people_with_a_door_socket_can_be_handed_an_item(world):
    async def main():
        p = world.board.create_project("Divan", repos=[str(world.root / "divan")])["id"]
        new = {"project_id": p, "title": "t", "assignee": {"kind": "person", "key": "selin"}}
        assert (await world.call("board.item.create", new, ADMIN))["error"] == "no_person"
        world.srv.door_people = ["selin"]
        assert (await world.call("board.item.create", new, ADMIN))["item"]["assignee"]["key"] == "selin"
        snap = await world.call("board.snapshot", {}, ADMIN)
        assert {"key": "selin", "name": "Selin"} in snap["people"]

    run(main())


def test_an_older_database_gains_the_planning_columns(tmp_path):
    path = tmp_path / "old.sqlite"
    conn = sqlite3.connect(path)
    conn.executescript(OLD_TABLES)
    conn.executescript(divanmod.SCHEMA)        # the tables that did not change
    conn.execute("INSERT INTO projects (id,name,slug,created_at,updated_at) VALUES ('p','Divan','divan',1,1)")
    conn.execute("INSERT INTO branches (id,project_id,kind,name,created_at)"
                 " VALUES ('b','p','engineering','Engineering',1)")
    conn.execute("INSERT INTO cards (id,project_id,branch_id,column,position,title,created_at)"
                 " VALUES ('c','p','b','ice_box',0,'old',1)")
    conn.commit()
    conn.close()
    board = DB(path).divan
    card = board.get_card("c")
    assert (card["kind"], card["sprint_id"], card["epic_id"], card["rank"]) == ("task", "", "", None)
    assert board.sprints() == [] and board.meetings() == []
