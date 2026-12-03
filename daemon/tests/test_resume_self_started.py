"""A turn the model opened by itself is carried on after a restart, once.

3 Dec 2026: a background job's result started a turn, a restart cut it, and the
chat said "send again" to a person who had sent nothing.
"""
from __future__ import annotations

from divan.db import DB


def _cut_self_started_turn(db: DB, session: str | None) -> str:
    chat = db.create_chat(provider_session_id=session)
    cid = chat["id"]
    db.append_event(cid, "message.user", {"text": "watch the update", "attachments": []})
    db.append_event(cid, "message.assistant", {"segment": 0, "text": "Watching it."})
    db.append_event(cid, "turn.done", {})
    # The job came back and the model went on by itself, then the daemon died.
    db.append_event(cid, "tool.use", {"id": "t1", "tool": "Bash", "input": {}})
    db.update_chat(cid, status="running")
    return cid


def _errors(db: DB, cid: str) -> list[dict]:
    return [e["data"] for e in db.events(cid) if e["event"] == "turn.error"]


def test_a_self_started_turn_is_told_to_carry_on(tmp_path):
    db = DB(tmp_path / "db.sqlite")
    cid = _cut_self_started_turn(db, "sess-1")
    again = DB(tmp_path / "db.sqlite")
    assert again.to_resume == [{"chat_id": cid, "messages": [(DB.CARRY_ON, [])]}]
    assert _errors(again, cid) == []


def test_it_is_carried_on_only_once(tmp_path):
    db = DB(tmp_path / "db.sqlite")
    cid = _cut_self_started_turn(db, "sess-1")
    DB(tmp_path / "db.sqlite")
    # The resumed turn died too, before it ended.
    db.update_chat(cid, status="running")
    third = DB(tmp_path / "db.sqlite")
    assert third.to_resume == []
    assert [e["code"] for e in _errors(third, cid)] == ["daemon_stopped"]


def test_without_a_session_there_is_nothing_to_carry_on(tmp_path):
    db = DB(tmp_path / "db.sqlite")
    cid = _cut_self_started_turn(db, None)
    again = DB(tmp_path / "db.sqlite")
    assert again.to_resume == []
    assert len(_errors(again, cid)) == 1


def test_a_queued_question_cut_before_it_began_still_says_send_again(tmp_path):
    db = DB(tmp_path / "db.sqlite")
    cid = db.create_chat(provider_session_id="sess-1")["id"]
    db.append_event(cid, "message.user", {"text": "one", "attachments": []})
    db.append_event(cid, "message.user", {"text": "two", "attachments": [], "queued": True})
    db.append_event(cid, "message.assistant", {"segment": 0, "text": "One."})
    db.append_event(cid, "turn.done", {})
    db.update_chat(cid, status="running")    # "two" was next, then the daemon died
    again = DB(tmp_path / "db.sqlite")
    assert again.to_resume == []
    assert len(_errors(again, cid)) == 1
