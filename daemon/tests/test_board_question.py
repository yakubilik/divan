"""A blocked ticket's question reaches its board card whole.

    uv run python -m pytest -q tests/test_board_question.py

The queue keeps every question whole in its record (`tickets.escalation`) and
shortens it only on its way into a push. The board's mirror copies the record
onto the card (`Board._status_of` -> `agent_detail`), and the panel's question
window, the ticket pages, the Dashboard rows and the phone app all draw that
field: whatever the mirror writes is what the owner reads. On 23 Dec 2026 the
record held the push's cut of #276, and the window showed "…will you leave the
lid open…" with nothing to say what it was about.

The queue's database belongs to another program, so its tickets are handed to
the mirror the way `ustabasi.snapshot` hands them, as dicts.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from divan.db import DB  # noqa: E402

#: Triage's question on #276, translated into English, and #507's, both whole, as the
#: queue's record now keeps two questions: one line each.
Q276 = ("The Mac's lid is closed and it has nowhere to play sound, so the phone app closes at the "
        "first tap in the test; will you leave the lid open until the tests end, plug in headphones "
        "or a speaker, or shall we install a virtual sound output?")
Q507 = ("#507: the pre-screen file stayed in the same record as the first sample: shall we accept "
        "this order difference and close it, or rewrite the history and run every round again from the start?")
RECORD = f"- {Q276}\n- {Q507}"


def test_the_card_carries_the_whole_question(tmp_path):
    db = DB(tmp_path / "board.sqlite")
    try:
        board = db.divan
        board.create_project("Divan", repos=["/Users/me/projects/divan"])
        ticket = {"id": 276, "title": "Phone app: tests on the simulator", "status": "running",
                  "stage": "worker", "repo": "/Users/me/projects/divan", "goal": "Run the tests."}
        queue = {"available": True, "tickets": [ticket]}
        board.sync_ustabasi(queue, "studio")
        # …and it stops on the question, the way the queue's `_escalate` leaves it: no plain-words
        # `ask` beside a worker's or triage's own question, so the record is the question
        ticket.update(status="blocked", escalation=RECORD, ask="")
        board.sync_ustabasi(queue, "studio")
        card = next(c for c in board.cards() if c["ustabasi_id"] == 276)
        assert card["agent_status"] == "asking"
        assert card["agent_detail"] == RECORD
    finally:
        db._c.close()
