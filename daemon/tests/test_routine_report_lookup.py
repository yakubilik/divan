"""A routine's report is found by its run without reading every chat's events.

    .venv312/bin/python -m pytest -q tests/test_routine_report_lookup.py

`append_event` stores a routine's report once per run, whoever delivers it
twice. The check runs inside the database's write lock on every delivery, so
it is answered from an index on the run, never by a scan of the events table.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from divan.db import DB  # noqa: E402


def test_the_run_is_looked_up_by_its_index(tmp_path):
    db = DB(tmp_path / "db.sqlite")
    chat = db.create_chat(title="Home")
    report = {"text": "All fine", "origin": {"kind": "routine", "run_id": 41}}
    first = db.append_event(chat["id"], "message.assistant", report)
    asked: list[str] = []
    db._c.set_trace_callback(asked.append)
    again = db.append_event(chat["id"], "message.assistant", report)
    db._c.set_trace_callback(None)
    assert again["seq"] == first["seq"]
    # The lookup append_event made, with its value in place, planned again.
    [lookup] = [q for q in asked if q.startswith("SELECT") and "run_id" in q]
    plan = [row[3] for row in db._c.execute("EXPLAIN QUERY PLAN " + lookup)]
    assert any("USING INDEX" in step and "run" in step for step in plan), plan
    assert not any(step.startswith("SCAN") for step in plan), plan
    db._c.close()
