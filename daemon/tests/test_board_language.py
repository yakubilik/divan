"""The board's language rule: a card is filed under its own title, in the
owner's language; the queue keeps that title out of git by itself.

    python -m pytest -q tests/test_board_language.py

One check per rule. The world is `board_world.py`'s; the letters are escapes so
that this file carries none of them.
"""
from __future__ import annotations

import json
import sqlite3

from board_world import run, world  # noqa: F401

#: A title and a description as the owner might type them, with a letter only
#: Turkish uses in each.
TITLE = "Dark m\u00f6de"
SUMMARY = "Teachers work \u00fcntil late."
ENGLISH = "Add a dark mode"


def tickets(world) -> list[tuple[str, dict]]:
    conn = sqlite3.connect(world.queue_db)
    rows = conn.execute("SELECT title, card FROM tickets ORDER BY id").fetchall()
    conn.close()
    return [(title, json.loads(card)) for title, card in rows]


async def agent_item(world, **fields) -> dict:
    board = world.board
    project = board.project_by_name("Divan") or board.create_project(
        "Divan", repos=[str(world.root / "divan")])
    got = await world.call("board.item.create", {
        "project_id": project["id"], "title": TITLE, "summary": SUMMARY,
        "assignee": {"kind": "agent"}, **fields})
    return got["item"]


def test_a_card_is_filed_under_its_own_title_in_the_owners_language(world):
    async def main():
        for typ, key in (("board.item.move", "item_id"), ("divan.card.move", "card_id")):
            item = await agent_item(world)
            got = await world.call(typ, {key: item["id"], "column": "in_progress"})
            assert got["error"] is None, got
            if typ == "divan.card.move":        # there, and empty, when all is well
                assert got["code"] is None
            title, card = tickets(world)[-1]
            assert (title, card["goal"], card["done_criteria"]) == (TITLE, SUMMARY, [TITLE])
        assert len(tickets(world)) == 2

    run(main())


def test_a_ticket_title_older_clients_send_is_kept_and_not_filed_with(world):
    async def main():
        item = await agent_item(world, ticket_title=ENGLISH)
        got = await world.call("board.item.get", {"item_id": item["id"]})
        assert got["ticket_title"] == ENGLISH
        await world.call("board.item.update", {"item_id": item["id"], "ticket_title": TITLE})
        assert (await world.call("board.item.get", {"item_id": item["id"]}))["ticket_title"] == TITLE
        await world.call("board.item.move", {"item_id": item["id"], "column": "in_progress"})
        assert tickets(world)[-1][0] == TITLE

    run(main())


def test_the_mirror_never_writes_over_a_cards_own_title(world):
    clock = [0.0]
    world.srv._board_clock = lambda: clock[0]

    async def main():
        item = await agent_item(world, ticket_title=ENGLISH)
        await world.call("board.item.move", {"item_id": item["id"], "column": "in_progress"})
        for status, column in (("running", "in_progress"), ("done", "done")):
            world.status(1, status)
            clock[0] += 5
            snap = await world.call("board.snapshot")
            assert [(i["title"], i["ticket"], i["column"]) for i in snap["items"]] == [
                (TITLE, 1, column)]
        got = await world.call("board.item.get", {"item_id": item["id"]})
        assert (got["summary"], got["ticket_title"]) == (SUMMARY, ENGLISH)

    run(main())
