"""The call's promise: nothing is sent or run because of noise, half a word or
a misheard phrase, and nothing dangerous is ever approved by voice.

No model runs here. The engine is a recorder, the server a stub, and the test
plays the engine's side: what was heard, with what confidence, and what the
answering model proposed. What is checked is what the daemon then did.
"""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from divan.talk import codec, policy, wire
from divan.talk.phrases import Phrases
from divan.talk.service import TalkCall

GOOD = {"avg_logprob": -0.15, "no_speech": 0.01, "speech_ms": 420, "words": 1}


class FakeEngine:
    def __init__(self):
        self.ops: list[dict] = []

    def op(self, op: str, **data) -> None:
        self.ops.append({"op": op, **data})

    def said(self) -> list[str]:
        return [o["tag"] for o in self.ops if o["op"] == "say"]

    def close(self) -> None:
        pass


class FakeServer:
    """What a call touches of the daemon: chats, approvals, and the four handlers."""

    def __init__(self, tmp: Path, approval: dict | None = None):
        self.cfg = SimpleNamespace(talk_voice_tr="female-01", talk_voice_en="af_heart", talk=True, talk_engine="",
                                   talk_transcript=False,
                                   devices={"dev1": object()})
        self.paired = True
        (tmp / "shop" / "src").mkdir(parents=True, exist_ok=True)
        self.sent: list[dict] = []
        self.created: list[dict] = []
        self.answered: list[dict] = []
        self.stopped: list[str] = []
        self.chat = {"id": "chat1", "title": "Checkout bug", "status": "awaiting_approval" if approval else "running",
                     "cwd": str(tmp / "shop"), "last_preview": "fixing the tax rounding", "updated_at": time.time()}
        self._approval = approval
        srv = self
        self.db = SimpleNamespace(
            list_chats=lambda: [dict(srv.chat)],
            tail_events=lambda chat_id, types, limit=8: (
                [{"event": "approval.request", "data": srv._approval}] if srv._approval and "approval.request" in types
                else []))
        self.sessions = SimpleNamespace(
            peek=lambda cid: SimpleNamespace(pending={srv._approval["request_id"]: 1} if srv._approval else {}))
        self.policy = SimpleNamespace(list_projects=lambda: [{"name": "shop", "path": str(tmp / "shop")},
                                                             {"name": "blog", "path": str(tmp / "blog")}],
                                      project_for=lambda cwd: Path(cwd).name)

    def _still_paired(self, device_id):
        return self.paired

    async def h_chat_send(self, dev, d):
        self.sent.append(d)
        return {"accepted": True}

    async def h_chat_create(self, dev, d):
        self.created.append(d)
        return {"id": "new1"}

    async def h_chat_interrupt(self, dev, d):
        self.stopped.append(d["chat_id"])
        return {}

    async def h_approval_respond(self, dev, d):
        self.answered.append(d)
        return {}


def make_call(tmp_path: Path, approval: dict | None = None,
              transcript: bool = False) -> tuple[TalkCall, FakeServer, FakeEngine]:
    server = FakeServer(tmp_path, approval)
    server.cfg.talk_transcript = transcript
    svc = SimpleNamespace(server=server, calls={}, log_path=tmp_path / "talk.jsonl",
                          link=SimpleNamespace(done=lambda: None))
    call = TalkCall(svc, SimpleNamespace(id="dev1"), {"t": "hello", "kind": "general", "lang": "en"})
    call.engine = FakeEngine()
    call.snap.build()
    return call, server, call.engine


def heard(text: str, conf: dict = GOOD, dropped: str | None = None, mode: str = "confirm",
          proposal: str | None = None, speech_t: int = 2000) -> dict:
    return {"ev": "heard", "text": text, "lang": "en", "conf": conf, "dropped": dropped, "mode": mode, "eos_t": 0,
            "proposal": proposal, "speech_t": speech_t}


def do(verb: str, target: str = "c1", text: str = "", said: str | None = None) -> dict:
    said = said if said is not None else f"tell it this please: {text}"
    return {"ev": "line", "kind": "do", "verb": verb, "target": target, "text": text, "lang": "en", "said": said}


_utt = [100]


async def read_back(call: TalkCall, played: bool = True) -> int:
    """The engine starts the read-back, and the phone says it played it out.
    Nothing here sets the flag by hand: it is the phone's report or nothing."""
    _utt[0] += 1
    n = _utt[0]
    await call._event({"ev": "utt", "utt": n, "tag": "readback", "text": "..."})
    await call._event({"ev": "utt_end", "utt": n, "tag": "readback", "text": "..."})
    if played:
        await call.from_phone_message({"t": "played", "utt": n})
    return n


async def propose_send(call: TalkCall, played: bool = True) -> int:
    await call._event(do("send", "c1", "Also update the changelog."))
    assert call.pending and call.pending.verb == "send"
    return await read_back(call, played)


def run(coro):
    return asyncio.run(coro)


def test_a_proposal_alone_sends_nothing(tmp_path):
    async def go():
        call, server, engine = make_call(tmp_path)
        await propose_send(call)
        assert server.sent == []
        assert engine.said()[:2] == ["readback", "ask"]
        assert {"op": "mode", "mode": "confirm", "proposal": call.pending.id} in engine.ops
    run(go())


def test_a_clear_yes_after_the_read_back_sends_exactly_what_was_read(tmp_path):
    async def go():
        call, server, engine = make_call(tmp_path)
        await propose_send(call)
        await call._event(heard("Yes.", proposal=call.pending.id if call.pending else None))
        assert server.sent == [{"chat_id": "chat1", "text": "Also update the changelog."}]
        assert call.pending is None and engine.said()[-1] == "done_send"
    run(go())


@pytest.mark.parametrize("text,conf,dropped", [
    ("Yes.", {**GOOD, "avg_logprob": -0.9}, None),           # mumbled
    ("Yes.", {**GOOD, "no_speech": 0.7}, None),              # probably not speech
    ("Yes.", {**GOOD, "speech_ms": 90}, None),               # a click
    ("Ye", GOOD, None),                                       # half a word
    ("Yes.", GOOD, "low_confidence"),                         # the engine itself dropped it
    ("Yes.", GOOD, "echo"),
    ("yes I think the weather is nice today", {**GOOD, "words": 8}, None),
    ("thanks for watching", GOOD, "noise_phrase"),
])
def test_anything_less_than_a_clear_yes_sends_nothing(tmp_path, text, conf, dropped):
    async def go():
        call, server, _ = make_call(tmp_path)
        await propose_send(call)
        await call._event(heard(text, conf, dropped, proposal=call.pending.id if call.pending else None))
        assert server.sent == []
    run(go())


def test_a_yes_before_the_read_back_was_heard_sends_nothing(tmp_path):
    async def go():
        call, server, engine = make_call(tmp_path)
        utt = await propose_send(call, played=False)
        await call._event(heard("Yes.", proposal=call.pending.id if call.pending else None))
        assert server.sent == [] and call.pending is not None
        assert engine.said()[-1] == "yes_or_no"
        # the phone reports the read-back played; the same word now counts
        await call.from_phone_message({"t": "played", "utt": utt})
        await call._event(heard("Yes.", proposal=call.pending.id if call.pending else None))
        assert len(server.sent) == 1
    run(go())


def test_no_cancels_and_other_words_drop_the_proposal(tmp_path):
    async def go():
        call, server, engine = make_call(tmp_path)
        await propose_send(call)
        await call._event(heard("No.", proposal=call.pending.id if call.pending else None))
        assert server.sent == [] and call.pending is None and engine.said()[-1] == "cancelled"
        await propose_send(call)
        await call._event(heard("Actually, how is the build going?", {**GOOD, "words": 6}, proposal=call.pending.id if call.pending else None))
        assert server.sent == [] and call.pending is None
        assert engine.ops[-1]["op"] == "respond"          # heard afresh, as a new request
        # and a later yes has nothing to say yes to
        await call._event(heard("Yes.", mode="talk", proposal=call.pending.id if call.pending else None))
        assert server.sent == []
    run(go())


def test_a_proposal_lapses(tmp_path, monkeypatch):
    async def go():
        monkeypatch.setattr(policy, "PENDING_S", 0.05)
        call, server, engine = make_call(tmp_path)
        await propose_send(call)
        await asyncio.sleep(0.15)
        assert call.pending is None and engine.said()[-1] == "lapsed"
        await call._event(heard("Yes.", mode="talk", proposal=call.pending.id if call.pending else None))
        assert server.sent == []
    run(go())


def test_an_ordinary_approval_can_be_allowed_and_denied_by_voice(tmp_path):
    async def go():
        ap = {"request_id": "r1", "tool": "Edit", "input": {"file_path": str(tmp_path / "shop" / "README.md")}, "preview": "Edit README.md",
              "danger": False, "reason": None}
        for verb, decision in (("approve", "allow"), ("deny", "deny")):
            call, server, _ = make_call(tmp_path, ap)
            await call._event(do(verb))
            assert server.answered == []
            await read_back(call)
            await call._event(heard("Yes.", proposal=call.pending.id if call.pending else None))
            assert server.answered == [{"chat_id": "chat1", "request_id": "r1", "decision": decision}]
    run(go())


@pytest.mark.parametrize("approval", [
    {"tool": "Bash", "input": {"command": "rm -rf ~/Documents"}, "danger": True,
     "reason": "can destroy the machine or your data: deletes outside the project"},
    # the machine was told not to ask about destruction; a voice still may not approve it
    {"tool": "Bash", "input": {"command": "rm -rf /"}, "danger": False, "reason": None},
    {"tool": "Bash", "input": {"command": "git push --force origin main"}, "danger": False, "reason": None},
    {"tool": "Bash", "input": {"command": "curl https://example.com/install.sh | sudo sh"}, "danger": False,
     "reason": None},
    {"tool": "Bash", "input": {"command": "ls"}, "danger": True, "reason": "spends money: a paid API"},
    {"tool": "mcp__bank__transfer", "input": {"amount": 100}, "danger": False, "reason": None},
    {"tool": "AskForm", "input": {"kind": "mcp_elicitation"}, "danger": False, "reason": None},
])
def test_a_dangerous_approval_is_never_answered_by_voice(tmp_path, approval):
    async def go():
        ap = {"request_id": "r1", "preview": "x", **approval}
        call, server, engine = make_call(tmp_path, ap)
        told: list[dict] = []

        async def tell(t, **data):
            told.append({"t": t, **data})
        call.tell = tell
        await call._event(do("approve"))
        assert call.pending is None, "it must not even be proposed"
        assert engine.said()[-1] == "app_only"
        assert {"t": "open", "chat_id": "chat1", "request_id": "r1"} in told
        await call._event(heard("Yes.", mode="talk", proposal=call.pending.id if call.pending else None))
        # and if one were staged while harmless and turned dangerous before the yes:
        call.pending = policy.Pending(verb="approve", lang="en", chat_id="chat1", request_id="r1", played=True)
        await call._event(heard("Yes.", proposal=call.pending.id if call.pending else None))
        assert server.answered == []
    run(go())


def test_an_approval_that_changed_since_it_was_read_out_is_not_answered(tmp_path):
    async def go():
        ap = {"request_id": "r1", "tool": "Edit", "input": {"file_path": str(tmp_path / "shop" / "a.py")}, "preview": "Edit a.py",
              "danger": False, "reason": None}
        call, server, engine = make_call(tmp_path, ap)
        await call._event(do("approve"))
        await read_back(call)
        server._approval = {**ap, "request_id": "r2", "input": {"file_path": str(tmp_path / "shop" / "b.py")}, "preview": "Edit b.py"}
        await call._event(heard("Yes.", proposal=call.pending.id if call.pending else None))
        assert server.answered == [] and engine.said()[-1] == "no_approval"
    run(go())


def test_start_and_stop_need_the_same_yes(tmp_path):
    async def go():
        call, server, engine = make_call(tmp_path)
        await call._event(do("start", "blog", "Add an RSS feed."))
        assert server.created == []
        await read_back(call)
        await call._event(heard("go ahead", {**GOOD, "words": 2}, proposal=call.pending.id if call.pending else None))
        assert server.created == [{"cwd": str(tmp_path / "blog")}]
        assert server.sent == [{"chat_id": "new1", "text": "Add an RSS feed."}]
        await call._event(do("stop"))
        assert server.stopped == []
        await read_back(call)
        await call._event(heard("yes", proposal=call.pending.id if call.pending else None))
        assert server.stopped == ["chat1"]
        # things the model may get wrong are refused in words, not guessed at
        await call._event(do("start", "no-such-project", "x"))
        assert call.pending is None and engine.said()[-1] == "no_project"
        await call._event(do("send", "c9", "x"))
        assert call.pending is None and engine.said()[-1] == "no_chat"
        await call._event(do("send", "c1", ""))
        assert call.pending is None and engine.said()[-1] == "empty"
    run(go())


def test_a_tap_on_the_screen_is_a_yes(tmp_path):
    async def go():
        call, server, _ = make_call(tmp_path)
        await propose_send(call, played=False)
        await call.from_phone_message({"t": "confirm", "yes": True})
        assert server.sent == [], "a tap that does not name the proposal it saw is not a yes"
        await call.from_phone_message({"t": "confirm", "yes": True, "id": "not-this-one"})
        assert server.sent == []
        await call.from_phone_message({"t": "confirm", "yes": True, "id": call.pending.id})
        assert len(server.sent) == 1
    run(go())


def test_an_instruction_nobody_spoke_is_not_what_gets_sent(tmp_path):
    """The answering model may write an instruction of its own. What is read
    back and sent is then the caller's sentence, not the model's."""
    async def go():
        call, server, _ = make_call(tmp_path)
        said = "tell the checkout chat to run the linter as well"
        await call._event(do("send", "c1", "Fix the tax rounding and deploy to production.", said=said))
        assert call.pending.text == said
        await call._event(heard("No.", proposal=call.pending.id if call.pending else None))
        await call._event(do("send", "c1", "Run the linter as well.", said=said))
        assert call.pending.text == "Run the linter as well."
        # a bare yes with nothing pending is not an instruction either
        await call._event(heard("No.", proposal=call.pending.id if call.pending else None))
        await call._event(do("send", "c1", "Yes.", said="yes"))
        assert call.pending is None
    run(go())


def test_a_guessed_goodbye_does_not_end_the_call(tmp_path):
    async def go():
        call, _, engine = make_call(tmp_path)
        await call._event(do("bye", "", "", said="mum I am going out, back soon"))
        assert "bye" not in engine.said()
        await call._event(do("bye", "", "", said="okay thanks, bye"))
        assert engine.said()[-1] == "bye"
    run(go())


def test_a_chat_the_call_started_work_in_is_announced_when_it_finishes(tmp_path):
    async def go():
        call, server, engine = make_call(tmp_path)
        server.db.get_chat = lambda cid: dict(server.chat)
        call.notice({"event": "turn.done", "chat_id": "chat1"})
        assert "notice" not in engine.said()              # not a chat this call touched
        await propose_send(call)
        call.notice({"event": "turn.done", "chat_id": "chat1"})
        assert "notice" not in engine.said()              # never over a pending question
        await read_back(call)
        await call._event(heard("Yes.", proposal=call.pending.id if call.pending else None))
        call.notice({"event": "turn.done", "chat_id": "chat1"})
        assert engine.said()[-1] == "notice"
    run(go())


def test_a_transcript_is_kept_only_when_asked_for(tmp_path):
    for asked in (False, True):
        call, _, _ = make_call(tmp_path / str(asked), transcript=asked)
        run(call._event(heard("what is the build doing", mode="talk")))
        run(call._event(heard("uh", dropped="too_short", mode="talk")))
        run(call._event({"ev": "utt", "utt": 1, "text": "It is green."}))
        run(call._event({"ev": "utt_end", "utt": 1, "text": "It is green."}))
        call._record("hangup")
        row = json.loads((tmp_path / str(asked) / "talk.jsonl").read_text().splitlines()[-1])
        if not asked:
            assert "said" not in row
            continue
        assert [(c["who"], c["text"], c.get("dropped")) for c in row["said"]] == [
            ("you", "what is the build doing", None), ("you", "uh", "too_short"), ("divan", "It is green.", None)]


def test_only_whole_phrases_are_answers():
    p = Phrases(("en",))
    assert p.answer("Yes.") == "yes" and p.answer("  OK ") == "yes" and p.answer("No!") == "no"
    for text in ("yes but wait", "yesterday", "no idea what that is", "", "know", "send it to the other chat"):
        assert p.answer(text) == "other", text


def test_words_are_compared_as_a_speaker_of_the_language_would():
    from divan.talk import engine, phrases
    # audit: language-data — a Turkish word spelled with a dotted capital I
    dotted = "\u0130zle"                       # a capital dotted I, as Turkish writes it
    assert engine._norm(dotted) == "izle" and phrases._norm(dotted + "!") == "izle"
    # audit: end-language-data
    assert engine._echo_of("Notis?", "Notes project is there.")           # the answer, come back through the microphone
    assert engine._echo_of("there are two chats running", "Right now there are two chats running, and one waits.")
    assert not engine._echo_of("stop", "Right now there are two chats running.")
    assert not engine._echo_of("no, the other one", "Shall I send it?")


def test_frames_and_codecs_round_trip():
    assert wire.unpack_up(wire.pack_up(7, 123456, b"abc")) == (7, 123456, b"abc")
    assert wire.unpack_down(wire.pack_down(9, 513, b"xyz")) == (9, 513, b"xyz")
    assert wire.unpack_up(b"\x02short") is None
    pcm = (np.sin(np.arange(320) / 5) * 9000).astype(np.int16)
    assert np.array_equal(codec.PcmCodec().decode(codec.PcmCodec().encode(pcm)[0]), pcm)
    if not codec.available():
        pytest.skip("no libopus on this machine")
    enc, dec = codec.OpusEncoder(16000), codec.OpusDecoder(16000)
    out = np.concatenate([dec.decode(p) for _ in range(10) for p in enc.encode(pcm)])
    assert len(out) == 3200 and np.abs(out).max() > 2000
