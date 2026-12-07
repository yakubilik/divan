"""The board's language rule: a card's human face may be in the owner's
language, and what its ticket is filed with is English, because a ticket's title
becomes a branch name and a merge commit.

    python -m pytest -q tests/test_board_language.py

One check per rule. The world is `board_world.py`'s; the letters are escapes so
that this file carries none of them.
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from board_world import run, world  # noqa: F401

from divan import ustabasi as u
from divan.divan import Err, file_with_ustabasi

ROOT = Path(__file__).resolve().parents[2]

#: A title and a description as the owner might type them: one letter each the
#: queue takes for Turkish is all the rule looks at.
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


def test_create_update_and_get_carry_the_ticket_title(world):
    async def main():
        async def said(item):
            return (await world.call("board.item.get", {"item_id": item["id"]}))["ticket_title"]

        item = await agent_item(world, ticket_title=ENGLISH)
        assert await said(item) == ENGLISH
        assert await said(await agent_item(world)) == ""
        await world.call("board.item.update", {"item_id": item["id"], "ticket_title": "Dark mode"})
        assert await said(item) == "Dark mode"
        # One that is not English is refused by that name, and nothing is kept.
        for typ, data in (("board.item.update", {"item_id": item["id"]}),
                          ("board.item.create", {"project_id": item["project_id"],
                                                 "title": "one more"})):
            got = await world.call(typ, {**data, "ticket_title": TITLE})
            assert got["error"] == "needs_english_title"
        assert await said(item) == "Dark mode"
        assert len(world.board.cards(item["project_id"])) == 2

    run(main())


def test_every_filing_path_files_under_the_ticket_title(world):
    async def main():
        for typ, key in (("board.item.move", "item_id"), ("divan.card.move", "card_id")):
            item = await agent_item(world, ticket_title=ENGLISH)
            got = await world.call(typ, {key: item["id"], "column": "in_progress"})
            assert got["error"] is None, got
            if typ == "divan.card.move":        # there, and empty, when all is well
                assert got["code"] is None
            title, card = tickets(world)[-1]
            assert title == ENGLISH
            # The human face stands in for a missing goal and done criterion
            # only in English: an agent's face is never in another language.
            assert (card["goal"], card["done_criteria"]) == (ENGLISH, [ENGLISH])
        assert len(tickets(world)) == 2
        # A card whose own title is English needs no second one.
        item = await agent_item(world, title="Quiet mode", summary="No sounds.")
        await world.call("board.item.move", {"item_id": item["id"], "column": "in_progress"})
        title, card = tickets(world)[-1]
        assert (title, card["goal"]) == ("Quiet mode", "No sounds.")

    run(main())


def test_no_english_title_is_refused_and_nothing_is_filed(world):
    async def main():
        item = await agent_item(world)
        move = {"item_id": item["id"], "column": "in_progress"}
        assert (await world.call("board.item.move", move))["error"] == "needs_english_title"
        assert world.board.get_card(item["id"])["column"] == "ice_box"     # refused where it is
        # `divan.card.move` keeps its own rule, the move stands, and the code
        # comes beside the words.
        got = await world.call("divan.card.move", {"card_id": item["id"],
                                                   "column": "in_progress"})
        assert (got["code"], got["card"]["column"], got["card"]["ustabasi_id"]) == (
            "needs_english_title", "in_progress", None)
        assert got["error"] and tickets(world) == []
        # The filer refuses by itself, whoever calls it.
        with pytest.raises(Err) as refused:
            await file_with_ustabasi(world.board, item["id"])
        assert refused.value.code == "needs_english_title" and tickets(world) == []
        # Given one, the same move files it.
        await world.call("board.item.update", {"item_id": item["id"], "ticket_title": ENGLISH})
        assert (await world.call("board.item.move", move))["item"]["ticket"] == 1
        # A person's item is never filed, so it is never asked for one.
        mine = await agent_item(world, assignee={"kind": "person"})
        got = await world.call("board.item.move", {"item_id": mine["id"],
                                                   "column": "in_progress"})
        assert got["item"]["column"] == "in_progress" and len(tickets(world)) == 1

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


def test_the_daemon_and_the_queue_refuse_the_same_titles(tmp_path, monkeypatch):
    """`ustabasi.check_title` is the queue's `cli.check_title` said again: every
    letter the queue refuses, and every way its config can name a language."""
    titles = ["", ENGLISH, TITLE, "caf\u00e9", "na\u00efve", *(chr(c) for c in range(0x20, 0x180))]
    config = tmp_path / "config.json"
    monkeypatch.setenv("USTABASI_CONFIG", str(config))
    code = ("import json, sys; from ustabasi import cli, config\n"
            "cfg = config.load()\n"
            "print(json.dumps([bool(cli.check_title(t, cfg)) for t in json.load(sys.stdin)]))")
    for said in ({}, {"artifact_language": "en"}, {"artifact_language": "English"},
                 {"artifact_language": "tr"}, {"artifact_language": "Swedish"}):
        config.write_text(json.dumps(said))
        r = subprocess.run([sys.executable, "-c", code], input=json.dumps(titles), text=True,
                           capture_output=True, check=True,
                           env={**os.environ, "PYTHONPATH": str(ROOT / "ustabasi"),
                                "USTABASI_STATE_DIR": str(tmp_path / "state")})
        assert [bool(u.check_title(t)) for t in titles] == json.loads(r.stdout), said
