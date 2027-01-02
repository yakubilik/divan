"""A meeting recorded in the panel: its pieces may come twice, late or after a
restart, and none of that may lose words, write them twice or end it early.

No model runs here: hearing a piece is replaced by its lines, and the small
model by a function that answers, or does not.
"""
from __future__ import annotations

import asyncio

import pytest

from divan import meeting


def test_each_word_goes_to_the_voice_heard_at_it():
    words = [{"text": " one two three", "words": [
        {"start": 0.0, "end": 0.5, "word": " one"},
        {"start": 2.0, "end": 2.5, "word": " two"},
        # far from anybody's speech: made up in a quiet stretch
        {"start": 9.0, "end": 9.5, "word": " three"}]}]
    turns = [(10.0, 11.0, 0), (11.5, 13.0, 1)]
    lines = meeting.attribute(words, turns, offset=10.0, end=20.0)
    assert [(line["speaker"], line["text"]) for line in lines] == [(0, "one"), (1, "two")]
    # A piece the diarizer heard nobody in (it did not run) keeps every word.
    lines = meeting.attribute(words, [], offset=10.0, end=20.0)
    assert [(line["speaker"], line["text"]) for line in lines] == [(0, "one two three")]


def test_notes_answer():
    points, names = meeting.parse_notes("- Ship on Friday\n* Ayse writes the script\n"
                                        "NAMES: S1=Ayse, S3=unknown, S2 = Mehmet.\nsomething else")
    assert points == ["Ship on Friday", "Ayse writes the script"]
    assert names == {0: "Ayse", 1: "Mehmet"}
    assert meeting.parse_notes("NOTHING") == ([], {})


@pytest.fixture
def world(tmp_path, monkeypatch):
    heard: list[int] = []

    async def exclusive(fn, mid, seq, data, offset, prompt, last):
        heard.append(seq)
        return {"lines": [{"speaker": seq % 2, "start": offset, "end": offset + 1, "text": f"part {seq}"}],
                "language": "en"}

    monkeypatch.setattr(meeting.transcribe, "exclusive", exclusive)
    monkeypatch.setattr(meeting, "_fetch_diarizer", lambda: None)
    monkeypatch.setattr(meeting, "RETRY_S", 0.0)
    w = type("World", (), {})()
    w.heard, w.delivered, w.answers = heard, [], []

    async def ask(text, system):
        if "summary" in system:
            return w.answers.pop(0) if w.answers else None
        return "- a point\nNAMES: S1=Guess"

    async def deliver(m, text, transcript):
        w.delivered.append(text)
        return "chat-1"

    w.m = meeting.Meetings(tmp_path, ask=ask, deliver=deliver)
    return w


async def settle(w, mid):
    for _ in range(200):
        await asyncio.sleep(0.01)
        if not any(not t.done() for t in w.m._tasks.values()):
            return w.m.full(mid)
    raise AssertionError("the work did not settle")


def test_pieces_twice_late_and_a_summary_that_fails_once(world):
    w = world
    mid = "meeting-0001"

    async def run():
        w.m.start(mid, "Planning")
        piece = b"\x00\x00" * 160
        await w.m.piece(mid, 0, piece)
        await w.m.piece(mid, 0, piece)          # a retried upload
        await w.m.piece(mid, 2, piece)          # ahead of the one before it
        full = await settle(w, mid)
        assert w.heard == [0] and full["written"] == 1
        w.m.name(mid, 0, "Ayse")                # the person's name beats a guess
        w.m.end(mid, 3)
        await w.m.piece(mid, 1, piece)          # the missing piece comes late
        full = await settle(w, mid)
        assert w.heard == [0, 1, 2]
        assert [line["text"] for line in full["lines"]] == ["part 0", "part 1", "part 2"]
        assert full["speakers"]["0"]["name"] == "Ayse"
        # No model to write the summary: the meeting waits, nothing is posted.
        assert full["failed"] and full["status"] == "writing" and not w.delivered
        w.answers.append("It went well.")
        w.m.end(mid)                            # the panel's retry
        full = await settle(w, mid)
        assert full["status"] == "done" and full["chat_id"] == "chat-1"
        assert w.delivered == ["**Planning**\n\nIt went well."]
        with pytest.raises(ValueError):
            await w.m.piece(mid, 3, piece)      # past the end it was given

    asyncio.run(run())


def test_a_meeting_ended_for_want_of_news_opens_again_when_the_rest_comes(world):
    w = world
    mid = "meeting-0002"

    async def run():
        w.m.start(mid, "Offline")
        await w.m.piece(mid, 0, b"\x00\x00" * 160)
        await settle(w, mid)
        m = w.m.store.get(mid)
        m["updated_at"] = 0
        meeting._write_json(w.m.store.dir(mid) / "meeting.json", m)
        w.answers.append("First.")
        w.m.expire(w.m.abandoned())
        full = await settle(w, mid)
        assert full["status"] == "done" and w.delivered == ["**Offline**\n\nFirst."]
        # The browser was only away: the rest arrives, and the summary is written again.
        w.answers.append("Second.")
        await w.m.piece(mid, 1, b"\x00\x00" * 160)
        w.m.end(mid, 2)
        full = await settle(w, mid)
        assert full["status"] == "done" and full["written"] == 2
        assert w.delivered[-1] == "**Offline**\n\nSecond." and full["chat_id"] == "chat-1"

    asyncio.run(run())


def test_an_unexpected_worker_fault_marks_the_meeting_failed_even_when_saving_fails(world, monkeypatch):
    w = world
    mid = "meeting-0003"

    async def run():
        w.m.start(mid, "Outage")
        await w.m.piece(mid, 0, b"\x00\x00" * 160)
        await settle(w, mid)
        real_transcript = w.m._transcript
        real_save = w.m.store.save

        def full_disk_transcript(_m):
            raise OSError("No space left on device")

        def full_disk_save(_m):
            raise OSError("No space left on device")

        monkeypatch.setattr(w.m, "_transcript", full_disk_transcript)
        w.m.end(mid, 1)
        # While the worker fails, even saving `failed=True` to disk hits the same fault.
        monkeypatch.setattr(w.m.store, "save", full_disk_save)
        full = await settle(w, mid)
        assert full["status"] == "writing" and full["failed"] is True
        # Once space is back, `end` clears the failure and finishes the summary.
        monkeypatch.setattr(w.m, "_transcript", real_transcript)
        monkeypatch.setattr(w.m.store, "save", real_save)
        w.answers.append("Recovered summary.")
        w.m.end(mid)
        full = await settle(w, mid)
        assert full["status"] == "done" and full["failed"] is False
        assert w.delivered[-1] == "**Outage**\n\nRecovered summary."

    asyncio.run(run())


def test_an_untranscribed_piece_is_named_in_the_minutes_and_can_be_retried(tmp_path, monkeypatch):
    broken = {1}

    async def exclusive(fn, mid, seq, data, offset, prompt, last):
        if seq in broken:
            raise RuntimeError("recogniser unavailable")
        return {"lines": [{"speaker": 0, "start": offset, "end": offset + 1, "text": f"part {seq}"}],
                "language": "en"}

    monkeypatch.setattr(meeting.transcribe, "exclusive", exclusive)
    monkeypatch.setattr(meeting, "_fetch_diarizer", lambda: None)
    monkeypatch.setattr(meeting, "RETRY_S", 0.0)
    briefs: list[str] = []
    delivered: list[str] = []

    async def ask(text, system):
        if "summary" in system:
            briefs.append(text)
            return "S1 agreed on the release date."
        if "decisions" in system:
            return "1. Ship on Friday."
        return "- Release on Friday"

    async def deliver(m, text, transcript):
        delivered.append(text)
        return "chat-1"

    m = meeting.Meetings(tmp_path, ask=ask, deliver=deliver)

    async def wait_settled(mid: str) -> dict:
        for _ in range(200):
            await asyncio.sleep(0.01)
            if not any(not t.done() for t in m._tasks.values()):
                return m.full(mid)
        raise AssertionError("the work did not settle")

    async def run():
        ten_seconds = b"\x00\x00" * (meeting.RATE * 10)
        mid = "meeting-0004"
        m.start(mid, "Roadmap")
        await m.piece(mid, 0, ten_seconds)
        await m.piece(mid, 1, ten_seconds)
        await m.piece(mid, 2, ten_seconds)
        m.end(mid, 3)
        full = await wait_settled(mid)
        assert full["status"] == "done"
        assert "00:00:10" in briefs[-1] and "00:00:20" in briefs[-1]
        assert "00:00:10-00:00:20" in full["summary"]
        assert "00:00:10-00:00:20" in m.minutes(mid)["summary"]
        assert "00:00:10-00:00:20" in delivered[-1]
        transcript_text = (m.store.dir(mid) / "transcript.md").read_text()
        assert "[00:00:10 - 00:00:20]" in transcript_text
        # When the recogniser works again, retrying hears the missing stretch and updates the minutes.
        broken.clear()
        m.end(mid)
        full = await wait_settled(mid)
        assert full["status"] == "done"
        assert [line["text"] for line in full["lines"]] == ["part 0", "part 1", "part 2"]
        assert "could not be transcribed" not in full["summary"]

        # A one-piece meeting whose only piece fails says it could not be transcribed, not that it was silent.
        broken.add(0)
        single = "meeting-0005"
        m.start(single, "Quick sync")
        await m.piece(single, 0, ten_seconds)
        m.end(single, 1)
        one = await wait_settled(single)
        assert one["status"] == "done"
        assert "00:00:00-00:00:10" in one["summary"] and "could not be transcribed" in one["summary"]

    asyncio.run(run())
