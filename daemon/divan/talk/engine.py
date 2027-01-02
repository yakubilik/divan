"""The talk engine: a process that hears, and says what the daemon answers.

    python -m divan.talk.engine --socket /path/to/talk.sock

One connection is one call. The engine is given the call's word lists when the
call opens, so it reads no language pack and no daemon state, and one engine
can serve the daemons of everyone on a shared computer: the models are loaded
once and the GPU is queued rather than fought over. What to answer is decided
by the daemon, on its owner's own Claude sign-in (`talker.py`), and streamed
back here a clause at a time (`reply`).

What happens after the caller stops speaking, in audio time (docs/TALK.md):

     0 ms  last speech window
    64 ms  two silent windows: recognition starts on what was said so far,
           and the end-of-turn model reads the audio
   ~400 ms  the words are known; the turn is committed once the silence is
           long enough for what the end-of-turn model said: 288 ms when it
           heard a finished sentence, 1 s when it did not or when the words
           end on one that promises more. `heard` goes to the daemon, which
           asks the answering model
   ~960 ms  the first clause of the answer comes back and is given to the voice
   hold     no sound of it leaves before the caller has been silent this long
           (`hold.HOLD_MS` to begin with, longer for a caller who gets cut
           off); then `settled` tells the daemon the turn stands

Speech that resumes before the commit cancels all of it and nothing was said.
Speech that resumes after the commit but inside the hold drops the answer
unheard (`retract`), and the turn goes on: what is committed next is the whole
of it, earlier words and new ones, as one turn that `merges` the dropped one.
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
from dataclasses import replace

import numpy as np

from . import codec as codecs
from . import hold as holds
from . import models, wire
from .dictation import Dictation

log = logging.getLogger("divan.talk.engine")

WIN_MS = 32
START_WINDOWS = 3          # ~100 ms of speech starts an utterance
BARGE_WINDOWS = 8          # ~250 ms while the engine itself is speaking
KICK_WINDOWS = 2           # silence before recognition starts
RESUME_WINDOWS = 2         # speech that cancels a pause
SHORT_WINDOWS = 9          # ~288 ms: commit after a finished sentence
LONG_WINDOWS = 31          # ~1 s: commit after an unfinished one
PREROLL_WINDOWS = 10
MAX_UTT_S = 28             # what the recogniser takes at once
CUT_BACK_WINDOWS = 125     # a longer turn is cut at its quietest place in the last 4 s
MAX_PARTS = 8              # and after this many cuts (nearly four minutes of unbroken sound) it is taken as it is
ON, OFF = 0.5, 0.35
MIN_SPEECH_MS = 200
QUIET_GAP_S = 0.16         # no frames arriving after speech (a muted line): wall-clock silence follows
MAX_SAY_CHARS = 2000       # spoken utterances stay bounded on a shared engine
SAY_CHUNK_CHARS = 240      # and yield the GPU thread between clauses so hearing is never starved
# The recogniser's hint (the names of the chats and projects) helps it spell
# names, but it costs a short answer its confidence and even its words: a
# call's "yes" was heard at -1.02 with a hint ending in a clipped chat title
# and -0.21 without one, where -0.8 is the bar a yes must clear; with long
# titles in it the same clip was written "evit". While a proposal waits for
# its yes or no (the only time the confidence decides anything) what is
# expected has no names to spell, so it is heard without the hint. It used to
# be heard twice instead, the second time without it, keeping the words of
# the first: wrong words stayed wrong.


class Gpu:
    """The one thread MLX runs on. Lower `prio` first: hearing before
    speaking, so a caller who has stopped speaking never waits behind
    somebody else's answer being voiced."""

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
            # Once through each, on something of a real size: the first use of
            # a model compiles its kernels, and that is a second nobody on a
            # call should be the one to wait for.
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
                "build": wire.build(),
                "ready": self.ready.is_set(), "error": self.error,
                "voices": {"tr": self.turkish_loaded, "en": bool(self.english)}}


def _norm(text: str) -> str:
    # The dotted capital I of Turkish casefolds to an i and a combining dot,
    # which then matches nothing: a phrase from the noise list was let through.
    text = text.replace("\u0130", "i").casefold().replace("\u0307", "")
    return " ".join(re.sub(r"[^\w\s]", " ", text).split())


def _past_echo(heard: str, spoken: str) -> str:
    """`heard` without the call's own words at its head, when the microphone
    caught the end of an answer and then the caller: "I'm listening. What is
    new?" was only ever half theirs (28 Dec 2026). Only whole sentences that
    are whole sentences of the call too, all of it or three words and more:
    "Push to main." said over "I will not push to main." is the caller's."""
    said = [x for x in map(_norm, re.split(r"[.!?\u2026]+(?:\s|$)", spoken)) if x]
    whole = {" ".join(said[i:j]) for i in range(len(said)) for j in range(i + 1, len(said) + 1)}
    for end in reversed([m.end() for m in re.finditer(r"[.!?\u2026]+(?=\s)", heard)]):
        head = _norm(heard[:end])
        if head in whole and (len(head.split()) >= 3 or head == " ".join(said)):
            return heard[end:].strip()
    return heard


def _joined(parts: list[models.Heard], lang: str) -> models.Heard:
    """One turn's words, from the clips it was recognised in, as sure as
    they are on the whole: each counts for as much as it says."""
    size = sum(len(h.text) for h in parts)

    def mean(key: str) -> float:
        return sum(getattr(h, key) * len(h.text) for h in parts) / size
    return models.Heard(" ".join(h.text for h in parts), parts[-1].lang or lang, mean("avg_logprob"),
                        mean("no_speech"), mean("compression"), sum(h.ms for h in parts))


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


def _trim_say(text: str) -> str:
    if len(text) <= MAX_SAY_CHARS:
        return text
    cut = text.rfind(" ", 0, MAX_SAY_CHARS)
    return text[:cut if cut > MAX_SAY_CHARS // 2 else MAX_SAY_CHARS]


def _say_clauses(text: str) -> list[str]:
    pieces: list[str] = []
    for part in re.split(r"(?<=[.!?…;:\n])\s+", text.strip()):
        while len(part) > SAY_CHUNK_CHARS:
            cut = part.rfind(" ", 0, SAY_CHUNK_CHARS)
            if cut <= 0:
                cut = SAY_CHUNK_CHARS
            pieces.append(part[:cut].strip())
            part = part[cut:].lstrip()
        if part:
            pieces.append(part)
    out: list[str] = []
    for piece in pieces:
        if out and len(out[-1]) + 1 + len(piece) <= SAY_CHUNK_CHARS:
            out[-1] = out[-1] + " " + piece
        else:
            out.append(piece)
    return out


class Line:
    """One call."""

    def __init__(self, engine: Engine, send, cfg: dict):
        self.e, self.send, self.loop = engine, send, asyncio.get_running_loop()
        self.id = str(cfg.get("call") or "?")
        self.lang = cfg.get("lang") or "en"
        self.langs = tuple(cfg.get("langs") or (self.lang,))
        self.hints = cfg.get("hints") or {}
        self.voices = cfg.get("voices") or {}
        self.pron = cfg.get("pronunciations") or {}
        self.noise = {_norm(x) for x in cfg.get("noise") or []}
        # Each as its words: "or else" is two, and a sentence ends on it when its last two are those.
        self.trailing = {tuple(_norm(x).split()) for x in cfg.get("trailing") or []} - {()}
        self.hold_ms = holds.clamp(cfg.get("hold_ms") or holds.HOLD_MS)
        self.cutoffs = 0
        self.pend: dict | None = None        # a committed turn whose answer is held back
        self.merging: dict | None = None     # the turn the utterance being heard continues
        self.barge_cutoff = False
        self.release = asyncio.Event()       # clear while an answer is held back
        self.release.set()
        self.mode = "talk"
        self.proposal = None
        self.speech_proposal = None
        self.speech_t = 0
        self.dec = codecs.decoder(cfg.get("codec") or "opus", wire.UP_RATE)
        self.enc = codecs.encoder(cfg.get("codec") or "opus", wire.DOWN_RATE)
        self.vad = models.Vad()
        self.rest = np.zeros(0, np.float32)
        self.preroll: deque = deque(maxlen=PREROLL_WINDOWS)
        self.utt: list[np.ndarray] = []
        self.loud: list[float] = []          # how much speech each window of the clip held
        self.parts: list[dict] = []          # the clips of this turn before the one being heard: {"heard", "lost"}
        self.echo = ""                       # what the call was saying when this turn began over it
        self.phase = "idle"
        self.run = self.sil = self.speech_windows = self.resume = 0
        self.t_end = 0                       # phone clock at the end of the newest audio
        self.eos_t = 0
        self.eos_wall = 0.0
        self.spec = 0                        # bumped to cancel speculative work
        self.heard: models.Heard | None = None
        self.turn_p: float | None = None
        self.turn_of: dict[int, dict] = {}   # a committed utterance's numbers, for the answer's first sound
        self.replies: dict = {}              # answers being spoken: n -> {"utt", "pieces", "spoken"}
        self.over: set = set()               # answers no longer wanted: spoken over, or answered past
        self.utt_n = 0
        self.out_seq = 0
        self.speaking: dict | None = None    # {"utt", "text", "until"}
        self.held = False
        self.gate = asyncio.Event()
        self.gate.set()
        self.speaker: asyncio.Task | None = None
        self.say_q: asyncio.Queue = asyncio.Queue()
        self.last_feed = 0.0
        self._quiet_wake = asyncio.Event()
        self.tasks: set[asyncio.Task] = set()
        self.closed = False
        self._spawn(self._say_loop())
        self._spawn(self._quiet_loop())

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

    # ── hearing ───────────────────────────────────────────────────────────
    def feed(self, t_ms: int, packet: bytes) -> None:
        pcm = self.dec.decode(packet[:wire.MAX_PACKET])[:wire.DOWN_RATE // 10]   # one packet is 20 ms; never more than 100
        if not len(pcm):
            return
        self.last_feed = time.monotonic()
        self.t_end = t_ms + len(pcm) * 1000 // models.RATE
        self.rest = np.concatenate([self.rest, pcm.astype(np.float32) / 32768.0])
        n = models.Vad.WINDOW
        while len(self.rest) >= n:
            w, self.rest = self.rest[:n], self.rest[n:]
            self._window(w, self.vad.prob(w))
        if self._needs_silence():
            self._quiet_wake.set()

    def _needs_silence(self) -> bool:
        return self.phase in ("speech", "pause") or self.pend is not None or self.held

    async def _quiet_loop(self) -> None:
        """When a muted client stops sending frames right after speech, feed
        wall-clock silence so the turn commits and any hold releases."""
        n = models.Vad.WINDOW
        zeros = np.zeros(n, np.float32)
        step_s = WIN_MS / 1000
        while not self.closed:
            await self._quiet_wake.wait()
            self._quiet_wake.clear()
            reset_vad = False
            while not self.closed and self.last_feed > 0 and self._needs_silence():
                gap = time.monotonic() - self.last_feed
                if gap < QUIET_GAP_S:
                    await asyncio.sleep(QUIET_GAP_S - gap)
                    continue
                if len(self.rest):
                    pad = n - len(self.rest)
                    w = np.concatenate([self.rest, np.zeros(pad, np.float32)])
                    self.rest = np.zeros(0, np.float32)
                    self.t_end += pad * 1000 // models.RATE
                    self._window(w, self.vad.prob(w))
                else:
                    if not reset_vad:
                        self.vad.reset()
                        reset_vad = True
                    self.t_end += WIN_MS
                    self._window(zeros, 0.0)
                if self._needs_silence():
                    await asyncio.sleep(step_s)

    def _now_t(self) -> int:
        return self.t_end - len(self.rest) * 1000 // models.RATE

    def _is_speaking(self) -> bool:
        s = self.speaking
        return bool(s) and time.monotonic() < s["until"]

    def _window(self, w: np.ndarray, p: float) -> None:
        if self.phase == "idle" and self.pend is not None:
            return self._holding(w, p)
        if self.phase == "idle":
            self.preroll.append(w)
            if p >= ON and self.run == 0:
                self.speech_t = self._now_t() - WIN_MS
                self.speech_proposal = self.proposal
            self.run = self.run + 1 if p >= ON else 0
            need = BARGE_WINDOWS if self._is_speaking() else START_WINDOWS
            if self.run >= need:
                self.phase, self.utt = "speech", list(self.preroll)
                self.loud, self.parts, self.echo = [p] * len(self.utt), [], ""
                self.speech_windows, self.sil, self.run = need, 0, 0
                self.preroll.clear()
                self.emit("speech", on=True, speech_t=self.speech_t, proposal=self.speech_proposal)
                if self._is_speaking() or (self.speaker and not self.speaker.done()):
                    s = self.speaking
                    # Spoken over this soon after an answer to a few words began:
                    # the caller had not finished. Counted once the words are in.
                    self.barge_cutoff = bool(
                        s and s.get("first") and s.get("asked_ms") is not None
                        and s["asked_ms"] <= holds.CUT_SHORT_MS
                        and (time.monotonic() - need * WIN_MS / 1000 - s["first"]) * 1000 <= holds.CUT_SOON_MS)
                    self.held = True
                    self.gate.clear()
                    self.emit("hold", utt=self.speaking["utt"] if self.speaking else self.utt_n)
            return
        if self.phase == "full":
            # The clip is as long as the recogniser takes and is being read.
            # What comes meanwhile waits in the pre-roll for the next one;
            # nothing more is queued until this one is committed.
            self.preroll.append(w)
            return
        self.utt.append(w)
        self.loud.append(p)
        if self.phase == "speech":
            if p >= OFF:
                self.sil = 0
                self.speech_windows += 1
            else:
                self.sil += 1
            long = len(self.utt) * WIN_MS >= MAX_UTT_S * 1000
            if long and len(self.parts) < MAX_PARTS:
                return self._part()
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

    def _part(self) -> None:
        """The caller has spoken for as long as the recogniser takes at once
        and is still speaking: what there is goes to be recognised as a part
        of their turn, and the turn goes on. It used to be answered there, in
        the middle of a sentence. Cut where they were quietest, not where the
        clip ran out, which is in a word more often than not."""
        # Speech taken up again after a pause can be past the cap already; the recogniser takes 30 s.
        end = min(len(self.utt), (MAX_UTT_S + 1) * 1000 // WIN_MS)
        at = min(range(end - CUT_BACK_WINDOWS, end), key=lambda i: (sum(self.loud[i - 1:i + 2]), -i)) + 1
        part = {"heard": None, "lost": False}
        audio = np.concatenate(self.utt[:at])
        self.parts.append(part)
        self.utt, self.loud = self.utt[at:], self.loud[at:]
        self._spawn(self._hear_part(part, audio))

    async def _hear_part(self, part: dict, audio: np.ndarray) -> None:
        try:
            part["heard"] = await self.e.gpu.submit(0, self.e.stt.hear, audio, self.langs, self.lang,
                                                    None if self.mode == "confirm" else self.hints, alive=lambda: not self.closed)
        except Exception:
            log.exception("call %s: recognition failed", self.id)
        part["lost"] = part["heard"] is None
        self._maybe_commit()                 # the end of the turn may be waiting for it

    def _whole(self, last: models.Heard) -> models.Heard:
        """The words of the whole turn: its earlier clips, each let in as a
        turn of its own would be, and the last."""
        if not self.parts:
            return last
        good = [h for h in [*(x["heard"] for x in self.parts), last] if not self._unheard(h)]
        return _joined(good, self.lang) if good else last

    def _holding(self, w: np.ndarray, p: float) -> None:
        """A window while a committed turn's answer is held back."""
        pd = self.pend
        pd["tail"].append(w)
        pd["loud"].append(p)
        self.preroll.append(w)
        if p >= ON:
            self.run += 1
            if self.run >= RESUME_WINDOWS:
                self._resume()
            return
        self.run = 0
        pd["sil"] += 1
        if pd["sil"] * WIN_MS >= self.hold_ms:
            self._release()

    def _release(self) -> None:
        """The caller stayed silent for the hold: the turn stands, and its
        answer may be heard."""
        pd, self.pend = self.pend, None
        self.release.set()
        self.emit("settled", n=pd["n"], hold_ms=self.hold_ms)

    def _resume(self) -> None:
        """The caller spoke again inside the hold: they were not done. The
        answer is dropped before a sound of it was heard, and the turn goes on
        from where it was, the words before the pause included."""
        pd, self.pend = self.pend, None
        self._retract(pd["n"])
        self._cut_off("resumed")
        self.phase, self.utt = "speech", pd["utt"] + pd["tail"]
        self.loud, self.parts, self.echo = pd["loud"], pd["clips"], pd["echo"]
        self.speech_windows, self.sil, self.run = pd["speech_windows"] + self.run, 0, 0
        self.speech_t, self.speech_proposal = pd["speech_t"], pd["proposal"]
        self.merging = {"n": pd["n"], "parts": pd["parts"]}
        self.preroll.clear()
        self.emit("speech", on=True, speech_t=self.speech_t, proposal=self.speech_proposal)

    def _retract(self, n) -> None:
        """Drop whatever waits to be said, silently: nothing of it was heard,
        so there is no flush for the phone and no barge-in."""
        dropped = []
        while not self.say_q.empty():
            dropped.append(self.say_q.get_nowait())
        if self.speaker and not self.speaker.done():
            self.speaker.cancel()
        self._drop_replies()
        self.speaking = None
        self.release.set()
        self.emit("retract", n=n)
        for item in dropped:
            self.emit("utt_end", utt=item[0], text="", ms=0, tag=item[4], cut=True, spoke=False)

    def _cut_off(self, why: str) -> None:
        """The caller was cut off: they get a longer hold, this call and next."""
        self.cutoffs += 1
        self.hold_ms = holds.grow(self.hold_ms)
        self.emit("hold_ms", ms=self.hold_ms, why=why, cutoffs=self.cutoffs)

    def _speculate(self, force: bool = False) -> None:
        self.spec += 1
        sid = self.spec
        self.heard = self.turn_p = None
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
            hints = None if self.mode == "confirm" else self.hints
            heard = await e.gpu.submit(0, e.stt.hear, audio, langs, self.lang, hints,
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
        self._maybe_commit()

    def _lost(self) -> None:
        if self.phase not in ("pause", "full"):
            return
        was_held, self.held = self.held, False
        self.phase, self.utt, self.run, self.sil = "idle", [], 0, 0
        self.loud, self.parts, self.echo = [], [], ""
        self.heard = None
        self.vad.reset()
        merged, self.merging, self.barge_cutoff = self.merging, None, False
        self.emit("speech", on=False)
        self.emit("heard", text="", lang=self.lang, conf={}, eos_t=self.eos_t, dropped="lost", mode=self.mode,
                  merges=merged["n"] if merged else None)
        if was_held:
            self.gate.set()
            self.emit("resume", utt=self.speaking["utt"] if self.speaking else self.utt_n)

    def _unheard(self, h: models.Heard) -> str | None:
        """Why a recognition holds no words anybody said, or None."""
        text = _norm(h.text)
        if not text:
            return "empty"
        if h.no_speech > 0.6 and h.avg_logprob < -0.8:
            return "no_speech"
        if h.avg_logprob < -1.1:
            return "low_confidence"
        if h.compression > 2.4:
            return "garbled"
        return "noise_phrase" if text in self.noise else None

    def _screen(self, h: models.Heard) -> str | None:
        """Why this must not be taken as something the caller said, or None."""
        why = self._unheard(h)
        if why != "empty" and self.speech_windows * WIN_MS < MIN_SPEECH_MS:
            return "too_short"
        if not why and self.echo and _echo_of(h.text, self.echo):
            return "echo"
        return why

    def _maybe_commit(self) -> None:
        if self.phase not in ("pause", "full") or self.heard is None:
            return
        if any(x["heard"] is None and not x["lost"] for x in self.parts):
            return                           # an earlier clip of the turn is still being read
        if self.phase == "full":
            return self._commit()
        done = (self.turn_p or 0.0) >= 0.5 and not self._trails(self.heard.text)
        if self.sil >= (SHORT_WINDOWS if done else LONG_WINDOWS):
            self._commit()

    def _trails(self, text: str) -> bool:
        """Whether `text` ends on an entry of the trailing list, all its words."""
        words = tuple(_norm(text).split())
        return any(len(t) <= len(words) and words[-len(t):] == t for t in self.trailing)

    def _commit(self) -> None:
        if any(x["lost"] for x in self.parts):
            return self._lost()              # words are missing from its middle: not to be answered as if whole
        heard, sid, utt, sil = self._whole(self.heard), self.spec, self.utt, self.sil
        if self.held and self.speaking:
            self.echo = self.speaking["text"]
        if self.echo:
            heard = replace(heard, text=_past_echo(heard.text, self.echo))
        loud, clips, echo = self.loud, self.parts, self.echo
        speech_ms, waited = self.speech_windows * WIN_MS, self.sil * WIN_MS
        drop = self._screen(heard)
        merged, self.merging = self.merging, None
        barged, self.barge_cutoff = self.barge_cutoff, False
        self.phase, self.utt, self.run, self.sil = "idle", [], 0, 0
        self.loud, self.parts, self.echo = [], [], ""
        self.vad.reset()
        self.emit("speech", on=False)
        conf = {"avg_logprob": round(heard.avg_logprob, 3), "no_speech": round(heard.no_speech, 3),
                "speech_ms": speech_ms, "words": len(heard.text.split())}
        was_held, self.held = self.held, False
        if was_held and not drop:
            # Before the words: a read-back spoken over was not heard, and the
            # daemon must know that when it weighs a yes said over it.
            self._cut()
            if barged:
                self._cut_off("barged")
        # A clip closed at the cap is not held: the caller is still speaking,
        # and going on would only grow it past the cap again, once a window.
        capped = len(utt) * WIN_MS >= MAX_UTT_S * 1000
        hold = self.mode == "talk" and not drop and not capped
        turn = {"n": sid, "eos_t": self.eos_t, "stt_ms": heard.ms, "turn_p": round(self.turn_p or 0.0, 2),
                "silence_ms": waited, "speech_ms": speech_ms, "hold_ms": self.hold_ms if hold else 0,
                "merged": merged["parts"] if merged else 0, "_wall": self.eos_wall}
        self.emit("heard", text=heard.text, lang=heard.lang, conf=conf, eos_t=self.eos_t, dropped=drop,
                  mode=self.mode, n=sid, speech_t=self.speech_t, proposal=self.speech_proposal,
                  merges=merged["n"] if merged else None, hold_ms=self.hold_ms if hold else 0)
        if drop:
            self.spec += 1
            if was_held:
                self.gate.set()
                self.emit("resume", utt=self.speaking["utt"] if self.speaking else self.utt_n)
            return
        if heard.lang in self.langs:
            self.lang = heard.lang
        # New words: an answer still being written to the last ones is not wanted.
        self._drop_replies()
        self.turn_of = {sid: turn}
        if hold:
            # Nothing is heard of the answer until the caller has been silent
            # for the hold; if they speak on inside it, this turn goes on.
            self.release.clear()
            self.pend = {"n": sid, "utt": utt, "tail": [], "loud": loud, "clips": clips, "echo": echo, "sil": sil, "speech_windows": self.speech_windows,
                         "speech_t": self.speech_t, "proposal": self.speech_proposal,
                         "parts": (merged["parts"] if merged else 0) + 1}
            if sil * WIN_MS >= self.hold_ms:
                self._release()

    def _cut(self) -> None:
        """Stop what is being said: the caller spoke over it."""
        utt = self.speaking["utt"] if self.speaking else self.utt_n
        if self.speaker and not self.speaker.done():
            self.speaker.cancel()
        dropped = []
        while not self.say_q.empty():
            dropped.append(self.say_q.get_nowait())
        self._drop_replies()
        self.speaking = None
        self.gate.set()
        self.emit("flush", utt=utt)
        # Each waiting to be said, and now never said, ends as one cut before
        # a sound of it: a chat's answer among them is told again.
        for item in dropped:
            self.emit("utt_end", utt=item[0], text="", ms=0, tag=item[4], cut=True, spoke=False)

    # ── answering ──────────────────────────────────────────────────────────
    def _reply(self, n, text: str, done: bool, lang: str) -> None:
        """The daemon's answer to utterance `n` (or to something that happened
        in a chat), as it is being written: its first clause is spoken as soon
        as it exists, the rest once the answer is whole."""
        if n in self.over:
            return
        text = _trim_say(text)
        r = self.replies.setdefault(n, {"utt": None, "pieces": None, "spoken": 0})
        if r["utt"] is None:
            cut = len(text) if done else models.first_clause(text)
            if not cut or not text[:cut].strip():
                if done:
                    self._end_reply(n)
                return
            # An answer to something that happened in a chat is tagged with
            # its event, so the daemon knows whether it was heard.
            r["utt"], r["pieces"] = self._open_utt(lang, self.turn_of.get(n), n if isinstance(n, str) else None)
            piece = text[:cut]
            mid = not done and piece.rstrip()[-1:] not in ".!?…,;:"
            r["pieces"].put_nowait(piece.rstrip() + models.TurkishVoice.SOFT if mid else piece)
            r["spoken"] = cut
        if done:
            rest = text[r["spoken"]:].strip()
            if rest:
                r["pieces"].put_nowait(rest)
            self._end_reply(n)

    def _end_reply(self, n) -> None:
        r = self.replies.pop(n, None)
        if r and r["pieces"]:
            r["pieces"].put_nowait(None)
        self.over.add(n)
        if len(self.over) > 256:
            self.over = set(list(self.over)[-64:])

    def _drop_replies(self) -> None:
        for n in list(self.replies):
            self._end_reply(n)

    # ── speaking ──────────────────────────────────────────────────────────
    def _open_utt(self, lang: str, turn: dict | None = None, tag: str | None = None):
        self.utt_n = (self.utt_n + 1) & 0xFFFF
        pieces: asyncio.Queue = asyncio.Queue()
        self.say_q.put_nowait((self.utt_n, lang, pieces, turn, tag))
        return self.utt_n, pieces

    def say(self, text: str, lang: str | None, tag: str | None = None) -> int:
        utt, pieces = self._open_utt(lang or self.lang, None, tag)
        pieces.put_nowait(_trim_say(text))
        pieces.put_nowait(None)
        return utt

    async def _say_loop(self) -> None:
        while True:
            item = await self.say_q.get()
            self.speaker = asyncio.ensure_future(self._speak(*item))
            try:
                await self.speaker
            except asyncio.CancelledError:
                task = asyncio.current_task()
                if self.closed or (task is not None and task.cancelling()):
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

        async def english():
            voice = self.voices.get("en") or "af_heart"
            try:
                for part in _say_clauses(text):
                    if cancel.is_set() or self.closed:
                        break
                    gen: list = [None]

                    def step(p=part, gen=gen):
                        if gen[0] is None:
                            gen[0] = iter(e.english.speak(p, voice))
                        return next(gen[0], None)

                    while not cancel.is_set() and not self.closed:
                        chunk = await e.gpu.submit(
                            1, step,
                            alive=lambda: not cancel.is_set() and not self.closed,
                        )
                        if chunk is None:
                            break
                        out.put_nowait(chunk)
            except asyncio.CancelledError:
                pass
            except Exception:
                log.exception("English voice failed")
            finally:
                out.put_nowait(None)

        if use_tr:
            loop.run_in_executor(e.cpu, turkish)
        elif e.english:
            self._spawn(english())
        else:
            put(None)
        return out

    async def _speak(self, utt: int, lang: str, pieces: asyncio.Queue, turn: dict | None, tag: str | None) -> None:
        cancel = threading.Event()
        n, first, sent_ms, said = wire.DOWN_RATE // 50, None, 0, ""
        tail = np.zeros(0, np.int16)
        t0 = time.monotonic()
        me = self.speaking = {"utt": utt, "text": "", "until": time.monotonic() + 30,
                              "asked_ms": turn.get("speech_ms") if turn else None}
        held_s = 0.0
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
                        if not self.release.is_set():
                            # Held back: the caller may not be done yet.
                            h0 = time.monotonic()
                            await self.release.wait()
                            held_s += time.monotonic() - h0
                        for pkt in self.enc.encode(pcm[i:i + n]):
                            if first is None:
                                first = time.monotonic()
                                me["first"] = first
                                wait = int((first - turn.pop("_wall", self.eos_wall)) * 1000) if turn else None
                                if turn is not None:
                                    turn.update(tts_first_ms=int((first - t0) * 1000), out_ms=wait,
                                                held_ms=int(held_s * 1000))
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
            if first is None and self.speaking is me:
                self.speaking = None
            self.emit("utt_end", utt=utt, text=said if first is not None else "", ms=sent_ms, tag=tag,
                      spoke=first is not None)
        except asyncio.CancelledError:
            cancel.set()
            if first is None and self.speaking is me:
                self.speaking = None
            self.emit("utt_end", utt=utt, text=said if first is not None else "", ms=sent_ms, tag=tag, cut=True,
                      spoke=first is not None)
            raise

    # ── what the daemon asks ──────────────────────────────────────────────
    def op(self, m: dict) -> None:
        op = m.get("op")
        if op == "state":
            if "hints" in m:
                self.hints = m.get("hints") or {}
        elif op == "mode":
            self.mode = "confirm" if m.get("mode") == "confirm" else "talk"
            self.proposal = m.get("proposal") if self.mode == "confirm" else None
        elif op == "say":
            self.say(m.get("text") or "", m.get("lang"), m.get("tag"))
        elif op == "played":
            s = self.speaking
            if s and s["utt"] == m.get("utt"):
                s["until"] = time.monotonic() + 0.25
        elif op == "reply":
            self._reply(m.get("n"), m.get("text") or "", bool(m.get("done")), m.get("lang") or self.lang)
        elif op == "cut":
            self._cut()


async def serve(path: str, idle_exit: float = 0.0) -> None:
    engine = Engine(int(os.environ.get("DIVAN_TALK_VOICES", "2")))
    loader = asyncio.ensure_future(engine.load())
    stop = asyncio.Event()
    build, last_call = wire.build(), [time.monotonic()]

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        line: Line | Dictation | None = None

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
                    refusal = wire.open_refusal(m, build)
                    if refusal:
                        # Other code than ours on the other end. It is told, and
                        # decides for itself; nothing a client says stops an
                        # engine, which may be serving everybody on the computer.
                        send(wire.jframe(refusal))
                        break
                    await engine.ready.wait()
                    if engine.error or not engine.stt:
                        send(wire.jframe({"ev": "error", "message": engine.error or "models did not load",
                                          "load_failed": True}))
                        break
                    # A dictation hears and says nothing back: words only (dictation.py).
                    line = Dictation(engine, send, m) if m.get("mode") == "dictate" else Line(engine, send, m)
                    engine.calls.add(line)
                    send(wire.jframe({"ev": "ready", "voices": engine.stats()["voices"],
                                      "capabilities": [wire.CONFIRM_TIMELINE, wire.DICTATION]}))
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
    try:
        await stop.wait()
    finally:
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
