#!/usr/bin/env python3
"""The shared voice engine (divan/voice_engine.py) and the daemon's use of it
(divan/engine_client.py, voice.LocalBrain, the turn model in VoiceSession).

    python scripts/test_voice_engine.py

No model is loaded and nothing leaves the machine: the engine's scheduler and
text handling run with stand-in jobs and a stand-in tokenizer, the daemon side
talks to a stand-in engine. What needs the real models is measured by
`scripts/test_voice.py --real --engine SOCKET`; the turn model's input is
checked against Hugging Face's feature extractor when transformers is present.
"""
from __future__ import annotations

import asyncio
import os
import re
import socket
import stat
import sys
import tempfile
import time
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="rac-engine-"))
os.environ["DIVAN_HOME"] = str(TMP / "home")
os.environ["DIVAN_LANG_DIR"] = str(TMP / "no-lang")      # English: the routing patterns are set below
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from divan import engine_client, voice, voice_engine as ve   # noqa: E402

failures: list[str] = []


def check(ok, what: str, detail: str = "") -> None:
    print(f"  {'ok  ' if ok else 'FAIL'}  {what}" + ("" if ok else f"  ({detail})"))
    if not ok:
        failures.append(what)


# ── the turn model's input ───────────────────────────────────────────────────
def features() -> None:
    print("turn model input")
    try:
        import numpy as np
        from transformers import WhisperFeatureExtractor
    except Exception:
        print("  skip  transformers is not installed")
        return
    fe = WhisperFeatureExtractor(chunk_length=8)
    rng = np.random.default_rng(0)
    worst = 0.0
    for n in (16000 * 3, 16000 * 11):
        t = np.arange(n) / 16000
        a = (0.3 * np.sin(2 * np.pi * 220 * t) + 0.05 * rng.standard_normal(n)).astype(np.float32)
        pcm = (a * 32767).astype(np.int16).tobytes()
        x = np.frombuffer(pcm, np.int16).astype(np.float32)[-128000:] / 32768.0
        x = np.pad(x, (128000 - len(x), 0))
        ref = fe(x, sampling_rate=16000, return_tensors="np", padding="max_length", max_length=128000,
                 truncation=True, do_normalize=True).input_features
        worst = max(worst, float(np.abs(ref - ve.turn_features(pcm)).max()))
    check(worst < 1e-4, "the turn model gets what it was trained on: Whisper's 8 s features, end-aligned",
          f"max difference {worst}")


# ── what is spoken of the model's text ───────────────────────────────────────
class Tok:
    has_tool_calling, tool_call_start, tool_call_end = True, "<tool_call>", "</tool_call>"
    has_thinking, think_start, think_end = True, "<think>", "</think>"


def speech() -> None:
    print("speech")
    w = ve.Worker(llm=None)
    w.tokenizer = Tok()
    text = "Two are running. <tool_call>stop 3</tool_call> One waits. <think>hm</think>Done."
    check(w._speech_of(text, True) == "Two are running.  One waits. Done.",
          "a tool call or thinking the model writes is never spoken")
    check(w._speech_of("Two are running. <tool", False) == "Two are running. ",
          "the start of a marker is held back until it is known not to be one")
    check(w._speech_of("Two are running. <tool_call>stop", False) == "Two are running. ",
          "nothing after a marker that has not closed")
    grown = [w._speech_of(text[:i], False) for i in range(len(text) + 1)]
    check(all(b.startswith(a) for a, b in zip(grown, grown[1:])),
          "what is spoken only grows as tokens arrive, so it can be streamed")


# ── conversations ────────────────────────────────────────────────────────────
def sessions() -> None:
    print("conversation snapshots")
    s = ve.Session(("c", "s"))
    for n in (3, 5, 8):
        s.keep(ve.Checkpoint(tuple(range(n)), [], 1))
    check(s.best(list(range(10))).tokens == tuple(range(8)), "a turn starts from the longest snapshot it begins with")
    check(s.best(list(range(8))).tokens == tuple(range(5)),
          "never from one that holds the whole prompt: the last token is what the answer is computed from")
    check(s.best([0, 1, 9, 9]) is None, "nor from one that parts from it")
    for n in range(9, 9 + ve.CHECKPOINTS + 2):
        s.keep(ve.Checkpoint(tuple(range(n)), [], 1))
    lens = sorted(len(c.tokens) for c in s.checkpoints)
    check(len(lens) == ve.CHECKPOINTS and lens[0] == 3,
          "kept to a few, and the shortest (the system prompt) is never the one dropped", str(lens))
    w = ve.Worker(llm=None)
    w.shared = [ve.Checkpoint(tuple(range(6)), [], 1)]
    other = w.session(("2", "x"))
    other.keep(ve.Checkpoint(tuple(range(7)), [], 1))
    other.keep(ve.Checkpoint((0, 1, 9), [], 1))
    fresh = ve.ChatJob(id="c1", client=1, session=w.session(("1", "new")), messages=[], tools=None,
                       max_tokens=5, temperature=0.0, emit=lambda m: None)
    fresh.tokens = list(range(12))
    got = w._nearest(fresh)
    check(got is not None and got.tokens == tuple(range(7)),
          "a new call starts from the longest snapshot of the same prompt, whichever call made it")
    check(any(c is got for c in fresh.session.checkpoints), "and keeps it for its own next turn")
    stranger = ve.ChatJob(id="c1", client=3, session=w.session(("3", "s"), uid=999), messages=[], tools=None,
                          max_tokens=5, temperature=0.0, emit=lambda m: None)
    stranger.tokens = list(range(12))
    check(w._nearest(stranger) is None,
          "never another person's: how fast it answered would tell them their guess was right")


# ── the scheduler ────────────────────────────────────────────────────────────
def job(session, prefill_only=False, generated=0) -> ve.ChatJob:
    j = ve.ChatJob(id=str(id(object())), client=1, session=session, messages=[], tools=None, max_tokens=10,
                   temperature=0.0, emit=lambda m: None, prefill_only=prefill_only)
    j.generated = generated
    return j


def scheduler() -> None:
    print("scheduler")
    w = ve.Worker(llm=None)
    a, b = ve.Session(("1", "a")), ve.Session(("2", "b"))
    ahead_a = job(a, prefill_only=True)
    turn_a = job(a)
    streaming_b = job(b, generated=ve.URGENT_TOKENS + 5)
    ahead_b = job(b, prefill_only=True)
    w.chats.extend([ahead_b, streaming_b, ahead_a, turn_a])
    urgent = w._urgent()
    check(urgent == [ahead_a, turn_a],
          "a caller waiting on an answer goes first, through the look ahead it starts from, and the answer "
          "keeps its turn to say it is on its way", str([(j.session.key, j.prefill_only) for j in urgent]))
    w.chats.remove(ahead_a)
    check(w._urgent() == [turn_a], "then the answer itself")
    turn_a.generated = ve.URGENT_TOKENS
    check(w._urgent() == [], "an answer past its first clause, or another's look ahead, is not urgent")
    newer = job(b, prefill_only=True)
    w.submit(newer)
    check(ahead_b.cancelled and not newer.cancelled, "a newer look ahead of a conversation replaces the older one")
    mine, theirs = job(a), job(b)
    mine.client, theirs.client, mine.id, theirs.id = 1, 2, "c1", "c1"
    w.chats.extend([mine, theirs])
    w.cancel(2, "c1")
    check(theirs.cancelled and not mine.cancelled,
          "a daemon cancels only its own jobs: every daemon numbers its requests from 1")
    before = w.active(1)
    mine.cancelled = True
    check(w.active(1) == before - 1, "a cancelled answer no longer counts against the busy limit")


class StubWorker:
    def __init__(self, active: int):
        self._active = active
        self.ready = {"fast_stt": True, "final_stt": True, "llm": True}
        self.error = None
        self.llm_repo = "stub"
        self.submitted: list = []

    def active(self, client=None):
        return self._active

    def session(self, key, uid=None):
        return ve.Session(key, uid)

    def submit(self, job):
        self.submitted.append(job)


def admission() -> None:
    print("admission")
    out: list[dict] = []
    full = ve.Engine(StubWorker(ve.MAX_ACTIVE), None)
    asyncio.run(full.dispatch({"op": "chat", "id": "x", "messages": [{"role": "user", "content": "hi"}]},
                              1, out.append, set(), set()))
    check(out and out[-1].get("error") == "busy", "past its limit the engine says busy instead of queueing",
          str(out))
    roomy = StubWorker(0)
    asyncio.run(ve.Engine(roomy, None).dispatch(
        {"op": "prefill", "id": "y", "messages": [{"role": "system", "content": "s"}]}, 1, out.append, set(),
        set()))
    check(len(roomy.submitted) == 1 and roomy.submitted[0].prefill_only, "a look ahead is never refused as busy")


# ── which socket is trusted ──────────────────────────────────────────────────
def trust() -> None:
    print("socket trust")
    d = TMP / "sock"
    d.mkdir()
    os.chmod(d, 0o700)
    path = d / "e.sock"
    s = socket.socket(socket.AF_UNIX)
    s.bind(str(path))
    check(engine_client.socket_ok(str(path)) is None, "a socket of ours, in a folder only we write, is used")
    os.chmod(d, 0o777)
    check(engine_client.socket_ok(str(path)) is not None, "not when anybody can put a socket in its folder")
    os.chmod(d, 0o700)
    link = TMP / "link"
    link.symlink_to(d)
    check(engine_client.socket_ok(str(link / "e.sock")) is not None, "nor through a symlinked folder")
    (d / "plain").write_text("x")
    check(engine_client.socket_ok(str(d / "plain")) is not None, "nor a file that is not a socket")
    check(engine_client.socket_ok(str(d / "missing.sock")) is not None, "and a missing one is simply absent")
    s.close()

    async def down() -> float:
        c = engine_client.EngineClient(str(d / "missing.sock"))
        t0 = time.monotonic()
        try:
            await c.hello()
        except engine_client.EngineDown:
            pass
        return time.monotonic() - t0
    check(asyncio.run(down()) < 0.5, "no engine costs a call nothing: the in-process path is taken at once")


# ── the daemon's local layer ─────────────────────────────────────────────────
class FakeEngine:
    def __init__(self, fail: bool = False):
        self.fail = fail
        self.chats: list[list] = []
        self.prefills: list[list] = []

    async def prefill(self, session, messages, tools, *, open_end=False, timeout=30.0):
        self.prefills.append(messages)
        return {"ev": "done"}

    async def chat(self, session, messages, tools, **kw):
        self.chats.append(messages)
        if self.fail:
            raise engine_client.EngineDown("stub down")
        yield {"ev": "delta", "text": "Two are running."}
        yield {"ev": "done"}

    async def drop(self, session):
        pass


class ClaimEngine(FakeEngine):
    async def chat(self, session, messages, tools, **kw):
        yield {"ev": "delta", "text": "I've sent it."}
        yield {"ev": "done"}


class OfferEngine(FakeEngine):
    async def chat(self, session, messages, tools, **kw):
        yield {"ev": "delta", "text": voice.offer_line("en")}
        yield {"ev": "done"}


class FakeCLI:
    def __init__(self):
        self.asked: list[str] = []

    async def reply(self, text, lang, intend):
        self.asked.append(text)
        intend("send", {"chat_id": "c1", "text": text})
        yield "Sent."

    async def warm(self):
        pass

    async def cancel(self):
        pass

    async def close(self):
        pass


async def ask(brain, text: str) -> tuple[str, list]:
    intents: list = []
    said = "".join([d async for d in brain.reply(text, "en", lambda v, a: intents.append((v, a)))])
    return said, intents


def local_layer() -> None:
    print("local layer")
    # The patterns are the pack's; English ones stand in for them here.
    voice._ACT = re.compile(r"\b(stop|tell|allow|start)\b", re.I)
    state = {"snap": "1. chat 'login' is running tests, 3m 12s into this turn"}
    eng, cli = FakeEngine(), FakeCLI()
    brain = voice.LocalBrain(lambda: (state["snap"], ["c1"]), lambda: None, lambda: cli, engine=eng)

    async def run() -> None:
        said, intents = await ask(brain, "how are the tests doing")
        check(said == "Two are running." and not cli.asked and not intents,
              "a question is answered on the engine, and nothing is done")
        said, intents = await ask(brain, "stop the first one")
        check(cli.asked == ["stop the first one"] and intents and said == "Sent.",
              "a request goes to the CLI layer, which alone can act")
        await ask(brain, "yes")
        check(cli.asked[-1] == "yes", "a short reply after the CLI layer's turn goes back to it")
        await ask(brain, "and what about the login screen")
        state["snap"] = "1. chat 'login' is running tests, 3m 40s into this turn"
        await brain.prepare("en")
        await ask(brain, "anything else going on")
        last = eng.chats[-1][-1]["content"]
        check(voice.UNCHANGED in last and "3m" not in last,
              "a state that only ticked within the minute is not sent again", last[:80])
        check(eng.prefills and eng.prefills[-1][-1]["content"].startswith(voice.UNCHANGED),
              "and the look ahead computed while the caller spoke is the same prompt the turn uses")
        cut = voice.LocalBrain(lambda: ("x", []), lambda: None, lambda: cli, engine=eng)
        gen = cut.reply("how are things", "en", lambda v, a: None)
        await gen.__anext__()
        await gen.aclose()                            # the session's spoken word limit
        check(len(cut.history) == 2, "an answer cut at the word limit was heard, and is remembered")
        claim = voice.LocalBrain(lambda: ("x", []), lambda: None, lambda: cli, engine=ClaimEngine())
        await ask(claim, "can the login one run its tests again")
        await ask(claim, "yes")
        check(cli.asked[-1] == "can the login one run its tests again yes",
              "a yes to the offer made after a local claim reaches the CLI with the question it answers",
              cli.asked[-1])
        offer = voice.LocalBrain(lambda: ("x", []), lambda: None, lambda: cli, engine=OfferEngine(), lang="en")
        await ask(offer, "use the blue one")
        await ask(offer, "yes")
        check(cli.asked[-1] == "use the blue one yes",
              "a yes to the offer the local model asks itself reaches the CLI with what it answers", cli.asked[-1])
        class StalledEngine(FakeEngine):
            async def chat(self, session, messages, tools, **kw):
                self.chats.append(messages)
                raise engine_client.EngineDown("the engine's answer stalled")
                yield {}
        stalled = StalledEngine()
        slow = voice.LocalBrain(lambda: ("x", []), lambda: None, lambda: cli, engine=stalled)
        await ask(slow, "how are things going")
        asked_engine = len(stalled.chats)
        await ask(slow, "and the build, how is it going")
        check(asked_engine == 1 and len(stalled.chats) == 1 and cli.asked[-1] == "and the build, how is it going",
              "after a stall, the next turns go to the CLI layer at once instead of waiting it out again")
        voice.LocalBrain.slow_until = 0.0
        down = voice.LocalBrain(lambda: ("x", []), lambda: None, lambda: cli, engine=FakeEngine(fail=True))
        said, _ = await ask(down, "how are things")
        check(said == "Sent." and cli.asked[-1] == "how are things" and down.timing.get("handed"),
              "with the engine down the turn is the CLI layer's, as before the engine existed")
    asyncio.run(run())
    class NoEngine:
        async def stt(self, *a, **k):
            raise engine_client.EngineDown("stub down")
    engine_client.set_client(NoEngine())
    from divan import transcribe
    if not transcribe.known():
        w = voice.Whisper("en", engine=True)
        try:
            asyncio.run(w(voice.Clip(b"\0\0" * 3200, 0, 200, False)))
            raised = False
        except engine_client.EngineDown:
            raised = True
        check(raised and w.engine, "a daemon with no whisper of its own keeps using the engine after a failure")
    engine_client.set_client(None)
    view = voice.local_view('Sessions are numbered; use the number when you act on one.\nmac.\n'
                            '- [1] "x" in app (opus) is idle, last active 2 hours ago, $1.20 so far. '
                            'It finished saying: "I fixed it."\n- 3 ticket(s) queued, not started yet.')
    check("act on one" not in view and "$1.20" not in view and "not working now" in view
          and '"I" is that session itself: "I fixed it."' in view and "3 more ticket(s) lined up" in view
          and view.endswith(voice._NOT_HERE),
          "the local model reads the state without the CLI's instructions, with idle and quotes said plainly",
          view)
    view = voice.local_view("2 session(s) working, 0 waiting on the user, 1 idle recently.\n\n"
                            "IDLE, MOST RECENT FIRST\n- [1] \"build\" in app (opus) is idle, last active 2 minutes ago.")
    check("idle" not in view and "done" not in view,
          "a session that is not working is not said to be done: a crashed turn is idle too", view[:120])
    check(voice.steady("working, 12m 3s into this turn; 45s into this turn")
          == "working, 12 minutes into this turn; under a minute into this turn",
          "running turns are counted in minutes for the local layer")


# ── the turn model in the session ────────────────────────────────────────────
class TurnEngine:
    def __init__(self, p: float):
        self.p = p

    async def turn(self, pcm, timeout=0.5):
        return self.p


class Hub:
    def __init__(self):
        self.recognizer_factory = lambda s, d: None
        self.server = None

    def brain_for(self, s, d):
        return object()


def turn_rule() -> None:
    print("turn rule")
    loud = (b"\xff\x3f" * voice.FRAME) * 50           # one second of speech
    quiet = b"\x00\x00" * voice.FRAME

    async def run(p: float | None) -> dict:
        if p is not None:
            engine_client.set_client(TurnEngine(p))
        s = voice.VoiceSession(Hub(), "dev", None, {"lang": "en", "_engine_turn": p is not None})
        seen: dict = {}

        async def reply(turn, text=None):
            seen.setdefault("reply_ms", s.ms(s.total - s.last_speech))
        s._reply = reply
        s._commit = lambda turn: seen.setdefault("commit_ms", s.ms(s.total - s.last_speech))
        s._partial = s._final = lambda end: None
        s.feed(None, loud)
        for _ in range(150):                          # three seconds of quiet, in real time for the check
            s.feed(None, quiet)
            await asyncio.sleep(0.002)
        for t in list(s.tasks):
            t.cancel()
        return seen
    done = asyncio.run(run(0.95))
    check(done.get("reply_ms", 9999) <= voice.TURN_CHECK_MS + 100 and done.get("commit_ms") == voice.COMMIT_COMPLETE_MS,
          "a sentence the turn model hears as finished is answered at once and committed sooner", str(done))
    open_ = asyncio.run(run(0.1))
    check(open_.get("reply_ms") == voice.INCOMPLETE_REPLY_MS and open_.get("commit_ms") == voice.COMMIT_MS,
          "an unfinished one waits for the longer pause", str(open_))
    engine_client.set_client(None)
    plain = asyncio.run(run(None))
    check(plain.get("reply_ms") == voice.REPLY_MS and plain.get("commit_ms") == voice.COMMIT_MS,
          "without the engine the fixed rule is unchanged", str(plain))


def main() -> None:
    features()
    speech()
    sessions()
    scheduler()
    admission()
    trust()
    local_layer()
    turn_rule()
    if failures:
        print(f"\n{len(failures)} failed")
        sys.exit(1)
    import shutil
    shutil.rmtree(TMP, ignore_errors=True)
    print("\nall passed")


if __name__ == "__main__":
    main()
