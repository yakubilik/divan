"""The talk engine: a process that hears, decides what to say, and says it.

    python -m divan.talk.engine --socket /path/to/talk.sock

One connection is one call. The engine is given the call's prompt, examples and
word lists when the call opens, so it reads no language pack and no daemon
state, and one engine can serve the daemons of everyone on a shared computer:
the models are loaded once and the GPU is queued rather than fought over.

What happens after the caller stops speaking, in audio time (docs/TALK.md):

     0 ms  last speech window
    64 ms  two silent windows: recognition starts on what was said so far,
           and the end-of-turn model reads the audio
   ~430 ms  the words are known; the answering model starts on them (its prompt
           up to the caller's words was evaluated while they spoke)
           the turn is committed once the silence is long enough for what the
           end-of-turn model said: 288 ms when it heard a finished sentence,
           1 s when it did not
   ~560 ms  the first clause of the answer exists and is given to the voice
   ~700 ms  first audio leaves for the phone

Speech that resumes before the commit cancels all of it and nothing was said.
"""
from __future__ import annotations

import argparse
import asyncio
import difflib
import heapq
import itertools
import json
import logging
import os
import queue
import re
import signal
import struct
import sys
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from . import codec as codecs
from . import models, wire

log = logging.getLogger("divan.talk.engine")

WIN_MS = 32
START_WINDOWS = 3          # ~100 ms of speech starts an utterance
BARGE_WINDOWS = 8          # ~250 ms while the engine itself is speaking
KICK_WINDOWS = 2           # silence before recognition starts
RESUME_WINDOWS = 2         # speech that cancels a pause
SHORT_WINDOWS = 9          # ~288 ms: commit after a finished sentence
LONG_WINDOWS = 31          # ~1 s: commit after an unfinished one
PREROLL_WINDOWS = 10
MAX_UTT_S = 28
ON, OFF = 0.5, 0.35
MIN_SPEECH_MS = 200
HISTORY = 6
# The recogniser's hint (the names of the chats and projects) helps it spell
# names, but it costs a short answer its confidence: a call's "yes" was heard
# at -1.02 with a hint ending in a clipped chat title and -0.21 without one,
# where -0.8 is the bar a yes must clear; "no" -0.47 against -0.04. A word or
# two has no names to spell, so while a proposal waits for its yes (the only
# time the confidence decides anything) a short utterance heard below this is
# heard once more without the hint, on the clip as it stands at the commit,
# and that hearing's confidence is the one kept. In talk mode no answer would
# be waiting for it, and the answering model would hold up the commit.
RECHECK_WORDS = 4
RECHECK_BELOW = -0.5


class Gpu:
    """The one thread MLX runs on. Lower `prio` first: hearing before
    answering before warming, so a caller who has stopped speaking never waits
    behind somebody else's prompt being warmed."""

    def __init__(self):
        self._heap: list = []
        self._cv = threading.Condition()
        self._n = itertools.count()
        self._thread = threading.Thread(target=self._run, name="talk-gpu", daemon=True)
        self._thread.start()

    def submit(self, prio: int, fn, *args, alive=None) -> asyncio.Future:
        """Queue `fn`. `alive`, asked when its turn comes, lets a job nobody
        wants any more (the caller spoke on, the call ended) fall out of the
        queue without running: its future is then None."""
        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        with self._cv:
            heapq.heappush(self._heap, (prio, next(self._n), fn, args, fut, loop, alive))
            self._cv.notify()
        return fut

    def depth(self) -> int:
        return len(self._heap)

    def _run(self) -> None:
        while True:
            with self._cv:
                while not self._heap:
                    self._cv.wait()
                _, _, fn, args, fut, loop, alive = heapq.heappop(self._heap)
            try:
                res, err = (fn(*args) if alive is None or alive() else None), None
            except BaseException as exc:  # noqa: BLE001 - handed to the caller
                res, err = None, exc

            def done(fut=fut, res=res, err=err):
                if fut.cancelled():
                    return
                fut.set_exception(err) if err else fut.set_result(res)
            try:
                loop.call_soon_threadsafe(done)
            except RuntimeError:
                pass                    # the loop that asked is gone, and so is whoever waited


class Engine:
    def __init__(self, turkish_voices: int = 2):
        self.gpu = Gpu()
        self.cpu = ThreadPoolExecutor(max_workers=6, thread_name_prefix="talk-cpu")
        self.ready = asyncio.Event()
        self.error: str | None = None
        self.stt: models.Stt | None = None
        self.brain: models.Brain | None = None
        self.turn: models.TurnModel | None = None
        self.english: models.EnglishVoice | None = None
        self.turkish: queue.Queue = queue.Queue()
        self._turkish_n = turkish_voices
        self.turkish_loaded = 0
        self.calls: set[Line] = set()
        self.started = time.time()

    async def load(self) -> None:
        loop = asyncio.get_running_loop()
        t0 = time.perf_counter()

        def gpu_models():
            self.stt = models.Stt()
            self.stt.hear(np.zeros(models.RATE, np.float32), ("en",), "en", None)
            self.brain = models.Brain()
            # Once through each, on something of a real size: the first use of
            # a model compiles its kernels, and that is a second nobody on a
            # call should be the one to wait for.
            mind = self.brain.mind()
            ids = self.brain.render([{"role": "system", "content": "Reply with one line: SAY and a short answer. " * 40},
                                     {"role": "user", "content": "SAID: are you there"}])
            self.brain.warm(mind, ids[:-12], ids[:-6])
            self.brain.answer(mind, ids[:-12], ids, lambda text: None, lambda: False, max_tokens=24)
            self.stt.hear(np.zeros(3 * models.RATE, np.float32), ("en", "tr"), "en", {"en": "A call about the chats."})
            try:
                self.english = models.EnglishVoice()
                for text in ("Ready.", "Three chats are running right now, and one of them is waiting for you."):
                    for _ in self.english.speak(text, "af_heart"):
                        pass
            except Exception as exc:  # English speech is the lesser half: a call can live without it
                log.warning("no English voice: %s", exc)

        def cpu_models():
            self.turn = models.TurnModel()
            self.turn.complete(np.zeros(models.RATE, np.float32))
            try:
                for _ in range(self._turkish_n):
                    v = models.TurkishVoice()
                    with v.lock:
                        for _ in v.speak("One, two, three: this is only a test of the voice.", "female-01"):
                            pass
                    self.turkish.put(v)
                    self.turkish_loaded += 1
            except Exception as exc:
                log.warning("no Turkish voice: %s", exc)
        try:
            # Two threads importing `transformers` at once meet a half-built
            # module (its imports are lazy): do it here, before either starts.
            import transformers
            _ = transformers.AutoTokenizer, transformers.WhisperFeatureExtractor
            await asyncio.gather(self.gpu.submit(0, gpu_models), loop.run_in_executor(self.cpu, cpu_models))
            log.info("models ready in %.1f s", time.perf_counter() - t0)
        except Exception as exc:
            self.error = (f"the call's models could not be loaded ({type(exc).__name__}). If they were never "
                          f"fetched, run `divan talk-engine --fetch` on the computer")
            log.exception("models did not load")
        self.ready.set()

    def stats(self) -> dict:
        return {"calls": len(self.calls), "gpu_queue": self.gpu.depth(), "up_s": int(time.time() - self.started),
                "ready": self.ready.is_set(), "error": self.error,
                "voices": {"tr": self.turkish_loaded, "en": bool(self.english)}}


def _norm(text: str) -> str:
    # The dotted capital I of Turkish casefolds to an i and a combining dot,
    # which then matches nothing: a phrase from the noise list was let through.
    text = text.replace("\u0130", "i").casefold().replace("\u0307", "")
    return " ".join(re.sub(r"[^\w\s]", " ", text).split())


def _echo_of(heard: str, spoken: str) -> bool:
    """Whether what was heard over an answer is the answer itself, come back
    through the microphone. Recognised from a loudspeaker it is rarely word
    for word, so it is compared by letters with every stretch of what was
    said that is about as long."""
    a, b = _norm(heard), _norm(spoken)
    if not a or not b:
        return False
    if a in b:
        return True
    n = len(a)
    best = 0.0
    for i in range(0, max(1, len(b) - n + 1), max(1, n // 4)):
        best = max(best, difflib.SequenceMatcher(None, a, b[i:i + n + n // 4]).ratio())
    return best >= 0.7


class Line:
    """One call."""

    def __init__(self, engine: Engine, send, cfg: dict):
        self.e, self.send, self.loop = engine, send, asyncio.get_running_loop()
        self.id = str(cfg.get("call") or "?")
        self.lang = cfg.get("lang") or "en"
        self.langs = tuple(cfg.get("langs") or (self.lang,))
        self.system = cfg.get("system") or ""
        self.shots = cfg.get("shots") or []
        self.state = cfg.get("state") or ""
        self.hints = cfg.get("hints") or {}
        self.voices = cfg.get("voices") or {}
        self.pron = cfg.get("pronunciations") or {}
        self.noise = {_norm(x) for x in cfg.get("noise") or []}
        self.trailing = {_norm(x) for x in cfg.get("trailing") or []}
        self.mode = "talk"
        self.proposal = None
        self.speech_proposal = None
        self.speech_t = 0
        self.dec = codecs.decoder(cfg.get("codec") or "opus", wire.UP_RATE)
        self.enc = codecs.encoder(cfg.get("codec") or "opus", wire.DOWN_RATE)
        self.vad = models.Vad()
        self.mind = engine.brain.mind() if engine.brain else None
        self.static: list[int] | None = None
        self.history: list[tuple[str, str]] = []
        self.rest = np.zeros(0, np.float32)
        self.preroll: deque = deque(maxlen=PREROLL_WINDOWS)
        self.utt: list[np.ndarray] = []
        self.phase = "idle"
        self.run = self.sil = self.speech_windows = self.resume = 0
        self.t_end = 0                       # phone clock at the end of the newest audio
        self.eos_t = 0
        self.eos_wall = 0.0
        self.spec = 0                        # bumped to cancel speculative work
        self.recheck_sid = -1                # the speculation a second hearing was started for
        self.rechecking = False
        self.heard: models.Heard | None = None
        self.turn_p: float | None = None
        self.answer: asyncio.Future | None = None
        self.partial = ""
        self.partial_evt = asyncio.Event()
        self.utt_n = 0
        self.out_seq = 0
        self.speaking: dict | None = None    # {"utt", "text", "until"}
        self.held = False
        self.gate = asyncio.Event()
        self.gate.set()
        self.speaker: asyncio.Task | None = None
        self.say_q: asyncio.Queue = asyncio.Queue()
        self.tasks: set[asyncio.Task] = set()
        self.closed = False
        self._spawn(self._say_loop())
        self._warm()

    # ── plumbing ──────────────────────────────────────────────────────────
    def _spawn(self, coro) -> asyncio.Task:
        t = asyncio.ensure_future(coro)
        self.tasks.add(t)
        t.add_done_callback(self._done)
        return t

    def _done(self, t: asyncio.Task) -> None:
        self.tasks.discard(t)
        if not t.cancelled() and t.exception():
            log.error("call %s: task failed", self.id, exc_info=t.exception())

    def emit(self, ev: str, **data) -> None:
        if not self.closed:
            self.send(wire.jframe({"ev": ev, **data}))

    def close(self) -> None:
        self.closed = True
        self.spec += 1
        for t in list(self.tasks):
            t.cancel()

    # ── the prompt ────────────────────────────────────────────────────────
    def _messages(self, said: str, lang: str) -> list[dict]:
        msgs = [{"role": "system", "content": self.system}]
        for i, (u, a) in enumerate(self.shots):
            msgs += [{"role": "user", "content": u}, {"role": "assistant", "content": a}]
        for u, a in self.history[-HISTORY:]:
            msgs += [{"role": "user", "content": "SAID: " + u}, {"role": "assistant", "content": a}]
        msgs.append({"role": "user", "content": f"{self.state}\nLANG: {lang}\nSAID: {said}"})
        return msgs

    def _static(self) -> list[int]:
        """The tokens every prompt of this call begins with: the rules and the examples."""
        if self.static is None:
            brain, keep = self.e.brain, (self.history, self.state)
            try:
                self.history, self.state = [], "A"
                a = brain.render(self._messages("a", "en"))
                self.history, self.state = [("b", "SAY b")], "B"
                b = brain.render(self._messages("b", "tr"))
            finally:
                self.history, self.state = keep
            k = 0
            while k < min(len(a), len(b)) and a[k] == b[k]:
                k += 1
            self.static = a[:k]
        return self.static

    def _warm(self) -> None:
        """Evaluate the prompt up to the caller's words, ahead of them."""
        if not self.mind:
            return
        brain, mind, lang = self.e.brain, self.mind, self.lang

        def job():
            static = self._static()
            a, b = brain.render(self._messages("a", lang)), brain.render(self._messages("b c", lang))
            k = 0
            while k < min(len(a), len(b)) and a[k] == b[k]:
                k += 1
            brain.warm(mind, static, a[:max(k, len(static))])
        fut = self.e.gpu.submit(2, job, alive=lambda: not self.closed)
        fut.add_done_callback(lambda f: f.exception() and log.warning("warm failed: %s", f.exception()))

    # ── hearing ───────────────────────────────────────────────────────────
    def feed(self, t_ms: int, packet: bytes) -> None:
        pcm = self.dec.decode(packet[:wire.MAX_PACKET])[:wire.DOWN_RATE // 10]   # one packet is 20 ms; never more than 100
        if not len(pcm):
            return
        self.t_end = t_ms + len(pcm) * 1000 // models.RATE
        self.rest = np.concatenate([self.rest, pcm.astype(np.float32) / 32768.0])
        n = models.Vad.WINDOW
        while len(self.rest) >= n:
            w, self.rest = self.rest[:n], self.rest[n:]
            self._window(w, self.vad.prob(w))

    def _now_t(self) -> int:
        return self.t_end - len(self.rest) * 1000 // models.RATE

    def _is_speaking(self) -> bool:
        s = self.speaking
        return bool(s) and time.monotonic() < s["until"]

    def _window(self, w: np.ndarray, p: float) -> None:
        if self.phase == "idle":
            self.preroll.append(w)
            if p >= ON and self.run == 0:
                self.speech_t = self._now_t() - WIN_MS
                self.speech_proposal = self.proposal
            self.run = self.run + 1 if p >= ON else 0
            need = BARGE_WINDOWS if self._is_speaking() else START_WINDOWS
            if self.run >= need:
                self.phase, self.utt = "speech", list(self.preroll)
                self.speech_windows, self.sil, self.run = need, 0, 0
                self.preroll.clear()
                self.emit("speech", on=True, speech_t=self.speech_t, proposal=self.speech_proposal)
                if self._is_speaking() or (self.speaker and not self.speaker.done()):
                    self.held = True
                    self.gate.clear()
                    self.emit("hold", utt=self.speaking["utt"] if self.speaking else self.utt_n)
                self._warm()
            return
        if self.phase == "full":
            # The clip is as long as the recogniser takes and is being read.
            # What comes meanwhile waits in the pre-roll for the next one;
            # nothing more is queued until this one is committed.
            self.preroll.append(w)
            return
        self.utt.append(w)
        if self.phase == "speech":
            if p >= OFF:
                self.sil = 0
                self.speech_windows += 1
            else:
                self.sil += 1
            long = len(self.utt) * WIN_MS >= MAX_UTT_S * 1000
            if self.sil >= KICK_WINDOWS or long:
                # An utterance that reaches the cap is closed there, once: it
                # used to flip between pause and speech on every window, each
                # flip a recognition of the whole clip (324 queued in a minute).
                self.phase, self.resume = ("full" if long else "pause"), 0
                self.eos_t = self._now_t() - self.sil * WIN_MS
                self.eos_wall = time.monotonic() - self.sil * WIN_MS / 1000
                self._speculate(force=long)
            return
        # pause
        if p >= ON:
            self.resume += 1
            if self.resume >= RESUME_WINDOWS:
                self.spec += 1
                self.phase, self.sil = "speech", 0
                self.speech_windows += self.resume
            return
        self.resume = 0
        self.sil += 1
        self._maybe_commit()

    def _speculate(self, force: bool = False) -> None:
        self.spec += 1
        sid = self.spec
        self.heard = self.turn_p = self.answer = None
        self.partial = ""
        self.partial_evt.clear()
        if force:
            self.turn_p = 1.0
        audio = np.concatenate(self.utt)
        self._spawn(self._speculation(sid, audio, force))

    async def _speculation(self, sid: int, audio: np.ndarray, force: bool) -> None:
        e = self.e
        turn = None if force else self.loop.run_in_executor(e.cpu, e.turn.complete, audio)
        # A word or two is too little to change language on: the Turkish for
        # "okay" was heard as "come on" whenever the other language could win.
        langs = self.langs if self.speech_windows * WIN_MS >= 1500 else (self.lang,)
        try:
            heard = await e.gpu.submit(0, e.stt.hear, audio, langs, self.lang, self.hints,
                                       alive=lambda: sid == self.spec and not self.closed)
        except Exception:
            log.exception("call %s: recognition failed", self.id)
            heard = None
        if heard is None:
            # No words for this clip: it failed, or its turn was taken before
            # it ran. A clip closed at the cap has no later silence to try
            # again on, and one whose recognition failed would wait for ever:
            # either way the line goes back to listening and says what was lost.
            if not self.closed and (force or sid == self.spec):
                self._lost()
            return
        if turn is not None:
            p = await turn
            if sid == self.spec:
                self.turn_p = p
        if sid != self.spec:
            return
        letters = [c for c in heard.text if c.isalpha()]
        if len(letters) > 3 and all(c.isupper() for c in letters):
            # Whisper sometimes shouts. What is handed on should not.
            t = heard.text.replace("I", "\u0131").replace("\u0130", "i") if heard.lang == "tr" else heard.text
            t = t.lower()
            heard.text = t[:1].replace("i", "\u0130").upper() + t[1:] if heard.lang == "tr" else t.capitalize()
        self.heard = heard
        if self.mode == "talk" and self.mind and self._screen(heard) is None:
            ids_for = (heard.text, heard.lang)
            brain, mind = e.brain, self.mind

            def on_text(text: str) -> None:
                def put():
                    if sid == self.spec:
                        self.partial = text
                        self.partial_evt.set()
                self.loop.call_soon_threadsafe(put)

            def job():
                return brain.answer(mind, self._static(), brain.render(self._messages(*ids_for)), on_text,
                                    lambda: sid != self.spec)
            self.answer = e.gpu.submit(1, job, alive=lambda: sid == self.spec and not self.closed)
        self._maybe_commit()

    def _lost(self) -> None:
        if self.phase not in ("pause", "full"):
            return
        was_held, self.held = self.held, False
        self.phase, self.utt, self.run, self.sil = "idle", [], 0, 0
        self.heard = None
        self.vad.reset()
        self.emit("speech", on=False)
        self.emit("heard", text="", lang=self.lang, conf={}, eos_t=self.eos_t, dropped="lost", mode=self.mode)
        if was_held:
            self.gate.set()
            self.emit("resume", utt=self.speaking["utt"] if self.speaking else self.utt_n)

    def _screen(self, h: models.Heard) -> str | None:
        """Why this must not be taken as something the caller said, or None."""
        text = _norm(h.text)
        speech_ms = self.speech_windows * WIN_MS
        if not text:
            return "empty"
        if speech_ms < MIN_SPEECH_MS:
            return "too_short"
        if h.no_speech > 0.6 and h.avg_logprob < -0.8:
            return "no_speech"
        if h.avg_logprob < -1.1:
            return "low_confidence"
        if h.compression > 2.4:
            return "garbled"
        if text in self.noise:
            return "noise_phrase"
        s = self.speaking
        if self.held and s and _echo_of(h.text, s["text"]):
            return "echo"
        return None

    def _maybe_commit(self) -> None:
        if self.phase not in ("pause", "full") or self.heard is None:
            return
        if self.phase == "full":
            return self._commit()
        words = _norm(self.heard.text).split()
        if self.recheck_sid == self.spec:
            if self.rechecking:
                return
        elif (self.mode == "confirm" and 0 < len(words) <= RECHECK_WORDS
              and self.heard.avg_logprob < RECHECK_BELOW):
            self.recheck_sid, self.rechecking = self.spec, True
            self._spawn(self._recheck(self.spec, np.concatenate(self.utt)))
            return
        done = (self.turn_p or 0.0) >= 0.5 and not (words and words[-1] in self.trailing)
        if self.sil >= (SHORT_WINDOWS if done else LONG_WINDOWS):
            self._commit()

    async def _recheck(self, sid: int, audio: np.ndarray) -> None:
        e = self.e
        try:
            again = await e.gpu.submit(0, e.stt.hear, audio, (self.heard.lang,), self.heard.lang, None,
                                       alive=lambda: sid == self.spec and not self.closed)
        except Exception:
            log.exception("call %s: second hearing failed", self.id)
            again = None
        if sid != self.spec or self.closed:
            return
        self.rechecking = False
        h = self.heard
        # Only the confidence is taken, and only for the same words: the
        # answer was already begun on these.
        if again is not None and h is not None and _norm(again.text) == _norm(h.text):
            log.info("call %s: hearing confidence %.3f -> %.3f", self.id, h.avg_logprob, again.avg_logprob)
            h.avg_logprob, h.no_speech = again.avg_logprob, again.no_speech
        self._maybe_commit()

    def _commit(self) -> None:
        heard, sid = self.heard, self.spec
        speech_ms, waited = self.speech_windows * WIN_MS, self.sil * WIN_MS
        drop = self._screen(heard)
        self.phase, self.utt, self.run, self.sil = "idle", [], 0, 0
        self.vad.reset()
        self.emit("speech", on=False)
        conf = {"avg_logprob": round(heard.avg_logprob, 3), "no_speech": round(heard.no_speech, 3),
                "speech_ms": speech_ms, "words": len(heard.text.split())}
        turn = {"eos_t": self.eos_t, "stt_ms": heard.ms, "turn_p": round(self.turn_p or 0.0, 2),
                "silence_ms": waited, "speech_ms": speech_ms}
        self.emit("heard", text=heard.text, lang=heard.lang, conf=conf, eos_t=self.eos_t, dropped=drop,
                  mode=self.mode, speech_t=self.speech_t, proposal=self.speech_proposal)
        was_held, self.held = self.held, False
        if drop:
            self.spec += 1
            if was_held:
                self.gate.set()
                self.emit("resume", utt=self.speaking["utt"] if self.speaking else self.utt_n)
            return
        if was_held:
            self._cut()
        if heard.lang in self.langs:
            self.lang = heard.lang
        if self.mode != "talk" or self.answer is None:
            return
        self._spawn(self._reply(sid, heard, turn))

    def _cut(self) -> None:
        """Stop what is being said: the caller spoke over it."""
        utt = self.speaking["utt"] if self.speaking else self.utt_n
        if self.speaker and not self.speaker.done():
            self.speaker.cancel()
        while not self.say_q.empty():
            self.say_q.get_nowait()
        self.speaking = None
        self.gate.set()
        self.emit("flush", utt=utt)

    # ── answering ─────────────────────────────────────────────────────────
    async def _reply(self, sid: int, heard: models.Heard, turn: dict) -> None:
        answer, t0 = self.answer, time.monotonic()
        spoken, utt, pieces = 0, None, None
        while not answer.done():
            self.partial_evt.clear()
            text = self.partial
            if text.startswith("SAY ") and utt is None:
                cut = models.first_clause(text[4:])
                if cut and text[4:4 + cut].strip() not in ("?", ""):
                    utt, pieces = self._open_utt(heard.lang, turn)
                    piece = text[4:4 + cut]
                    mid = piece.rstrip()[-1:] not in ".!?…,;:"
                    pieces.put_nowait(piece.rstrip() + models.TurkishVoice.SOFT if mid else piece)
                    spoken = 4 + cut
            waiter = asyncio.ensure_future(self.partial_evt.wait())
            await asyncio.wait({waiter, answer}, return_when=asyncio.FIRST_COMPLETED)
            waiter.cancel()
        if sid != self.spec:
            if pieces:
                pieces.put_nowait(None)
            return
        if answer.result() is None:
            return
        line, first, fed = answer.result()
        turn.update(llm_first_ms=first, llm_fed=fed, llm_ms=int((time.monotonic() - t0) * 1000))
        self.history.append((heard.text, line))
        del self.history[:-HISTORY]
        if line.startswith("SAY"):
            body = line[3:].strip()
            if body in ("?", ""):
                if pieces:
                    pieces.put_nowait(None)
                self.history.pop()
                self.emit("line", kind="unclear", said=heard.text, lang=heard.lang, turn=turn)
                return
            if utt is None:
                utt, pieces = self._open_utt(heard.lang, turn)
                spoken = 0
                rest = body
            else:
                rest = line[spoken:].strip()
            if rest:
                pieces.put_nowait(rest)
            pieces.put_nowait(None)
            self.emit("line", kind="say", text=body, said=heard.text, lang=heard.lang, utt=utt, turn=turn)
        else:
            if pieces:
                pieces.put_nowait(None)
            m = re.match(r"DO\s+(\w+)\s*([^|]*?)\s*(?:\|\s*(.*))?$", line)
            if not m:
                self.history.pop()
                self.emit("line", kind="unclear", said=heard.text, lang=heard.lang, turn=turn)
                return
            self.emit("line", kind="do", verb=m.group(1).lower(), target=m.group(2).strip(),
                      text=(m.group(3) or "").strip(), said=heard.text, lang=heard.lang, turn=turn)
        self._warm()

    # ── speaking ──────────────────────────────────────────────────────────
    def _open_utt(self, lang: str, turn: dict | None = None, tag: str | None = None):
        self.utt_n = (self.utt_n + 1) & 0xFFFF
        pieces: asyncio.Queue = asyncio.Queue()
        self.say_q.put_nowait((self.utt_n, lang, pieces, turn, tag))
        return self.utt_n, pieces

    def say(self, text: str, lang: str | None, tag: str | None = None) -> int:
        utt, pieces = self._open_utt(lang or self.lang, None, tag)
        pieces.put_nowait(text)
        pieces.put_nowait(None)
        return utt

    async def _say_loop(self) -> None:
        while True:
            item = await self.say_q.get()
            self.speaker = asyncio.ensure_future(self._speak(*item))
            try:
                await self.speaker
            except asyncio.CancelledError:
                if self.closed:
                    raise
            except Exception:
                log.exception("call %s: speaking failed", self.id)

    def _synth(self, text: str, lang: str, cancel: threading.Event) -> asyncio.Queue:
        """Audio for `text` as float32 chunks on a queue, None at the end."""
        out: asyncio.Queue = asyncio.Queue()
        loop, e = self.loop, self.e
        put = lambda x: loop.call_soon_threadsafe(out.put_nowait, x)  # noqa: E731
        use_tr = lang == "tr" and (e.turkish_loaded or not e.english)
        if not use_tr:
            text = text.rstrip(models.TurkishVoice.SOFT)

        def turkish():
            try:
                v = e.turkish.get(timeout=10)
            except queue.Empty:
                return put(None)
            try:
                with v.lock:
                    for chunk in v.speak(text, self.voices.get("tr") or "female-01", self.pron):
                        if cancel.is_set():
                            break
                        put(np.asarray(chunk, np.float32))
            except Exception:
                log.exception("Turkish voice failed")
            finally:
                e.turkish.put(v)
                put(None)

        def english():
            try:
                for chunk in e.english.speak(text, self.voices.get("en") or "af_heart"):
                    if cancel.is_set():
                        break
                    put(chunk)
            except Exception:
                log.exception("English voice failed")
            finally:
                put(None)
        if use_tr:
            loop.run_in_executor(e.cpu, turkish)
        elif e.english:
            e.gpu.submit(1, english)
        else:
            put(None)
        return out

    async def _speak(self, utt: int, lang: str, pieces: asyncio.Queue, turn: dict | None, tag: str | None) -> None:
        cancel = threading.Event()
        n, first, sent_ms, said = wire.DOWN_RATE // 50, None, 0, ""
        tail = np.zeros(0, np.int16)
        t0 = time.monotonic()
        self.speaking = {"utt": utt, "text": "", "until": time.monotonic() + 30}
        try:
            while True:
                text = await pieces.get()
                if text is None:
                    break
                said = (said + " " + text.rstrip(models.TurkishVoice.SOFT)).strip()
                self.speaking["text"] = said
                chunks = self._synth(text, lang, cancel)
                while True:
                    chunk = await chunks.get()
                    if chunk is None:
                        break
                    pcm = np.concatenate([tail, (np.clip(chunk, -1, 1) * 32767).astype(np.int16)])
                    k = len(pcm) // n * n
                    tail = pcm[k:]
                    for i in range(0, k, n):
                        await self.gate.wait()
                        for pkt in self.enc.encode(pcm[i:i + n]):
                            if first is None:
                                first = time.monotonic()
                                wait = int((first - self.eos_wall) * 1000) if turn else None
                                if turn is not None:
                                    turn.update(tts_first_ms=int((first - t0) * 1000), out_ms=wait)
                                self.emit("utt", utt=utt, text=said, lang=lang, tag=tag,
                                          eos_t=turn["eos_t"] if turn else None, turn=turn)
                            self.out_seq += 1
                            self.send(wire.frame(wire.A_DOWN, struct.pack(">H", utt) + pkt))
                            sent_ms += wire.FRAME_MS
                    # how long the phone will be playing this: it started at `first`
                    self.speaking["until"] = (first or time.monotonic()) + sent_ms / 1000 + 0.6
                    await asyncio.sleep(0)
            if len(tail) and first is not None:
                pad = np.concatenate([tail, np.zeros(n - len(tail), np.int16)])
                for pkt in self.enc.encode(pad):
                    self.send(wire.frame(wire.A_DOWN, struct.pack(">H", utt) + pkt))
            self.emit("utt_end", utt=utt, text=said, ms=sent_ms, tag=tag, spoke=first is not None)
        except asyncio.CancelledError:
            cancel.set()
            self.emit("utt_end", utt=utt, text=said, ms=sent_ms, tag=tag, cut=True, spoke=first is not None)
            raise

    # ── what the daemon asks ──────────────────────────────────────────────
    def op(self, m: dict) -> None:
        op = m.get("op")
        if op == "state":
            self.state = m.get("text") or ""
            if "hints" in m:
                self.hints = m.get("hints") or {}
            if self.phase == "idle":
                self._warm()
        elif op == "mode":
            self.mode = "confirm" if m.get("mode") == "confirm" else "talk"
            self.proposal = m.get("proposal") if self.mode == "confirm" else None
        elif op == "say":
            self.say(m.get("text") or "", m.get("lang"), m.get("tag"))
        elif op == "note":
            self.history.append((m.get("said") or "", m.get("reply") or ""))
            del self.history[:-HISTORY]
        elif op == "played":
            s = self.speaking
            if s and s["utt"] == m.get("utt"):
                s["until"] = time.monotonic() + 0.25
        elif op == "respond":
            self._spawn(self._respond(m.get("text") or "", m.get("lang") or self.lang, m.get("eos_t") or 0))
        elif op == "cut":
            self._cut()

    async def _respond(self, text: str, lang: str, eos_t: int) -> None:
        """Answer words the daemon hands back (said while a confirmation was pending)."""
        self.spec += 1
        sid = self.spec
        self.partial, self.eos_wall = "", time.monotonic()
        self.partial_evt.clear()
        brain, mind = self.e.brain, self.mind

        def on_text(t: str) -> None:
            def put():
                if sid == self.spec:
                    self.partial = t
                    self.partial_evt.set()
            self.loop.call_soon_threadsafe(put)
        self.answer = self.e.gpu.submit(1, lambda: brain.answer(
            mind, self._static(), brain.render(self._messages(text, lang)), on_text, lambda: sid != self.spec))
        heard = models.Heard(text, lang, 0.0, 0.0, 1.0)
        await self._reply(sid, heard, {"eos_t": eos_t, "respond": True})


async def serve(path: str, idle_exit: float = 0.0) -> None:
    engine = Engine(int(os.environ.get("DIVAN_TALK_VOICES", "2")))
    loader = asyncio.ensure_future(engine.load())
    stop = asyncio.Event()
    build, last_call = wire.build(), [time.monotonic()]

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        line: Line | None = None

        def send(data: bytes) -> None:
            if not writer.is_closing():
                writer.write(data)
        try:
            while True:
                kind, payload = await wire.read_frame(reader)
                if kind == wire.A_UP:
                    if line and len(payload) > 4:
                        line.feed(struct.unpack_from(">I", payload)[0], payload[4:])
                    continue
                m = json.loads(payload)
                op = m.get("op")
                if op == "stats":
                    send(wire.jframe({"ev": "stats", **engine.stats()}))
                elif op == "open" and line is None:
                    if m.get("build") not in (None, build):
                        # Other code than ours on the other end. It is told, and
                        # decides for itself; nothing a client says stops an
                        # engine, which may be serving everybody on the computer.
                        send(wire.jframe({"ev": "error", "message": "build", "build": build}))
                        break
                    await engine.ready.wait()
                    if engine.error or not engine.stt:
                        send(wire.jframe({"ev": "error", "message": engine.error or "models did not load"}))
                        break
                    line = Line(engine, send, m)
                    engine.calls.add(line)
                    send(wire.jframe({"ev": "ready", "voices": engine.stats()["voices"],
                                      "capabilities": [wire.CONFIRM_TIMELINE]}))
                elif op == "close":
                    break
                elif line:
                    line.op(m)
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        except Exception:
            log.exception("engine connection failed")
        finally:
            if line:
                line.close()
                engine.calls.discard(line)
                last_call[0] = time.monotonic()
            writer.close()

    if os.path.exists(path):
        os.unlink(path)
    server = await asyncio.start_unix_server(handle, path=path)
    os.chmod(path, int(os.environ.get("DIVAN_TALK_SOCKET_MODE", "600"), 8))
    log.info("talk engine listening on %s", path)
    for sig in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(sig, stop.set)

    async def idle() -> None:
        while idle_exit > 0:
            await asyncio.sleep(15)
            if not engine.calls and time.monotonic() - last_call[0] > idle_exit:
                log.info("nobody has called for %d s: leaving", idle_exit)
                stop.set()
    watcher = asyncio.ensure_future(idle())
    await stop.wait()
    watcher.cancel()
    server.close()
    loader.cancel()
    try:
        os.unlink(path)
    except OSError:
        pass


def main() -> None:
    ap = argparse.ArgumentParser(description="Divan talk engine")
    ap.add_argument("--socket")
    ap.add_argument("--fetch", action="store_true",
                    help="download and load every model once, say what was found, and leave: run it before "
                         "the first call, which would otherwise wait for several gigabytes")
    ap.add_argument("--idle-exit", type=float, default=0.0,
                    help="leave after this many seconds without a call (0: stay)")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    if args.fetch:
        async def fetch() -> int:
            engine = Engine(1)
            await engine.load()
            print(json.dumps(engine.stats()))
            if not codecs.available():
                print("libopus was not found: calls will be carried as PCM, which a poor line may not keep up "
                      "with. Install it (`brew install opus`) or name it in DIVAN_OPUS_LIB.", file=sys.stderr)
            return 1 if engine.error else 0
        raise SystemExit(asyncio.run(fetch()))
    if not args.socket:
        ap.error("--socket is needed")
    asyncio.run(serve(args.socket, args.idle_exit))


if __name__ == "__main__":
    main()
