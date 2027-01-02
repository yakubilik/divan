"""Dictation on the call's audio path (talk/dictation.py), with no model loaded.

The voice activity model is replaced by loudness and Whisper by a function of
the audio's length, so what is held here is the engine's timing and order:
previews while speaking, a final at each pause that reuses the recognition
started at the pause, finals in the order spoken, `end` closing the phrase
being said at once, and nothing heard over silence. Then the daemon's side:
`mode: "dictate"` on `/talk` opens a dictation, never a call, and passes the
engine's words to the phone.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from divan.talk import dictation as dict_mod
from divan.talk import enginelink, models, wire

RATE = models.RATE
FRAME = RATE // 50                     # 20 ms, what the phone sends


class LoudVad:
    """Speech is anything loud: what Silero would say about a tone."""

    WINDOW = models.Vad.WINDOW

    def reset(self) -> None:
        pass

    def prob(self, window: np.ndarray) -> float:
        return 1.0 if float(np.abs(window).max()) > 0.1 else 0.0


class FakeStt:
    """Words from the length of the audio: one word per 320 ms, so a longer
    clip of the same phrase reads as more of it, as a preview does."""

    def __init__(self, text: str = "one two three four five six seven eight nine ten eleven twelve",
                 whole: bool = False):
        self.words, self.whole = text.split(), whole
        self.calls: list[tuple[int, str | None]] = []

    def hear(self, pcm, langs, prefer, hints):
        self.calls.append((len(pcm), (hints or {}).get(prefer)))
        n = len(self.words) if self.whole else max(1, len(pcm) * 1000 // RATE // 320)
        return models.Heard(" ".join(self.words[:n]), prefer, -0.2, 0.01, 1.2, 5)


class FakeGpu:
    """Runs each job on the next turn of the loop, as the GPU thread would
    hand it back, and keeps the priorities it was given."""

    def __init__(self):
        self.prios: list[int] = []

    def submit(self, prio, fn, *args, alive=None):
        self.prios.append(prio)
        loop = asyncio.get_running_loop()
        fut = loop.create_future()

        def run():
            if not fut.cancelled():
                fut.set_result(fn(*args) if alive is None or alive() else None)
        loop.call_soon(run)
        return fut


def make(monkeypatch, stt: FakeStt | None = None, noise=()):
    monkeypatch.setattr(models, "Vad", LoudVad)
    sent: list[dict] = []

    def send(data: bytes) -> None:
        kind, payload = data[4], data[5:]
        assert kind == wire.J
        sent.append(json.loads(payload))
    engine = SimpleNamespace(gpu=FakeGpu(), stt=stt or FakeStt())
    d = dict_mod.Dictation(engine, send, {"call": "t", "lang": "en", "langs": ["en"], "codec": "pcm16",
                                          "hint": "Divan", "noise": list(noise)})
    return d, sent, engine


async def stream(d, pattern: list[tuple[float, bool]]) -> None:
    """Feed `pattern` (seconds, loud?) as the phone would, 20 ms at a time,
    giving the loop a turn after each frame so recognitions come back while
    the audio goes on, as they do on the real thing."""
    t = getattr(d, "_test_t", 0)
    for seconds, loud in pattern:
        for _ in range(int(seconds * 50)):
            pcm = (np.sin(np.arange(FRAME) / 3.0) * (12000 if loud else 30)).astype(np.int16)
            d.feed(t, pcm.tobytes())
            t += 20
            await asyncio.sleep(0)
    d._test_t = t


async def settle():
    for _ in range(20):
        await asyncio.sleep(0)


def names(sent):
    return [m["ev"] for m in sent]


def test_words_appear_while_speaking_and_a_pause_makes_them_final(monkeypatch):
    async def go():
        d, sent, engine = make(monkeypatch)
        await stream(d, [(0.3, False), (2.0, True)])
        await settle()
        interims = [m for m in sent if m["ev"] == "interim"]
        assert len(interims) >= 2, "a preview every half second of speech"
        assert all(m["n"] == 1 for m in interims)
        lens = [len(m["text"].split()) for m in interims]
        assert lens == sorted(lens), "a newer preview never shows less than an older one"
        assert "final" not in names(sent), "nothing is final while the person is still talking"
        await stream(d, [(0.6, False)])
        await settle()
        finals = [m for m in sent if m["ev"] == "final"]
        assert len(finals) == 1 and finals[0]["n"] == 1 and finals[0]["text"]
        assert finals[0]["dropped"] is None
        assert isinstance(finals[0]["eos_t"], int) and 2200 <= finals[0]["eos_t"] <= 2400, \
            "the end of speech on the phone's own clock"
    asyncio.run(go())


def test_the_final_is_the_recognition_started_at_the_pause(monkeypatch):
    """Recognition starts after 64 ms of silence. If the pause holds, that is
    the final: the phrase is not heard a second time, which is what puts the
    words on screen well inside a second of the last one."""
    async def go():
        d, sent, engine = make(monkeypatch)
        await stream(d, [(0.2, False), (1.0, True), (0.6, False)])
        await settle()
        finals = [m for m in sent if m["ev"] == "final"]
        assert len(finals) == 1
        final_jobs = [p for p in engine.gpu.prios if p == dict_mod.FINAL]
        assert len(final_jobs) == 1, f"one final recognition, got {engine.gpu.prios}"
        assert all(p in (dict_mod.FINAL, dict_mod.PREVIEW) for p in engine.gpu.prios)
    asyncio.run(go())


def test_speech_after_a_short_pause_continues_the_same_phrase(monkeypatch):
    async def go():
        d, sent, engine = make(monkeypatch)
        await stream(d, [(0.2, False), (0.8, True), (0.15, False), (0.8, True), (0.6, False)])
        await settle()
        finals = [m for m in sent if m["ev"] == "final"]
        assert [f["n"] for f in finals] == [1], "a 150 ms breath does not close a phrase"
        assert finals[0]["speech_ms"] >= 1500
    asyncio.run(go())


def test_finals_go_out_in_the_order_spoken_and_carry_what_was_said(monkeypatch):
    async def go():
        d, sent, engine = make(monkeypatch)
        await stream(d, [(0.2, False), (0.9, True), (0.6, False), (0.9, True), (0.6, False), (0.9, True)])
        d.op({"op": "end"})
        await settle()
        finals = [m for m in sent if m["ev"] == "final"]
        assert [f["n"] for f in finals] == [1, 2, 3]
        assert names(sent)[-1] == "done" and sent[-1]["phrases"] == 3
        # Each phrase after the first is recognised with what came before as Whisper's prompt.
        prompts = [p for _, p in engine.stt.calls]
        assert prompts[0] == "Divan"
        assert any(p and p.startswith("Divan ") and finals[0]["text"] in p for p in prompts[1:])
    asyncio.run(go())


class MumbledStt(FakeStt):
    """Whisper over speech it cannot make out: with something already said in
    its prompt it answers that, and with none, what it can."""

    def hear(self, pcm, langs, prefer, hints):
        prompt = hints[prefer]
        first = not self.calls
        self.calls.append((len(pcm), prompt))
        text = "We test on Friday." if first or prompt != "Divan" else self.alone
        return models.Heard(text, prefer, -0.05, 0.0, 0.8, 5)


@pytest.mark.parametrize("alone, written", [
    ("Shall we eat?", ["We test on Friday.", "Shall we eat?", "Shall we eat?"]),
    ("We test on Friday.", ["We test on Friday."] * 3),
])
def test_a_sentence_only_the_prompt_repeats_is_not_written_again(monkeypatch, alone, written):
    """A room's conversation ended in one sentence written twenty times
    (24 Dec 2026). The same sentence said twice is still written twice."""
    async def go():
        stt = MumbledStt()
        stt.alone = alone
        d, sent, engine = make(monkeypatch, stt=stt)
        await stream(d, [(0.2, False), *[(0.3, True), (0.6, False)] * 3])
        await settle()
        assert [m["text"] for m in sent if m["ev"] == "final"] == written
        prompts = [p for _, p in stt.calls if p != "Divan"]
        assert prompts and all(p.count("We test on Friday.") == 1 for p in prompts), "nor does the prompt repeat it"
    asyncio.run(go())


def test_a_short_word_inside_a_longer_phrase_is_not_an_echo():
    said = "Okay. We test on Friday."
    assert not models.echoed("Okay. Then we eat.", said) and not models.echoed("", said)
    assert models.echoed("Okay.", said)
    assert models.echoed("We test on Friday. Then we eat.", said)


def test_end_finishes_the_phrase_being_said_at_once(monkeypatch):
    async def go():
        d, sent, engine = make(monkeypatch)
        await stream(d, [(0.2, False), (1.2, True)])
        d.op({"op": "end"})
        await settle()
        assert [m["ev"] for m in sent if m["ev"] in ("final", "done")] == ["final", "done"]
        final = next(m for m in sent if m["ev"] == "final")
        assert final["text"] and final["n"] == 1
        # Audio after the end is not heard.
        before = len(sent)
        await stream(d, [(1.0, True), (0.6, False)])
        await settle()
        assert len(sent) == before
    asyncio.run(go())


def test_silence_and_noise_phrases_write_nothing(monkeypatch):
    async def go():
        d, sent, engine = make(monkeypatch, stt=FakeStt("Thanks for watching", whole=True), noise=["thanks for watching!"])
        await stream(d, [(1.5, False)])
        d.op({"op": "end"})
        await settle()
        assert names(sent) == ["done"], "silence is never sent to Whisper"
        d, sent, engine = make(monkeypatch, stt=FakeStt("Thanks for watching", whole=True), noise=["thanks for watching!"])
        await stream(d, [(0.2, False), (0.5, True), (0.6, False)])
        d.op({"op": "end"})
        await settle()
        finals = [m for m in sent if m["ev"] == "final"]
        assert finals and finals[0]["text"] == "" and finals[0]["dropped"] == "noise_phrase"
        assert not [m for m in sent if m["ev"] == "interim"], "and no preview shows it either"
    asyncio.run(go())


def test_an_unsure_recogniser_keeps_its_likeliest_guess_in_the_languages_letters():
    """Unsure at every temperature, the warmest guess used to be the one kept,
    and Turkish dictation showed Chinese (7 Dec 2026)."""
    guesses = iter([("the weather \u5f88\u597d is fine", -1.2), ("the weather is fine", -1.3), ("the whether is fun", -1.6)])

    class Mel:
        def astype(self, _):
            return self

        def __getitem__(self, _):
            return self
    stt = models.Stt.__new__(models.Stt)
    stt._mx = SimpleNamespace(float16=None)
    stt._audio = SimpleNamespace(N_SAMPLES=0, N_FRAMES=0, log_mel_spectrogram=lambda *a, **k: Mel(),
                                 pad_or_trim=lambda mel, *a, **k: mel)
    stt._dec = SimpleNamespace(DecodingOptions=lambda **k: k, decode=lambda *a: [
        SimpleNamespace(text=t, avg_logprob=lp, no_speech_prob=0.0, compression_ratio=1.2) for t, lp in [next(guesses)]])
    stt.model = SimpleNamespace(dims=SimpleNamespace(n_mels=128), embed_audio=lambda mel: mel)
    h = stt.hear(np.zeros(16000, np.float32), ("en",), "en", None)
    assert h.text == "the weather \u5f88\u597d is fine", "the likeliest guess, not the last"
    assert dict_mod._words(h) == "the weather is fine", "and dictation writes down none of the Chinese"
    russian, bengali = "\u043f\u0440\u0438\u0432\u0435\u0442 commit", "\u0986\u099b\u09bf\u0964 \u09a4\u09c1\u09ae\u09bf"
    assert models.own_script(russian, "ru") == russian and models.own_script(bengali, "bn") == bengali


# ── the daemon's side ──────────────────────────────────────────────────────
@pytest.mark.skipif(sys.platform == "win32", reason="unix sockets")
def test_a_dictation_needs_an_engine_that_can_dictate():
    """An engine from before dictation would open a call for `mode: dictate`,
    greet nobody and never send a word back: it is refused, in words."""
    d = tempfile.mkdtemp(prefix="tk", dir="/tmp")
    path = os.path.join(d, "e.sock")
    opens: list[dict] = []

    async def go(caps: list[str]):
        async def handle(r, w):
            opens.append(json.loads((await wire.read_frame(r))[1]))
            w.write(wire.jframe({"ev": "ready", "voices": {}, "capabilities": caps}))
            await w.drain()
            await asyncio.sleep(0.2)
            w.close()
        server = await asyncio.start_unix_server(handle, path=path)
        try:
            return await enginelink.EngineLink(Path(d), path).open({"call": "x", "mode": "dictate"}, wait_s=5,
                                                                   need=wire.DICTATION)
        finally:
            server.close()
    try:
        with pytest.raises(RuntimeError, match="dictation"):
            asyncio.run(go([wire.CONFIRM_TIMELINE]))
        call = asyncio.run(go([wire.CONFIRM_TIMELINE, wire.DICTATION]))
        assert call and opens[-1]["mode"] == "dictate"
        call.close()
    finally:
        if os.path.exists(path):
            os.unlink(path)
        os.rmdir(d)


@pytest.mark.skipif(sys.platform == "win32", reason="unix sockets")
def test_the_engine_opens_a_dictation_for_mode_dictate(monkeypatch):
    """The real engine's socket, models replaced: `mode: dictate` gets a
    dictation that says it can, and audio comes back as words, not speech."""
    from divan.talk import engine as engine_mod

    async def ready(self):
        self.stt = FakeStt()
        self.ready.set()
    monkeypatch.setattr(engine_mod.Engine, "load", ready)
    monkeypatch.setattr(models, "Vad", LoudVad)
    d = tempfile.mkdtemp(prefix="tk", dir="/tmp")
    path = os.path.join(d, "e.sock")

    async def go():
        server = asyncio.ensure_future(engine_mod.serve(path))
        for _ in range(100):
            if os.path.exists(path):
                break
            await asyncio.sleep(0.02)
        try:
            call = await enginelink.EngineLink(Path(d), path).open(
                {"call": "x", "mode": "dictate", "lang": "en", "langs": ["en"], "codec": "pcm16"},
                wait_s=5, need=wire.DICTATION)
            t = 0
            for seconds, loud in ((0.2, False), (1.0, True)):
                for _ in range(int(seconds * 50)):
                    pcm = (np.sin(np.arange(FRAME) / 3.0) * (12000 if loud else 30)).astype(np.int16)
                    call.audio(t, pcm.tobytes())
                    t += 20
            call.op("end")
            got = []
            async for kind, ev in call.events():
                assert kind == "event", "a dictation never sends audio back"
                got.append(ev)
                if ev.get("ev") == "done":
                    break
            call.close()
            return got
        finally:
            server.cancel()
    try:
        got = asyncio.run(go())
        evs = [e["ev"] for e in got]
        assert "final" in evs and evs[-1] == "done"
        assert next(e for e in got if e["ev"] == "final")["text"]
    finally:
        if os.path.exists(path):
            os.unlink(path)
        os.rmdir(d)


class FakeWs:
    def __init__(self, incoming: list[dict]):
        self.out: list[dict] = []
        self.incoming = list(incoming)
        self.closed = None

    async def send_text(self, s: str) -> None:
        self.out.append(json.loads(s))

    async def receive(self):
        await asyncio.sleep(0.01)
        if self.incoming:
            return self.incoming.pop(0)
        return {"type": "websocket.disconnect", "code": 1000}

    async def close(self, code: int = 1000) -> None:
        self.closed = code


class FakeEngineCall:
    def __init__(self, events: list[dict]):
        self.ops: list[dict] = []
        self.audio_in: list = []
        self._events = events
        self.closed = False
        self.ended = asyncio.Event()

    def op(self, op: str, **data) -> None:
        self.ops.append({"op": op, **data})
        if op == "end":
            self.ended.set()

    def audio(self, t, packet) -> None:
        self.audio_in.append((t, packet))

    async def events(self):
        for ev in self._events:
            if ev.get("ev") == "done":
                await self.ended.wait()
            yield "event", ev

    def close(self) -> None:
        self.closed = True


def test_the_daemon_passes_words_and_opens_no_claude(tmp_path):
    """`mode: dictate` on `/talk`: the engine is opened as a dictation, the
    phone's audio goes to it untouched, its words come back as `words`, and
    `end` from the phone ends with `done`. No answering model is started."""
    from divan.talk.service import TalkService
    engine = FakeEngineCall([
        {"ev": "speech", "on": True},
        {"ev": "interim", "n": 1, "text": "hello"},
        {"ev": "final", "n": 1, "text": "Hello there.", "eos_t": 900, "wait_ms": 420, "stt_ms": 300,
         "speech_ms": 800, "dropped": None},
        {"ev": "done", "phrases": 1},
    ])
    opened: list[tuple[dict, str]] = []

    class Link:
        async def open(self, cfg, wait_s=180.0, need=wire.CONFIRM_TIMELINE):
            opened.append((cfg, need))
            return engine

        def done(self):
            pass

    server = SimpleNamespace(
        cfg=SimpleNamespace(talk=True, talk_engine="/tmp/x.sock", devices={"dev1": object()}, talk_resident=True),
        policy=SimpleNamespace(list_projects=lambda: [{"name": "shop"}]),
        db=SimpleNamespace(get_chat=lambda cid: {"title": "Checkout bug"}),
        _auth=lambda ws: (SimpleNamespace(id="dev1"), None))
    svc = TalkService(server, tmp_path)
    svc._link = Link()
    frame = wire.pack_up(1, 0, b"\x00" * 640)
    ws = FakeWs([{"type": "websocket.receive", "bytes": frame},
                 {"type": "websocket.receive", "text": json.dumps({"t": "end"})}])

    async def go():
        await svc._dictate(ws, SimpleNamespace(id="dev1"),
                           {"t": "hello", "mode": "dictate", "lang": "tr", "chat_id": "c1", "codecs": ["pcm16"]})
    asyncio.run(go())
    cfg, need = opened[0]
    assert need == wire.DICTATION and cfg["mode"] == "dictate" and cfg["langs"] == ["tr", "en"]
    assert "shop" in cfg["hint"] and "Checkout bug" in cfg["hint"]
    assert engine.audio_in == [(0, b"\x00" * 640)] and {"op": "end"} in engine.ops
    kinds = [m["t"] for m in ws.out]
    assert kinds[:2] == ["preparing", "ready"] and ws.out[1]["mode"] == "dictate"
    words = [m for m in ws.out if m["t"] == "words"]
    assert [(w["text"], w["final"]) for w in words] == [("hello", False), ("Hello there.", True)]
    assert words[1]["eos_t"] == 900
    assert kinds[-1] == "done" and engine.closed and not svc.dictations


def test_warm_starts_this_daemons_engine_and_leaves_a_shared_one(tmp_path, monkeypatch):
    async def go():
        link = enginelink.EngineLink(tmp_path)
        started = []

        async def start():
            started.append(link.resident)
        monkeypatch.setattr(link, "_start", start)
        link.resident = True
        assert await link.warm() == "started" and started == [True]
        shared = enginelink.EngineLink(tmp_path, "/tmp/somebody.sock")
        assert await shared.warm() == "shared"
    asyncio.run(go())


def test_everyday_short_replies_are_kept_while_subtitle_credits_are_dropped(monkeypatch):
    async def go():
        for phrase in ("Okay.", "Thank you.", "So.", "Bye.", "I'm sorry."):
            d, sent, _ = make(monkeypatch, stt=FakeStt(phrase, whole=True))
            await stream(d, [(0.2, False), (0.5, True), (0.6, False)])
            d.op({"op": "end"})
            await settle()
            finals = [m for m in sent if m["ev"] == "final"]
            assert finals and finals[0]["text"] == phrase and finals[0]["dropped"] is None, phrase

        d, sent, _ = make(monkeypatch, stt=FakeStt("Thank you for watching!", whole=True))
        await stream(d, [(0.2, False), (0.5, True), (0.6, False)])
        d.op({"op": "end"})
        await settle()
        finals = [m for m in sent if m["ev"] == "final"]
        assert finals and finals[0]["text"] == "" and finals[0]["dropped"] == "noise_phrase"
    asyncio.run(go())


def test_superseded_pause_guesses_fall_out_of_the_gpu_queue(monkeypatch):
    class HeldGpu:
        def __init__(self):
            self.jobs: list = []

        def submit(self, prio, fn, *args, alive=None):
            fut = asyncio.get_running_loop().create_future()
            self.jobs.append((prio, fn, args, fut, alive))
            return fut

        def drain(self) -> int:
            ran = 0
            while self.jobs:
                _, fn, args, fut, alive = self.jobs.pop(0)
                if alive is not None and not alive():
                    fut.set_result(None)
                else:
                    ran += 1
                    fut.set_result(fn(*args))
            return ran

    async def go():
        monkeypatch.setattr(models, "Vad", LoudVad)
        sent: list[dict] = []
        gpu, stt = HeldGpu(), FakeStt()
        engine = SimpleNamespace(gpu=gpu, stt=stt)
        d = dict_mod.Dictation(engine, lambda data: sent.append(json.loads(data[5:])),
                               {"call": "t", "lang": "en", "langs": ["en"], "codec": "pcm16", "hint": "Divan"})
        # Burst replay with two brief 64 ms dips before the phrase closes at a real pause.
        t = 0
        for seconds, loud in ((0.2, False), (0.6, True), (0.08, False), (0.6, True), (0.08, False),
                              (0.6, True), (0.5, False)):
            for _ in range(int(seconds * 50)):
                pcm = (np.sin(np.arange(FRAME) / 3.0) * (12000 if loud else 30)).astype(np.int16)
                d.feed(t, pcm.tobytes())
                t += 20
        ran = gpu.drain()
        await settle()
        finals = [m for m in sent if m["ev"] == "final"]
        assert len(finals) == 1 and finals[0]["text"]
        assert ran == 1 and len(stt.calls) == 1, f"only the surviving final ran, got {ran}"
    asyncio.run(go())


@pytest.mark.skipif(sys.platform == "win32", reason="unix sockets")
def test_a_failed_engine_load_recovers_on_the_next_call_and_backs_off_in_warm(monkeypatch):
    from divan.talk import engine as engine_mod

    d = tempfile.mkdtemp(prefix="tk", dir="/tmp")
    home = Path(d)
    loads = [0]
    servers: list[asyncio.Task] = []

    async def fake_load(self):
        loads[0] += 1
        if loads[0] == 1:
            self.error = "models missing; run `divan talk-engine --fetch`"
        else:
            self.stt = FakeStt()
        self.ready.set()

    monkeypatch.setattr(engine_mod.Engine, "load", fake_load)
    monkeypatch.setattr(models, "Vad", LoudVad)

    async def go():
        link = enginelink.EngineLink(home)
        link.resident = True
        restarts = [0]

        async def start():
            restarts[0] += 1
            Path(link.own).parent.mkdir(parents=True, exist_ok=True)
            if os.path.exists(link.own):
                os.unlink(link.own)
            task = asyncio.ensure_future(engine_mod.serve(link.own))
            servers.append(task)
            for _ in range(100):
                if os.path.exists(link.own):
                    break
                await asyncio.sleep(0.01)

        async def stop():
            if servers:
                t = servers.pop()
                t.cancel()
                try:
                    await t
                except asyncio.CancelledError:
                    pass
            if os.path.exists(link.own):
                os.unlink(link.own)
            link.proc = None

        monkeypatch.setattr(link, "_start", start)
        monkeypatch.setattr(link, "stop", stop)
        monkeypatch.setattr(link, "_retire_own", lambda: True)

        # First start fails to load models; `warm` backs off rather than restarting every minute.
        assert await link.warm() == "started" and restarts[0] == 1
        link.proc = SimpleNamespace(returncode=None, pid=1)
        assert await link.warm() == "backoff" and restarts[0] == 1
        assert await link.warm() == "backoff" and restarts[0] == 1

        # Once models are fetched, the very next call or dictation retires the broken engine and opens.
        call = await link.open({"call": "x", "mode": "dictate", "lang": "en", "langs": ["en"], "codec": "pcm16"},
                               wait_s=5, need=wire.DICTATION)
        assert restarts[0] == 2
        call.close()
        link.done()
        link.proc = SimpleNamespace(returncode=None, pid=2)
        assert await link.warm() == "up" and link._warm_retry_at == 0.0
        await stop()

    try:
        asyncio.run(go())
    finally:
        for t in servers:
            t.cancel()
        for root, dirs, files in os.walk(d, topdown=False):
            for f in files:
                os.unlink(os.path.join(root, f))
            for sub in dirs:
                os.rmdir(os.path.join(root, sub))
        os.rmdir(d)


@pytest.mark.skipif(sys.platform == "win32", reason="unix sockets")
def test_twenty_eight_seconds_of_speech_without_a_pause_is_written_to_its_end(tmp_path, monkeypatch):
    """A 28 s synthetic recording of unbroken speech (no window below OFF) goes
    through `/talk` in `mode: dictate`, cuts at the quietest breath before the
    24 s phrase cap, keeps soft continuous speech across the cut, and writes all
    28 seconds to the last word without hitting a 120-token decoder ceiling."""
    from divan.talk import engine as engine_mod
    from divan.talk.service import TalkService

    class EnvelopeVad:
        WINDOW = models.Vad.WINDOW

        def reset(self) -> None:
            pass

        def prob(self, window: np.ndarray) -> float:
            return min(1.0, float(np.abs(window).max()))

    seg_windows = 35                                   # 35 * 32 ms = 1.12 s; 25 * 1.12 s = 28.000 s (875 windows)
    seg_samples = seg_windows * models.Vad.WINDOW
    clauses = {
        k: (f"clause {k} keeps every spoken word here" if k < 25 else "clause 25 reaches twenty eight seconds whole.")
        for k in range(1, 26)
    }

    # Build the 16 kHz mono PCM16 recording: 0.32 s lead-in silence, 28.000 s unbroken speech, 0.48 s tail silence.
    lead = np.full(10 * models.Vad.WINDOW, 20, dtype=np.int16)
    parts: list[np.ndarray] = [lead]
    bin_hz = RATE / models.Vad.WINDOW
    for k in range(1, 26):
        freq = (4 + k * 4) * bin_hz
        idx = np.arange(seg_samples, dtype=np.float64)
        wave = np.sin(2.0 * np.pi * freq * idx / RATE)
        # Segments 21-22 (22.4 s..24.64 s) stay in soft continuous voice (OFF <= p < ON).
        amp = np.full(seg_samples, 13500.0 if k in (21, 22) else 22000.0)
        if k == 20:
            # A soft breathy link at the end of segment 20 (still >= OFF, never a pause).
            amp[-2 * models.Vad.WINDOW:-models.Vad.WINDOW] = 12100.0
            amp[-models.Vad.WINDOW:] = 12000.0
        elif k == 21:
            amp[:models.Vad.WINDOW] = 12200.0
        parts.append((wave * amp).astype(np.int16))
    parts.append(np.full(15 * models.Vad.WINDOW, 20, dtype=np.int16))
    recording = np.concatenate(parts)
    assert (len(recording) - len(lead) - 15 * models.Vad.WINDOW) == 28 * RATE

    seen_sample_lens: list[int | None] = []

    class Mel:
        def __init__(self, pcm: np.ndarray):
            self.pcm = pcm

        def astype(self, _):
            return self

        def __getitem__(self, _):
            return self

    def decode_recording(_model, feats: Mel, opt: dict):
        seen_sample_lens.append(opt.get("sample_len"))
        pcm = feats.pcm
        found: list[int] = []
        for pos in range(0, len(pcm) - models.Vad.WINDOW + 1, models.Vad.WINDOW):
            w = pcm[pos:pos + models.Vad.WINDOW]
            if float(np.abs(w).max()) < dict_mod.OFF:
                continue
            peak_bin = int(np.argmax(np.abs(np.fft.rfft(w))))
            k = (peak_bin - 4) // 4
            if 1 <= k <= 25 and (not found or found[-1] != k):
                found.append(k)
        tokens = " ".join(clauses[k] for k in found).split()
        limit = opt.get("sample_len") or 224
        text = " ".join(tokens[:limit])
        return [SimpleNamespace(text=text, avg_logprob=-0.15, no_speech_prob=0.01, compression_ratio=1.2)]

    stt = models.Stt.__new__(models.Stt)
    stt._mx = SimpleNamespace(float16=None)
    stt._audio = SimpleNamespace(N_SAMPLES=0, N_FRAMES=0, log_mel_spectrogram=lambda pcm, **_: Mel(pcm),
                                 pad_or_trim=lambda mel, *a, **k: mel)
    stt._dec = SimpleNamespace(DecodingOptions=lambda **k: k, decode=decode_recording,
                               detect_language=lambda *a: (None, [{"en": 0.99}]))
    stt.model = SimpleNamespace(dims=SimpleNamespace(n_mels=128), embed_audio=lambda mel: mel)
    stt._tok = object()

    async def ready(self):
        self.stt = stt
        self.ready.set()

    monkeypatch.setattr(engine_mod.Engine, "load", ready)
    monkeypatch.setattr(models, "Vad", EnvelopeVad)

    d = tempfile.mkdtemp(prefix="tk", dir="/tmp")
    sock = os.path.join(d, "e.sock")

    frames = []
    seq = 0
    for off in range(0, len(recording) - FRAME + 1, FRAME):
        seq += 1
        frames.append({"type": "websocket.receive",
                       "bytes": wire.pack_up(seq, off * 1000 // RATE, recording[off:off + FRAME].tobytes())})
    frames.append({"type": "websocket.receive", "text": json.dumps({"t": "end"})})

    server = SimpleNamespace(
        cfg=SimpleNamespace(talk=True, talk_engine=sock, devices={"dev1": object()}, talk_resident=False),
        policy=SimpleNamespace(list_projects=lambda: [{"name": "divan"}]),
        db=SimpleNamespace(get_chat=lambda cid: {"title": "Dictation"}),
        _auth=lambda ws: (SimpleNamespace(id="dev1"), None),
    )
    svc = TalkService(server, tmp_path)
    svc._link = enginelink.EngineLink(Path(d), sock)

    class FastWs(FakeWs):
        async def receive(self):
            if self.incoming:
                if len(self.incoming) % 100 == 0:
                    await asyncio.sleep(0)
                return self.incoming.pop(0)
            for _ in range(500):
                if self.closed is not None:
                    break
                await asyncio.sleep(0.01)
            return {"type": "websocket.disconnect", "code": 1000}

    ws = FastWs(frames)

    async def go():
        srv = asyncio.ensure_future(engine_mod.serve(sock))
        for _ in range(100):
            if os.path.exists(sock):
                break
            await asyncio.sleep(0.01)
        try:
            await svc._dictate(ws, SimpleNamespace(id="dev1"),
                               {"t": "hello", "mode": "dictate", "lang": "en", "chat_id": "c1", "codecs": ["pcm16"]})
        finally:
            srv.cancel()
            try:
                await srv
            except asyncio.CancelledError:
                pass

    try:
        asyncio.run(go())
    finally:
        if os.path.exists(sock):
            os.unlink(sock)
        os.rmdir(d)

    finals = [m for m in ws.out if m.get("t") == "words" and m.get("final") and m.get("text")]
    assert len(finals) == 2, finals
    written = " ".join(m["text"] for m in finals)
    expected = " ".join(clauses[k] for k in range(1, 26))
    assert written == expected
    assert written.endswith("clause 25 reaches twenty eight seconds whole.")
    assert seen_sample_lens and all((n is None or n >= 220) for n in seen_sample_lens)
