"""Who is in a meeting, its decisions, its PDFs, and its minutes shared with
other people of the same Divan through the company board.

No model runs here: the small model is a function that answers by what it
is asked for.
"""
from __future__ import annotations

import asyncio

import pytest
from board_world import ADMIN, person, run, world  # noqa: F401

from divan import meeting, meeting_pdf


def meetings(tmp_path, monkeypatch, decisions: list[str]):
    async def exclusive(fn, mid, seq, data, offset, prompt, last):
        return {"lines": [{"speaker": 0, "start": offset, "end": offset + 1, "text": "we ship"}], "language": "en"}

    monkeypatch.setattr(meeting.transcribe, "exclusive", exclusive)
    monkeypatch.setattr(meeting, "_fetch_diarizer", lambda: None)
    monkeypatch.setattr(meeting, "RETRY_S", 0.0)
    asked: list[str] = []

    async def ask(text, system):
        asked.append(text)
        if "summary" in system:
            return "S1 said we ship."
        if "decisions" in system:
            return decisions.pop(0) if decisions else None
        return "- a point\nNAMES: S1=Guess"

    async def deliver(m, text, transcript):
        return "chat-1"

    m = meeting.Meetings(tmp_path, ask=ask, deliver=deliver)
    m.asked = asked
    return m


async def written(m: meeting.Meetings, mid: str, participants=None) -> dict:
    m.start(mid, "Planning", participants=participants)
    await m.piece(mid, 0, b"\x00\x00" * 16000)
    m.end(mid, 1)
    for _ in range(200):
        await asyncio.sleep(0.01)
        if not any(not t.done() for t in m._tasks.values()):
            return m.full(mid)
    raise AssertionError("the work did not settle")


def test_participants_decisions_and_the_minutes_that_leave(tmp_path, monkeypatch):
    m = meetings(tmp_path, monkeypatch, [None, None, None, "1. We ship on Friday.", "NONE"])

    async def main():
        with pytest.raises(ValueError):
            m.start("meeting-0001", participants=[{"key": "../x"}])
        full = await written(m, "meeting-0001", [{"key": "mira", "name": "Mira"}, {"key": "mira"},
                                                 {"key": "deniz", "name": " Deniz "}])
        assert full["participants"] == [{"key": "mira", "name": "Mira"}, {"key": "deniz", "name": "Deniz"}]
        # The names in the room go to the models with what was said.
        assert all("People in the room: Mira, Deniz" in text for text in m.asked)
        # The decisions could not be written: the meeting waits for a retry,
        # and the summary it has is not asked for again.
        assert full["failed"] and full["status"] == "writing" and full["decisions"] is None
        with pytest.raises(ValueError):
            m.minutes("meeting-0001")
        m.end("meeting-0001")
        for _ in range(200):
            await asyncio.sleep(0.01)
            if m.full("meeting-0001")["status"] == "done":
                break
        full = m.full("meeting-0001")
        assert full["decisions"] == "1. We ship on Friday." and full["summary"] == "S1 said we ship."
        m.name("meeting-0001", 0, "Mira")
        minutes = m.minutes("meeting-0001")
        assert minutes["summary"] == "Mira said we ship." and minutes["language"] == "en"
        assert "shared_by" not in minutes and minutes["seconds"] > 0
        assert m.shared("meeting-0001", ["deniz"])["shared_with"] == ["deniz"]
        # NONE is a meeting that decided nothing, not a failure.
        full = await written(m, "meeting-0002")
        assert full["status"] == "done" and full["decisions"] == ""

    run(main())


def test_minutes_from_somebody_else_are_a_meeting_that_is_only_read(tmp_path, monkeypatch):
    m = meetings(tmp_path, monkeypatch, [])
    item = {"id": "meeting-0001", "title": "Planning", "started_at": 100.0, "seconds": 600,
            "language": "en", "participants": [{"key": "mira", "name": "Mira"}, {"key": "bad key"}],
            "summary": "We ship.", "decisions": "1. Ship.", "chat_id": "theirs"}
    got = m.receive(item, {"key": "mira", "name": "Mira"})
    mid = got["id"]
    assert mid != "meeting-0001" and mid.startswith("shared-")
    view = m.full(mid)
    assert view["shared_by"] == {"key": "mira", "name": "Mira"} and view["status"] == "done"
    assert view["seconds"] == 600 and view["participants"] == [] and view["chat_id"] is None
    # Shared again (new words), it is the same meeting here.
    assert m.receive({**item, "summary": "We ship later."}, {"key": "mira", "name": "Mira"})["id"] == mid
    assert m.full(mid)["summary"] == "We ship later." and len(m.list()) == 1
    # The same id from somebody else is somebody else's meeting.
    assert m.receive(item, {"key": "deniz"})["id"] != mid
    for change in (lambda: m.start(mid, "Mine"), lambda: m.name(mid, 0, "x"), lambda: m.end(mid),
                   lambda: m.minutes(mid)):
        with pytest.raises(ValueError):
            change()
    with pytest.raises(ValueError):
        run(m.piece(mid, 0, b"\x00\x00"))
    assert m.document(mid)["shared_by"] == "Mira"
    assert m.receive({"id": "x"}, {"key": "mira"}) is None
    assert m.receive(item, {"key": "../mira"}) is None


def test_a_pdf_of_each_kind_with_letters_beyond_latin_1():
    said = meeting_pdf.words("en")
    doc = {"title": "Plan \u0141\u00f3d\u017a \u0161", "started_at": 1_800_000_000, "seconds": 2700,
           "participants": ["Mira", "Deniz"], "shared_by": "Mira",
           "summary": "One line.\n\n**Decisions**\n- First <b>& more</b>\n  - nested\n2. Second",
           "decisions": ""}
    for kind in meeting_pdf.KINDS:
        assert meeting_pdf.render(kind, doc, said).startswith(b"%PDF")
    assert meeting_pdf.blocks(doc["summary"]) == [
        ("para", 0, "One line."), ("head", 0, "Decisions"), ("bullet", 0, "First <b>& more</b>"),
        ("bullet", 1, "nested"), ("2", 0, "Second")]
    assert meeting_pdf._inline("a <b> & **c**") == "a &lt;b&gt; &amp; <b>c</b>"
    assert meeting_pdf.file_name('a/b: "c"', "decisions", said) == "Decisions - a b c.pdf"
    with pytest.raises(ValueError):
        meeting_pdf.render("transcript", doc, said)


def test_minutes_go_through_the_board_to_the_people_they_are_for(world, tmp_path, monkeypatch):  # noqa: F811
    mira, deniz = person("mira"), person("deniz")
    minutes = {"id": "meeting-0001", "title": "Planning", "summary": "We ship.", "decisions": ""}

    async def main():
        for to, code in ((["gone"], "no_person"), (["mira"], "bad_minutes"), ([], "bad_minutes")):
            got = await world.call("board.minutes.share", {"to": to, "minutes": minutes}, mira)
            assert got["error"] == code, to
        got = await world.call("board.minutes.share", {"to": ["deniz", "yakup", "deniz"], "minutes": minutes},
                               mira)
        assert got == {"shared": ["deniz", "yakup"]}
        got = await world.call("board.minutes.inbox", {"since": 0}, deniz)
        [one] = got["minutes"]
        assert one["from"] == {"key": "mira", "name": "mira"} and one["minutes"] == minutes
        assert (await world.call("board.minutes.inbox", {"since": one["seq"]}, deniz))["minutes"] == []
        assert (await world.call("board.minutes.inbox", {}, mira))["minutes"] == []
        people = await world.call("board.people", {}, deniz)
        assert people["you"] == "deniz"
        assert [p["key"] for p in people["people"]] == ["yakup", "bedirhan", "mira", "deniz"]

        # The admin's own Divan brings in what was shared with them, once.
        srv = world.srv
        srv.__dict__.pop("_board_actor", None)
        # The board is this daemon's (and config.toml, read again for it,
        # would forget the people this test gave it).
        srv._board_home = lambda: ""
        srv.meetings = meetings(tmp_path / "meetings", monkeypatch, [])
        posted = []

        async def deliver(m, text, transcript):
            posted.append((m["title"], text, transcript))
            return "chat-9"
        srv._meeting_deliver = deliver
        await srv.sync_minutes()
        await srv.sync_minutes()
        assert [p[0] for p in posted] == ["Planning"] and posted[0][2] is None
        assert "mira shared this meeting with you." in posted[0][1]
        [got] = srv.meetings.list()
        assert got["shared_by"]["key"] == "mira" and got["summary"] == "We ship."

    run(main())
