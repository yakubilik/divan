"""The caller is not cut off: an answer is held until a real pause.

The end-of-turn model called nearly every clause end of a long spoken thought
finished, so a call answered after 300 ms of silence, in the middle of what
the owner was saying (call 5c364f8a857e: all eight turns). The turn is still
committed early, so the words and the answer are being worked on, but no
sound of the answer leaves before the hold; speech inside it drops the answer
unheard and the turn goes on as one; a caller who keeps being cut off gets a
longer hold, kept for the next call; and a trailing phrase of several words
keeps the long wait.
"""
from __future__ import annotations

import asyncio
import json
import os
import stat
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from divan import tools
from divan.talk import engine as engine_mod
from divan.talk import hold as holds
from divan.talk import models, wire
from divan.talk.phrases import Phrases
from divan.talk.service import TalkCall
from divan.talk.talker import Talker
from test_talk_policy import GOOD, FakeEngine, FakeServer, FakeTalker

FIRST = "Book the flight."
WHOLE = "Book the flight to Rome on Friday."


class _Switch:
    """Voice activity on command: loud while `on`, silent otherwise."""
    WINDOW = 512
    on = False

    def reset(self):
        pass

    def prob(self, window):
        return 1.0 if _Switch.on else 0.0


class _Stt:
    """Hears the first half in a short clip, all of it in a long one."""

    def __init__(self, text=None):
        self.text = text

    def hear(self, pcm, langs, prefer, hints):
        text = self.text or (FIRST if len(pcm) < 1.5 * models.RATE else WHOLE)
        return models.Heard(text, "en", -0.2, 0.0, 1.0, 10)


class Phone:
    """One call on a real `Line`, with the daemon played by the test: every
    turn it is told of is answered at once, so the answer is ready long
    before the hold is up. Everything the line sends is kept in order, the
    audio with the audio clock at which it left."""

    def __init__(self, stt=None, turn_p=0.97, **cfg):
        self.log: list[tuple[str, object, int]] = []
        e = engine_mod.Engine(0)
        e.stt, e.turn = stt or _Stt(), SimpleNamespace(complete=lambda audio: turn_p)
        self.line = engine_mod.Line(e, self._send, {"call": "t", "lang": "en", "codec": "pcm16", **cfg})
        self.line._synth = self._synth
        self.frame = (np.ones(320) * 3000).astype("<i2").tobytes()
        self.t = 0

    def _send(self, data: bytes) -> None:
        if data[4] == wire.J:
            ev = json.loads(data[5:])
            self.log.append(("ev", ev, self.line._now_t()))
            if ev.get("ev") == "heard" and not ev.get("dropped"):
                asyncio.get_running_loop().call_soon(self.line.op, {"op": "reply", "n": ev["n"], "lang": "en",
                                                                    "text": "Sure, it is booked.", "done": True})
        elif data[4] == wire.A_DOWN:
            self.log.append(("audio", None, self.line._now_t()))

    @staticmethod
    def _synth(text, lang, cancel):
        out: asyncio.Queue = asyncio.Queue()
        out.put_nowait(np.full(4800, 0.1, np.float32))
        out.put_nowait(None)
        return out

    async def sound(self, seconds: float, on: bool, each=None) -> None:
        _Switch.on = on
        for _ in range(int(round(seconds * 50))):
            self.line.feed(self.t, self.frame)
            self.t += 20
            await asyncio.sleep(0.004)
            if each:
                each()

    def events(self, name: str) -> list[dict]:
        return [ev for kind, ev, _ in self.log if kind == "ev" and ev.get("ev") == name]

    def first(self, name: str) -> int:
        """Where in the log the first `name` is (the first audio for "audio")."""
        for i, (kind, ev, _) in enumerate(self.log):
            if (kind == "audio" and name == "audio") or (kind == "ev" and ev.get("ev") == name):
                return i
        return -1


@pytest.fixture
def vad(monkeypatch):
    monkeypatch.setattr(models, "Vad", _Switch)


# ── 1 · a pause inside the hold is not the end of the turn ───────────────
def test_a_caller_who_pauses_and_goes_on_is_answered_once_for_the_whole_sentence(vad):
    async def go():
        phone = Phone()
        await phone.sound(0.8, True)
        await phone.sound(0.4, False)          # long enough to commit, not to be answered
        assert phone.first("audio") == -1
        await phone.sound(0.8, True)
        await phone.sound(2.0, False)
        await asyncio.sleep(0.1)
        phone.line.close()
        return phone
    phone = asyncio.run(go())
    # The first half is still handed on early, so that its answer is being
    # written during the pause; it is retracted when the caller goes on, and
    # what stands for the daemon to answer is one turn with all the words.
    retracted = {ev["n"] for ev in phone.events("retract")}
    heard = [ev for ev in phone.events("heard") if not ev.get("dropped") and ev["n"] not in retracted]
    assert len(heard) == 1, f"one turn, not two: {phone.events('heard')}"
    assert heard[0]["text"] == WHOLE and heard[0]["merges"] in retracted
    assert len(phone.events("utt")) == 1, "one answer is spoken, to the whole"
    first_audio = phone.first("audio")
    assert first_audio > phone.log.index(next(x for x in phone.log if x[1] is heard[0])), \
        "no answer was heard before the caller had finished"
    assert phone.first("retract") != -1 and phone.first("flush") == -1, "the dropped answer is dropped silently"
    assert first_audio > phone.first("settled")
    # the turn log says what was held, and that the turn was merged
    turn = phone.events("utt")[0]["turn"]
    assert turn["merged"] == 1 and turn["hold_ms"] == holds.HOLD_MS + holds.HOLD_STEP_MS
    assert phone.events("hold_ms") == [{"ev": "hold_ms", "ms": holds.HOLD_MS + holds.HOLD_STEP_MS,
                                        "why": "resumed", "cutoffs": 1}]


# ── 1b · a caller who speaks for longer than the recogniser takes at once ──
class _Clips:
    """Writes down which clip it was given, by its length."""

    def __init__(self, fail: int | None = None):
        self.clips: list[int] = []
        self.fail = fail

    def hear(self, pcm, langs, prefer, hints):
        self.clips.append(len(pcm))
        if len(self.clips) == self.fail:
            raise RuntimeError("the recogniser fell over")
        return models.Heard(f"part {len(self.clips)} of it", "en", -0.2, 0.0, 1.0, 10)


async def speak_long(phone: Phone, seconds: float) -> None:
    """Unbroken speech, as fast as it can be fed."""
    _Switch.on = True
    for i in range(int(seconds * 50)):
        phone.line.feed(phone.t, phone.frame)
        phone.t += 20
        if i % 50 == 0:
            await asyncio.sleep(0.002)


def test_a_caller_is_not_answered_in_the_middle_of_a_long_sentence(vad):
    """Half a minute of speech used to end the turn wherever it was: "you were
    cut off in the middle of your sentence", said the answer to it."""
    async def go():
        phone = Phone(stt=(stt := _Clips()))
        await speak_long(phone, 40)
        assert not phone.events("heard") and phone.first("audio") == -1, "nothing is answered while they speak"
        await phone.sound(0.4, False)
        await speak_long(phone, 3)              # and going on inside the hold loses none of it
        await phone.sound(2.5, False)
        phone.line.close()
        return phone, stt
    phone, stt = asyncio.run(go())
    gone = {ev["n"] for ev in phone.events("retract")}
    heard = [ev for ev in phone.events("heard") if ev["n"] not in gone]
    assert len(heard) == 1 and len(phone.events("utt")) == 1, "one turn, answered once"
    assert heard[0]["text"].startswith("part 1 of it part ") and not heard[0]["dropped"], heard
    assert heard[0]["conf"]["speech_ms"] > 40_000
    assert max(stt.clips) <= 30 * models.RATE, "no clip is longer than the recogniser takes"


def test_a_long_turn_with_a_part_nobody_could_read_is_not_answered_as_if_whole(vad):
    async def go():
        phone = Phone(stt=_Clips(fail=1))
        await speak_long(phone, 32)
        await phone.sound(2.5, False)
        phone.line.close()
        return phone
    heard = asyncio.run(go()).events("heard")
    assert [ev["dropped"] for ev in heard] == ["lost"]


def test_a_long_turn_is_cut_where_the_caller_was_quietest(vad):
    async def go():
        line = Phone().line
        n = engine_mod.MAX_UTT_S * 1000 // engine_mod.WIN_MS
        line.phase, line.utt = "speech", [np.full(512, i, np.float32) for i in range(n)]
        line.loud = [0.9] * n
        line.loud[n - 60:n - 57] = [0.4, 0.36, 0.4]     # a breath, two seconds back
        line._part()
        kept = int(line.utt[0][0])
        assert len(line.utt) == len(line.loud) == n - kept
        line.close()
        return n - kept
    assert asyncio.run(go()) == 58, "in the middle of the breath, and what follows it is kept"


# ── 1c · the call's own voice is not the caller's words ──────────────────
def test_what_the_call_said_is_taken_off_the_head_of_what_was_heard_over_it():
    past = engine_mod._past_echo
    assert past("I'm listening. What is new?", "I'm listening.") == "What is new?"
    assert past("The tests are green now. Good, deploy it.", "Two chats. The tests are green now.") == "Good, deploy it."
    # the caller's own words stay, whatever they share with the answer
    for heard, spoken in (("Yes. Do it.", "Shall I say yes. Or no?"), ("What is new?", "I'm listening."),
                          ("Two chats. Which?", "There are two chats."), ("I'm listening.", "I'm listening."),
                          ("Push to main. Then tell me.", "I will not push to main."),
                          ("Delete the logs. Not the new ones.", "Shall I delete the logs?")):
        assert past(heard, spoken) == heard


def test_a_greeting_the_microphone_caught_is_not_part_of_the_first_sentence(vad):
    async def go():
        phone = Phone(stt=_Stt("I'm listening. Book the flight to Rome on Friday."))
        phone.line.say("I'm listening.", "en", "greeting")
        await asyncio.sleep(0.05)
        await phone.sound(1.0, True)
        await phone.sound(0.4, False)
        await phone.sound(0.8, True)            # the whole is recognised again, echo and all
        await phone.sound(2.0, False)
        phone.line.close()
        return phone
    phone = asyncio.run(go())
    texts = [ev["text"] for ev in phone.events("heard")]
    assert len(texts) == 2 and set(texts) == {"Book the flight to Rome on Friday."}, texts


# ── 2 · a finished sentence is answered after the hold, not before ───────
def test_a_finished_sentence_is_heard_only_after_the_hold_and_then_at_once(vad):
    async def go():
        phone = Phone(stt=_Stt(FIRST), turn_p=0.98)
        await phone.sound(0.8, True)
        await phone.sound(2.0, False)
        await asyncio.sleep(0.1)
        phone.line.close()
        return phone
    phone = asyncio.run(go())
    heard = phone.events("heard")
    assert len(heard) == 1 and heard[0]["hold_ms"] == holds.HOLD_MS
    eos = heard[0]["eos_t"]
    committed_after = [t for kind, ev, t in phone.log if kind == "ev" and ev.get("ev") == "heard"][0] - eos
    assert committed_after < 500, "still committed early: the answer is asked for at once"
    audio = [t - eos for kind, _, t in phone.log if kind == "audio"]
    assert audio, "the answer is heard once the hold is reached"
    assert holds.HOLD_MS <= audio[0] <= holds.HOLD_MS + 250, audio[0]
    turn = phone.events("utt")[0]["turn"]
    assert turn["hold_ms"] == holds.HOLD_MS and turn["merged"] == 0 and turn["held_ms"] > 0


# ── 3 · the model sees the merged turn once ──────────────────────────────
CLI = '''#!{python}
import json, sys
conv, waiting = [], None
def out(m):
    sys.stdout.write(json.dumps(m) + "\\n"); sys.stdout.flush()
def save():
    open({dump!r}, "w").write(json.dumps(conv))
for line in sys.stdin:
    m = json.loads(line)
    if m.get("type") == "control_request":
        req, rid, resp = m["request"], m["request_id"], {{}}
        if req["subtype"] == "interrupt" and waiting:
            conv.append({{"role": "user", "uuid": "i", "content": "[Request interrupted by user]"}})
            waiting = None
            out({{"type": "result", "subtype": "error_during_execution", "is_error": True, "result": ""}})
        elif req["subtype"] == "rewind_conversation":
            ids = [c["uuid"] for c in conv]
            if req["target_message_uuid"] in ids:
                del conv[ids.index(req["target_message_uuid"]):]
                waiting, resp = None, {{"rewound": True}}
            else:
                resp = {{"rewound": False, "reason": "target_not_found"}}
        out({{"type": "control_response", "response": {{"subtype": "success", "request_id": rid, "response": resp}}}})
        save()
        continue
    said = m["message"]["content"]
    conv.append({{"role": "user", "uuid": m.get("uuid"), "content": said}})
    if said.endswith({first!r}) and {slow!r}:
        waiting = m.get("uuid")            # still being written when the caller goes on
    else:
        answer = "SAY Booked." if said.endswith({first!r}) else "SAY Rome, Friday: done."
        conv.append({{"role": "assistant", "uuid": "a", "content": answer}})
        out({{"type": "stream_event", "event": {{"type": "content_block_delta",
             "delta": {{"type": "text_delta", "text": answer}}}}}})
        out({{"type": "result", "subtype": "success", "is_error": False, "result": answer}})
    save()
'''


def _heard(text: str, n: int, merges=None) -> dict:
    return {"ev": "heard", "text": text, "lang": "en", "conf": GOOD, "dropped": None, "mode": "talk", "n": n,
            "eos_t": 0, "speech_t": 0, "proposal": None, "hold_ms": holds.HOLD_MS, "merges": merges}


@pytest.mark.parametrize("slow", [True, False], ids=["answer-in-flight", "answer-written"])
def test_the_model_is_sent_the_merged_turn_as_one_message_and_not_the_half_before(tmp_path, monkeypatch, slow):
    dump = tmp_path / "conversation.json"
    cli = tmp_path / "claude"
    cli.write_text(CLI.format(python=sys.executable, dump=str(dump), first="SAID: " + FIRST, slow=slow))
    cli.chmod(cli.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr(tools, "find_cli", lambda name: str(cli))

    async def _written(ready):
        for _ in range(500):
            if dump.exists():
                try:
                    conv = json.loads(dump.read_text())
                except ValueError:
                    conv = []
                if ready(conv):
                    return conv
            await asyncio.sleep(0.02)
        raise AssertionError(f"the conversation never got there: {dump.read_text() if dump.exists() else None}")

    async def go():
        call, server, engine = _call(tmp_path)
        call.talker = Talker("rules", dict(os.environ))
        await call.talker.start()
        await call._event(_heard(FIRST, 5))
        before = await _written(lambda c: any(m["role"] == "user" for m in c))   # asked at once, ahead of the hold
        if not slow:
            await _written(lambda c: any(m["role"] == "assistant" for m in c))
        await call._event({"ev": "retract", "n": 5})     # the caller went on inside the hold
        await call._event(_heard(WHOLE, 9, merges=5))
        await _written(lambda c: any(m["role"] == "assistant" and "Rome" in m["content"] for m in c))
        # The fake CLI saves the conversation as it prints its answer, so the call may
        # still be reading that answer when the file shows it: it is waited for too.
        for _ in range(500):
            if any(o["op"] == "reply" and o.get("done") and "Rome" in o.get("text", "") for o in engine.ops):
                break
            await asyncio.sleep(0.02)
        rewinds = call.talker.rewinds
        await call.talker.close()
        return before, json.loads(dump.read_text()), engine, rewinds
    before, conv, engine, rewinds = asyncio.run(go())
    assert [c["content"].endswith("SAID: " + FIRST) for c in before if c["role"] == "user"] == [True]
    users = [c["content"] for c in conv if c["role"] == "user"]
    assert len(users) == 1, users
    assert users[0].endswith("SAID: " + WHOLE) and users[0].startswith("STATE"), \
        "the state the removed message carried goes with the one that replaces it"
    assert [c["content"] for c in conv if c["role"] == "assistant"] == ["SAY Rome, Friday: done."]
    assert rewinds == 1
    assert [o["text"] for o in engine.ops if o["op"] == "reply" and o.get("done")][-1] == "Rome, Friday: done."


def test_nothing_is_done_for_words_the_caller_went_on_from(tmp_path):
    """An action written to the first half waits for the turn to stand; the
    caller went on, so it is never taken."""
    async def go():
        call, server, engine = _call(tmp_path)
        call.talker.answer = "DO send c1 | book the flight"
        await call._event(_heard(FIRST, 5))
        await asyncio.sleep(0.05)
        assert not server.sent, "not before the hold is up"
        await call._event({"ev": "retract", "n": 5})
        await asyncio.sleep(0.05)
        assert not server.sent
        call.talker.answer = "DO send c1 | Book the flight to Rome on Friday."
        await call._event(_heard(WHOLE, 9, merges=5))
        await asyncio.sleep(0.05)
        assert not server.sent
        await call._event({"ev": "settled", "n": 9})
        await asyncio.sleep(0.05)
        return server
    server = asyncio.run(go())
    assert [d["text"] for d in server.sent] == [WHOLE]


# ── 4 · a trailing phrase of several words ───────────────────────────────
def test_a_sentence_that_ends_on_a_trailing_phrase_of_several_words_waits_the_long_wait(vad):
    async def go():
        line = engine_mod.Line(engine_mod.Engine(0), lambda data: None,
                               {"call": "t", "lang": "en", "codec": "pcm16",
                                "trailing": Phrases(("en",)).trailing() + ["or else"]})
        out = {}
        for text in ("I want to book it as well as", "Book it, or else", "Book it and", "Book the flight.",
                     "I am as well"):
            line.phase, line.heard, line.turn_p = "pause", models.Heard(text, "en", -0.2, 0.0, 1.0, 10), 0.98
            line.utt, line.speech_windows = [np.zeros(512, np.float32)], 30
            line.sil = engine_mod.SHORT_WINDOWS
            line._maybe_commit()
            short = line.phase == "idle"
            line.sil = engine_mod.LONG_WINDOWS
            line._maybe_commit()
            out[text] = (short, line.phase == "idle")
            line.pend = None
            line.release.set()
        line.close()
        return out
    out = asyncio.run(go())
    assert out["I want to book it as well as"] == (False, True), "a phrase of three words, high turn_p: long wait"
    assert out["Book it, or else"] == (False, True)
    assert out["Book it and"] == (False, True), "single words still do"
    assert out["Book the flight."] == (True, True)
    assert out["I am as well"] == (True, True), "only the whole phrase counts"


# ── 5 · the hold is the caller's own ─────────────────────────────────────
def test_the_hold_grows_by_steps_up_to_its_cap_and_decays_without_cut_offs():
    ms, seen = holds.HOLD_MS, []
    for _ in range(6):
        ms = holds.grow(ms)
        seen.append(ms)
    assert seen == [1100, 1300, 1500, 1600, 1600, 1600]
    assert holds.after_call(1600, cutoffs=2) == 1600
    assert holds.after_call(1600, cutoffs=0) == 1600 - holds.HOLD_DECAY_MS
    assert holds.after_call(holds.HOLD_MS, cutoffs=0) == holds.HOLD_MS, "never below where it began"
    assert holds.clamp("rubbish") == holds.HOLD_MS and holds.clamp(99999) == holds.HOLD_MAX_MS


def test_a_barge_in_soon_after_an_answer_to_a_few_words_is_a_cut_off(vad):
    async def go(asked_ms):
        phone = Phone(stt=_Stt("No wait, I meant Monday."))
        phone.line.speaking = {"utt": 3, "text": "Sure, it is booked.", "until": time.monotonic() + 30,
                               "first": time.monotonic(), "asked_ms": asked_ms}
        await phone.sound(0.6, True)
        await phone.sound(0.6, False)
        phone.line.close()
        return phone
    soon = asyncio.run(go(700))
    assert soon.first("flush") != -1
    assert soon.events("hold_ms") == [{"ev": "hold_ms", "ms": 1100, "why": "barged", "cutoffs": 1}]
    assert soon.line.hold_ms == 1100
    late = asyncio.run(go(6000))                          # a long question answered and spoken over: no cut-off
    assert late.events("hold_ms") == [] and late.line.hold_ms == holds.HOLD_MS


def _call(tmp_path: Path, store=None) -> tuple[TalkCall, FakeServer, FakeEngine]:
    server = FakeServer(tmp_path)
    svc = SimpleNamespace(server=server, calls={}, log_path=tmp_path / "talk.jsonl", hold=store,
                          link=SimpleNamespace(done=lambda: None))
    call = TalkCall(svc, SimpleNamespace(id="dev1"), {"t": "hello", "kind": "general", "lang": "en"})
    call.engine, call.talker = FakeEngine(), FakeTalker()
    call.snap.build()
    return call, server, call.engine


def test_the_hold_is_kept_for_the_owners_next_call_and_lets_down_without_cut_offs(tmp_path, monkeypatch):
    monkeypatch.setenv("DIVAN_HOME", str(tmp_path / "home"))
    store = holds.HoldStore(Path(os.environ["DIVAN_HOME"]))

    async def a_call(cutoffs: int, turn: dict | None = None) -> TalkCall:
        call, _, _ = _call(tmp_path, store)
        ms = call.hold_ms
        for i in range(cutoffs):
            ms = holds.grow(ms)
            await call._event({"ev": "hold_ms", "ms": ms, "why": "resumed", "cutoffs": i + 1})
        if turn:
            await call._event({"ev": "utt", "utt": 1, "turn": turn})
        await call.end("hangup")
        return call

    async def go():
        first = await a_call(2, {"n": 9, "silence_ms": 320, "hold_ms": 1100, "merged": 1, "held_ms": 140})
        assert first.hold_start == holds.HOLD_MS and first.hold_ms == 1300
        assert store.path.is_relative_to(tmp_path / "home")
        second = await a_call(0)
        assert second.hold_start == 1300, "remembered for the next call"
        third = await a_call(5)
        assert third.hold_ms == holds.HOLD_MAX_MS
        starts = []
        for _ in range(3):
            starts.append((await a_call(0)).hold_start)
        return starts
    starts = asyncio.run(go())
    assert starts == [1600, 1550, 1500], "slowly, call by call"
    row = json.loads((tmp_path / "talk.jsonl").read_text().splitlines()[0])
    assert row["merges"] == 0 and row["cutoffs"] == 2 and row["hold_ms_start"] == 900 and row["hold_ms"] == 1300
    assert row["turn_log"][0]["hold_ms"] == 1100 and row["turn_log"][0]["merged"] == 1


def test_the_engine_is_told_the_owners_hold_when_the_call_opens(tmp_path, monkeypatch):
    from divan.talk import service
    store = holds.HoldStore(tmp_path / "home")
    store.save(1300, cutoffs=1)
    opened = []

    class _Talker:
        def __init__(self, system, env):
            pass

        async def start(self):
            await asyncio.sleep(0.05)
            raise RuntimeError("stop here")

        async def close(self):
            pass
    monkeypatch.setattr(service, "Talker", _Talker)

    async def go():
        call, server, _ = _call(tmp_path, store)
        server._account = lambda account_id, provider: SimpleNamespace(env=lambda: {})

        async def open_(cfg):
            opened.append(cfg)
            raise RuntimeError("no engine here")
        call.svc.link = SimpleNamespace(open=open_, done=lambda: None)
        with pytest.raises(RuntimeError):
            await call.start()
    asyncio.run(go())
    assert opened[0]["hold_ms"] == 1300


def test_muting_right_after_speaking_or_during_a_hold_still_plays_the_answer(vad, monkeypatch):
    monkeypatch.setattr(engine_mod, "QUIET_GAP_S", 0.05)

    async def wait_for(pred, limit: float = 2.5) -> None:
        deadline = time.monotonic() + limit
        while time.monotonic() < deadline:
            if pred():
                return
            await asyncio.sleep(0.03)

    async def go():
        phone = Phone(stt=_Stt("What chats are running?"), turn_p=0.98)
        phone2 = Phone(stt=_Stt("   "), turn_p=0.98)
        try:
            # The caller speaks and taps Mute right after the last word: no silent frames follow.
            await phone.sound(0.6, True)
            await wait_for(lambda: phone.first("audio") != -1)
            assert len(phone.events("heard")) == 1
            assert len(phone.events("settled")) == 1
            assert phone.first("audio") != -1, "the answer plays while the caller stays muted"

            # Muting while an answer is held on a brief noise burst releases the hold instead of freezing it.
            phone2.line.speaking = {"utt": 4, "text": "Two chats are running.", "until": time.monotonic() + 30}
            await phone2.sound(0.3, True)
            assert phone2.line.held is True and not phone2.line.gate.is_set()
            await wait_for(lambda: bool(phone2.events("resume")))
            assert phone2.line.held is False and phone2.line.gate.is_set()
            assert phone2.events("resume"), "the held answer resumes once wall-clock silence follows"
        finally:
            phone.line.close()
            phone2.line.close()

    asyncio.run(go())


def test_unspoken_and_retracted_utterances_emit_no_caption_and_leave_no_speaking_window(tmp_path, vad):
    async def go():
        phone = Phone()
        await phone.sound(0.8, True)
        await phone.sound(0.4, False)
        await phone.sound(0.8, True)
        await phone.sound(2.0, False)
        await asyncio.sleep(0.05)
        phone.line.close()
        unspoken = [ev for ev in phone.events("utt_end") if not ev.get("spoke")]
        assert unspoken and all(ev["text"] == "" for ev in unspoken)

        # Nor does an utterance whose synthesis produced no audio leave phantom captions or a 30 s speaking deadline.
        events: list[dict] = []
        e = engine_mod.Engine(0)
        line = engine_mod.Line(e, lambda d: events.append(json.loads(d[5:])) if d[4] == wire.J else None,
                               {"call": "t", "lang": "en", "codec": "pcm16"})
        line.say("Silent voice.", "en")
        await asyncio.sleep(0.05)
        assert line._is_speaking() is False
        ends = [ev for ev in events if ev.get("ev") == "utt_end"]
        assert len(ends) == 1 and ends[0]["text"] == "" and ends[0]["spoke"] is False
        line.close()

        # And TalkCall sends no Divan caption or transcript entry for that unspoken utt_end.
        call, server, _ = _call(tmp_path)
        call.said = []
        told: list[dict] = []

        async def tell(t, **data):
            told.append({"t": t, **data})
            if t == "caption" and (data.get("final") or data.get("dropped")):
                call.said.append(data)

        call.tell = tell
        await call._event(ends[0])
        assert not [m for m in told if m["t"] == "caption"] and call.said == []

    asyncio.run(go())
