"""The company board's holding place, its dates, and what a card is filed with.

    .venv312/bin/python -m pytest -q tests/test_board_holding_and_dates.py

The holding place is where the queue's tickets wait when no product owns their
folder, and where a production request waits when no product owns its
repository. To anybody but the admin, only the requests (and to each only
their own) are there. A date is a day a calendar has: not infinite, not NaN,
not past the year 9999, because every answer that carries it is JSON. And a
card is filed with no base of the board's own, so the queue starts it from
the branch its checkout follows.
"""
from __future__ import annotations

import json

import pytest

from board_world import ADMIN, person, run, world  # noqa: F401
from divan import divan as divanmod
from divan.plane_sync import spec_for


def test_the_holding_place_shows_others_only_their_own_requests(world):  # noqa: F811
    async def main():
        world.board.create_project("Divan", repos=[str(world.root / "divan")])
        world.ticket(7, "Private brief", str(world.tmp / "elsewhere"), "queued",
                     goal="The admin's unfiled work")
        world.request("mira", "20261206-101500-a1b2c3", "nowhere", title="Mira's request")
        admin = await world.call("board.snapshot", {}, ADMIN)
        held = next(p["id"] for p in admin["projects"] if p["hidden"])
        brief = next(i for i in admin["items"] if i["title"] == "Private brief")
        assert brief["project_id"] == held
        assert {i["title"] for i in admin["items"]} == {"Private brief", "Mira's request"}
        for who, sees in (("mira", ["Mira's request"]), ("deniz", [])):
            snap = await world.call("board.snapshot", {}, person(who))
            assert [i["title"] for i in snap["items"]] == sees, who
            assert "admin's unfiled work" not in json.dumps(snap)
            got = await world.call("board.item.get", {"item_id": brief["id"]}, person(who))
            assert got["error"] == "no_such_item", who
        got = await world.call("board.item.get", {"item_id": brief["id"]}, ADMIN)
        assert got["item"]["title"] == "Private brief"
    run(main())


@pytest.mark.parametrize("when", ["inf", "-inf", "nan", float("inf"), 1e999, 10 ** 400, 1e300],
                         ids=["inf", "-inf", "nan", "float-inf", "1e999", "huge-int", "1e300"])
def test_a_date_no_calendar_has_is_refused_and_the_board_stays_json(world, when):  # noqa: F811
    async def main():
        project = world.board.create_project("Divan", repos=[str(world.root / "divan")])
        card = await world.call("board.item.create", {"project_id": project["id"], "title": "A card",
                                                      "due_at": when})
        assert card["error"] == "bad_card", card
        meeting = await world.call("board.meeting.create", {"project_id": project["id"],
                                                            "title": "Weekly", "at": when})
        assert meeting["error"] == "bad_meeting", meeting
        json.dumps(await world.call("board.snapshot"), allow_nan=False)
    run(main())


def test_a_card_is_filed_without_a_base_of_the_boards_own():
    card = {"title": "Fix it", "summary": "", "agent": {}, "repo": "/r"}
    assert "base_branch" not in divanmod.ticket_spec(card, {})
    assert "base_branch" not in spec_for({"name": "Fix it", "description_html": ""}, "/r")
