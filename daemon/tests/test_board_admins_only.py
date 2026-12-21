"""A product set for admins only is, to everybody else on the company board, a
product that does not exist.

    python -m pytest -q tests/test_board_admins_only.py

The setting lives on the admin's board (`projects.admins_only`) and is written by
`divan.project.update`, which only the admin's own devices reach. Anyone who is
not an admin (`Caller.admin`, from `board_admins`) is answered as if it, and
everything under it, were not there: the same codes and the same words as for an
id nobody has. The socket and the copies on people's daemons are in
`test_board_door.py`; this is the board's side, through the handlers.
"""
from __future__ import annotations

import argparse
import json

import pytest
from board_world import ADMIN, person, run, world  # noqa: F401

from divan import __main__ as cli
from divan import boarddoor
from divan import divan as divanmod

BOARD_ADMIN = {"key": "bedirhan", "name": "Bedirhan", "admin": True}


@pytest.fixture()
def products(world):                                                  # noqa: F811
    """Divan, for admins only and with everything a product holds, and Gri Koc
    beside it, open to everybody."""
    board = world.board
    divan = board.create_project("Divan", repos=[str(world.root / "divan")])
    gri = board.create_project("Gri Koc", slug="grikoc", repos=[str(world.root / "grikoc")])
    held = {
        "card": board.create_card(divan["id"], title="Secret plan", created_by="mira"),
        "sprint": board.create_sprint(divan["id"], "Secret sprint"),
        "open": board.add_open_item(divan["id"], "Secret blocker", state="blocked"),
    }
    held["meeting"] = board.create_meeting(divan["id"], "yakup", title="Secret meeting")
    held["point"] = board.meeting_entry(held["meeting"]["id"], "decisions", "add", text="Secret decision")
    board.update_project(divan["id"], admins_only=True)
    open_card = board.create_card(gri["id"], title="Open plan", created_by="mira")
    return divan, gri, held, open_card


def test_it_is_off_until_the_admin_says_so_and_the_cli_can_say_it(world):    # noqa: F811
    board = world.board

    async def main():
        made = board.create_project("Divan")
        assert made["admins_only"] is False
        on = await world.call("divan.project.update", {"project": "Divan", "admins_only": True})
        assert on["admins_only"] is True and board.get_project(made["id"])["admins_only"]
        assert (await world.call("divan.snapshot"))["projects"][0]["admins_only"] is True
        off = await world.call("divan.project.update", {"project": made["id"], "admins_only": False})
        assert off["admins_only"] is False
        # What `divan project update --admins-only` and `--everyone` send.
        said = lambda **kw: cli._project_fields(argparse.Namespace(**kw))        # noqa: E731
        assert said(admins_only=True) == {"admins_only": True}
        assert said(everyone=True) == {"admins_only": False}
        assert said() == {}
    run(main())


def test_the_snapshot_of_anybody_else_has_neither_the_product_nor_anything_under_it(
        world, products):                                                       # noqa: F811
    divan, gri, held, open_card = products

    async def main():
        everything = {divan["id"], gri["id"]}
        for who in (person("mira"), person("deniz")):
            snap = await world.call("board.snapshot", {}, who)
            assert {p["slug"] for p in snap["projects"]} == {"grikoc", "unfiled"}
            assert [i["title"] for i in snap["items"]] == ["Open plan"]
            assert snap["sprints"] == [] and snap["meetings"] == []
            assert snap["open_items"] == []
            said = json.dumps(snap)
            for word in ("Divan", "Secret", divan["id"], held["card"]["id"]):
                assert word not in said, word
        # Admins see no change: the admin's own devices, and a person in `board_admins`.
        for who in (ADMIN, BOARD_ADMIN):
            snap = await world.call("board.snapshot", {}, who)
            assert {p["id"] for p in snap["projects"]} >= everything
            assert {i["title"] for i in snap["items"]} == {"Secret plan", "Open plan"}
            assert [s["name"] for s in snap["sprints"]] == ["Secret sprint"]
            assert [m["title"] for m in snap["meetings"]] == ["Secret meeting"]
            assert [o["title"] for o in snap["open_items"]] == ["Secret blocker"]
    run(main())


def test_every_other_request_answers_as_for_an_id_nobody_has(world, products):      # noqa: F811
    divan, gri, held, open_card = products
    gone = "0123456789ab"
    card, sprint, meeting = held["card"]["id"], held["sprint"]["id"], held["meeting"]["id"]
    entry = held["point"]["decisions"][0]["id"]
    asked = [
        ("board.item.get", {"item_id": card}, {"item_id": gone}),
        ("board.item.update", {"item_id": card, "title": "mine"}, {"item_id": gone, "title": "mine"}),
        ("board.item.move", {"item_id": card, "column": "done"}, {"item_id": gone, "column": "done"}),
        ("board.comment", {"item_id": card, "text": "hm"}, {"item_id": gone, "text": "hm"}),
        ("board.item.plan", {"item_id": card, "sprint_id": ""}, {"item_id": gone, "sprint_id": ""}),
        ("board.answer", {"item_id": card, "text": "yes"}, {"item_id": gone, "text": "yes"}),
        ("board.request.decide", {"item_id": card, "decision": "approve"},
         {"item_id": gone, "decision": "approve"}),
        ("board.item.create", {"project_id": divan["id"], "title": "x"},
         {"project_id": gone, "title": "x"}),
        ("board.sprint.create", {"project_id": divan["id"]}, {"project_id": gone}),
        ("board.sprint.update", {"sprint_id": sprint, "name": "x"}, {"sprint_id": gone, "name": "x"}),
        ("board.sprint.start", {"sprint_id": sprint}, {"sprint_id": gone}),
        ("board.sprint.complete", {"sprint_id": sprint}, {"sprint_id": gone}),
        ("board.sprint.delete", {"sprint_id": sprint}, {"sprint_id": gone}),
        ("board.meeting.create", {"project_id": divan["id"], "title": "x"},
         {"project_id": gone, "title": "x"}),
        ("board.meeting.update", {"meeting_id": meeting, "title": "x"}, {"meeting_id": gone, "title": "x"}),
        ("board.meeting.entry", {"meeting_id": meeting, "list": "points", "op": "add", "text": "x"},
         {"meeting_id": gone, "list": "points", "op": "add", "text": "x"}),
        ("board.meeting.card", {"meeting_id": meeting, "entry_id": entry},
         {"meeting_id": gone, "entry_id": entry}),
        ("board.meeting.delete", {"meeting_id": meeting}, {"meeting_id": gone}),
    ]

    async def main():
        before = (world.board.get_card(card)["title"], world.board.get_card(card)["column"],
                  len(world.board.events(card)), len(world.board.cards(divan["id"])))
        # Every type the door answers is here, so a new one is a decision made.
        # The people and the minutes of a meeting recorded in a panel name no
        # product, nor anything on one.
        unrelated = {"board.snapshot", "board.people", "board.minutes.share", "board.minutes.inbox"}
        assert {typ for typ, _, _ in asked} | unrelated == boarddoor.TYPES | boarddoor.ADMIN_WRITES
        for who in (person("mira"), person("deniz"), {**BOARD_ADMIN, "admin": False}):
            for typ, hidden, missing in asked:
                got = await world.call(typ, hidden, who)
                assert "error" in got, (typ, got)
                assert got == await world.call(typ, missing, who), typ
        after = (world.board.get_card(card)["title"], world.board.get_card(card)["column"],
                 len(world.board.events(card)), len(world.board.cards(divan["id"])))
        assert before == after, "nothing was written"
        assert [m["title"] for m in world.board.meetings(divan["id"])] == ["Secret meeting"]
        assert [s["name"] for s in world.board.sprints(divan["id"])] == ["Secret sprint"]
        # An item of the other product is still there for them, so the
        # refusals above are the product's and not the setting's side effect.
        assert (await world.call("board.item.get", {"item_id": open_card["id"]}, person("mira")))["item"]
        # …and the admin's reads and writes are what they were.
        got = await world.call("board.item.get", {"item_id": card}, ADMIN)
        assert got["item"]["title"] == "Secret plan"
        got = await world.call("board.item.update", {"item_id": card, "title": "Revised"}, BOARD_ADMIN)
        assert got["item"]["title"] == "Revised"
        assert (await world.call("board.comment", {"item_id": card, "text": "ok"}, BOARD_ADMIN))["event"]
        made = await world.call("board.item.create", {"project_id": divan["id"], "title": "More"}, ADMIN)
        assert made["item"]["title"] == "More"
        assert (await world.call("board.meeting.create", {"project_id": divan["id"], "title": "Again"},
                                 BOARD_ADMIN))["meeting"]["title"] == "Again"
    run(main())


def test_the_audience_is_the_one_the_config_names_when_the_view_is_built(world, products):   # noqa: F811
    """A socket's caller is made before the mirror runs and `said` reads the
    config after it: the view must follow the config it is stamped by."""
    divan, gri, held, open_card = products

    async def main():
        world.srv.__dict__.pop("_board_actor", None)
        world.srv.cfg.board_admins = []
        stale = boarddoor.Caller("bedirhan", admin=True)         # made when he was still listed
        snap = await world.srv.h_board_snapshot(stale, {})
        assert snap["you"]["admin"] is False
        assert {p["slug"] for p in snap["projects"]} == {"grikoc", "unfiled"}
        world.srv.cfg.board_admins = ["bedirhan"]
        snap = await world.srv.h_board_snapshot(boarddoor.Caller("bedirhan"), {})
        assert snap["you"]["admin"] is True and "divan" in {p["slug"] for p in snap["projects"]}
    run(main())


def test_only_a_real_boolean_changes_it(world):                                     # noqa: F811
    """It fails open, so `null`, `""` and `0` are refused rather than read as no."""
    made = world.board.create_project("Divan")
    world.board.update_project(made["id"], admins_only=True)
    for bad in (None, "", 0, "false", [], "no"):
        with pytest.raises(ValueError):
            world.board.update_project(made["id"], admins_only=bad)
        assert world.board.get_project(made["id"])["admins_only"] is True, bad
    assert world.board.update_project(made["id"], admins_only=False)["admins_only"] is False


def test_turning_it_off_gives_the_product_back(world, products):                    # noqa: F811
    divan, gri, held, open_card = products

    async def main():
        world.board.update_project(divan["id"], admins_only=False)
        snap = await world.call("board.snapshot", {}, person("mira"))
        assert {p["slug"] for p in snap["projects"]} == {"divan", "grikoc", "unfiled"}
        assert {i["title"] for i in snap["items"]} == {"Secret plan", "Open plan"}
        got = await world.call("board.item.get", {"item_id": held["card"]["id"]}, person("mira"))
        assert got["item"]["title"] == "Secret plan"
    run(main())


def test_a_persons_daemon_cannot_set_it(world):                                     # noqa: F811
    """Who may see a product is the admin's to say. A person's own daemon is
    refused whatever the product, so the setting is nobody else's to change."""
    world.srv.cfg.board_home = "/tmp/never-opened.sock"
    own = world.board.create_project("Mine")

    async def main():
        got = await world.call("divan.project.update", {"project": own["id"], "admins_only": True})
        assert got["error"] == "bad_project"
        assert world.board.get_project(own["id"])["admins_only"] is False
        world.srv.cfg.board_home = ""
        assert (await world.call("divan.project.update", {"project": own["id"], "admins_only": True}))[
            "admins_only"] is True
    run(main())


def test_the_log_says_once_what_the_board_tells_each_person_of(world, products, caplog):   # noqa: F811
    """The one line that shows, in the admin's log, who is told of what."""
    async def main():
        caplog.set_level("INFO")
        for who in (person("mira"), person("mira"), BOARD_ADMIN):
            await world.call("board.snapshot", {}, who)
        told = [r.getMessage() for r in caplog.records if "the company board tells" in r.getMessage()]
        assert told == ["the company board tells mira of: grikoc",
                        "the company board tells bedirhan of: divan, grikoc"]
    run(main())


def test_the_snapshot_says_whether_this_computer_keeps_a_door(world):               # noqa: F811
    """The clients draw the switch only where the setting reaches somebody."""
    async def main():
        assert (await world.call("divan.snapshot"))["door"] is False
        world.srv.cfg.board_door = "/tmp/never-opened"
        assert (await world.call("divan.snapshot"))["door"] is True
    run(main())


def test_the_rule_is_one_pure_function():
    hidden, open_ = {"admins_only": True}, {"admins_only": False}
    assert divanmod.sees(person("mira"), open_) and divanmod.sees(person("mira"), {})
    assert not divanmod.sees(person("mira"), hidden) and not divanmod.sees(person("mira"), None)
    assert divanmod.sees(ADMIN, hidden) and divanmod.sees(BOARD_ADMIN, hidden)
    assert not divanmod.sees(ADMIN, None), "no such product, for anybody"
