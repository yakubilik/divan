"""Dictation on the call's audio path: words into a text box, nothing said back.

The phone opens `/talk` with `mode: "dictate"` (docs/PROTOCOL.md, "Dictation")
and streams the same 20 ms Opus frames a call does; the web panel does the same
with PCM frames (web/src/lib/talk.ts). The daemon opens a
dictation on the talk engine instead of a call: no Claude, no voice, no
read-backs. The engine already holds Whisper large-v3-turbo warm, so the words
of a phrase are known about a third of a second after it ends, where the old
way (record a file, upload it, load and run whisper on the whole of it) put
the text in the box three to four seconds after the last word.

What the engine does with the audio, per 32 ms window:

* Silero VAD says where speech is. Three windows of it open a phrase.
* While a phrase is being spoken, every half second of new speech is
  recognised as it stands and sent as `interim`: a preview, replaced by the
  next one, so words appear while the person is still talking.
* Two silent windows (64 ms) start recognition of the phrase so far,
  speculatively, exactly as a call does. If the silence lasts `PAUSE_WINDOWS`
  the phrase is closed and that recognition is its `final` text; if speech
  resumes first, it was only one more preview.
* `end` (the person tapped the microphone again) closes the phrase being
  spoken at once, and `done` follows the last final.

Finals go out in the order their phrases were spoken, and each is recognised
with the finals before it as Whisper's prompt, so a sentence cut at a pause
keeps its topic, language and spelling across the cut. Over speech it cannot
make out Whisper writes that prompt down again instead, so a phrase that says
something already said is heard once more without it. Every recognition is
Whisper large-v3-turbo: the previews are the same model on less audio, so
what a preview showed and what the final says rarely differ.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections import deque

import numpy as np

from .. import transcribe
from . import codec as codecs
from . import models, wire

log = logging.getLogger("divan.talk.dictation")

WIN_MS = 32
START_WINDOWS = 3          # ~100 ms of speech opens a phrase
KICK_WINDOWS = 2           # 64 ms of silence: recognition of the phrase so far starts
PAUSE_WINDOWS = 12         # ~384 ms of silence closes it
INTERIM_MS = 480           # new speech between two previews
PREROLL_WINDOWS = 10
MAX_PHRASE_S = 24          # a phrase without a pause is closed here, under Whisper's 30 s
CUT_BACK_WINDOWS = 125     # an unpaused phrase is cut at its quietest place in the last 4 s
ON, OFF = 0.5, 0.35
MIN_SPEECH_MS = 160
MIN_SPEECH_WINDOWS = MIN_SPEECH_MS // WIN_MS
PROMPT_CHARS = 240         # the tail of what was already said, as Whisper's prompt
# The words of the work itself, which the recogniser mishears inside a sentence
# in another language: "AWS" was written "AVS", "ticket" "tiktik" and
# "subagent" as three words of Turkish (28 Dec 2026). A call and a dictation
# are both prompted with them; the panel's own list is `TRADE` in
# web/src/lib/dictate.ts.
TRADE = ("commit", "branch", "merge", "deploy", "pull request", "test", "build", "ticket", "subagent", "AWS",
         "Claude", "Codex", "Gemini")
FINAL, PREVIEW = 0, 2      # GPU priorities: a call's hearing is 0 and its voice 1


_norm = models.norm


def _words(h: models.Heard) -> str:
    """What is written down of a phrase: none of it in a script its language
    is not written in."""
    return models.own_script(h.text, h.lang).strip()


def screen(h: models.Heard, speech_ms: int) -> str | None:
    """Why a recognised phrase is not words the person said, or None.

    Looser than a call's screen: nothing is done with dictated words but
    reading them, and a word that is dropped is a word the person has to say
    again. What is dropped is what Whisper is known to write over silence."""
    words = _words(h)
    text = _norm(words)
    if not text:
        return "empty"
    if speech_ms < MIN_SPEECH_MS:
        return "too_short"
    if h.no_speech > 0.6 and h.avg_logprob < -0.8:
        return "no_speech"
    if h.compression > 2.4:
        return "garbled"
    if not transcribe.said(words):
        return "noise_phrase"
    return None


class AudioStream:
    """Shared audio packet intake, VAD windowing and task lifecycle for a call
    line or dictation session."""

    _log_kind = "audio"
    _log = log

    def __init__(self, engine, send, cfg: dict):
        self.e, self.send, self.loop = engine, send, asyncio.get_running_loop()
        self.id = str(cfg.get("call") or "?")
        self.lang = cfg.get("lang") or "en"
        self.langs = tuple(cfg.get("langs") or (self.lang,))
        self.dec = codecs.decoder(cfg.get("codec") or "opus", wire.UP_RATE)
        self.vad = models.Vad()
        self.rest = np.zeros(0, np.float32)
        self.t_end = 0
        self.last_feed = 0.0
        self.ending = False
        self.closed = False
        self.tasks: set[asyncio.Task] = set()

    def _spawn(self, coro) -> asyncio.Task:
        t = asyncio.ensure_future(coro)
        self.tasks.add(t)
        t.add_done_callback(self._done)
        return t

    def _done(self, t: asyncio.Task) -> None:
        self.tasks.discard(t)
        if not t.cancelled() and t.exception():
            self._log.error("%s %s: task failed", self._log_kind, self.id, exc_info=t.exception())

    def emit(self, ev: str, **data) -> None:
        if not self.closed:
            self.send(wire.jframe({"ev": ev, **data}))

    def close(self) -> None:
        self.closed = True
        for t in list(self.tasks):
            t.cancel()

    def _now_t(self) -> int:
        return self.t_end - len(self.rest) * 1000 // models.RATE

    def feed(self, t_ms: int, packet: bytes) -> None:
        if self.ending:
            return
        pcm = self.dec.decode(packet[:wire.MAX_PACKET])[:wire.DOWN_RATE // 10]
        if not len(pcm):
            return
        self.last_feed = time.monotonic()
        self.t_end = t_ms + len(pcm) * 1000 // models.RATE
        self.rest = np.concatenate([self.rest, pcm.astype(np.float32) / 32768.0])
        n = models.Vad.WINDOW
        while len(self.rest) >= n:
            w, self.rest = self.rest[:n], self.rest[n:]
            self._window(w, self.vad.prob(w))
        self._after_feed()

    def _after_feed(self) -> None:
        pass


class Dictation(AudioStream):
    """One dictation on the engine. Same interface as a call's `Line`:
    `feed` for audio, `op` for what the daemon asks, `close`."""

    _log_kind = "dictation"

    def __init__(self, engine, send, cfg: dict):
        super().__init__(engine, send, cfg)
        # 600: a panel's own list of names is as long as `POST /dictate`
        # takes it; the daemon cuts the computer's own at 300 (`DictationCall`).
        # Whisper keeps the end of a long prompt, nearest the audio.
        self.hint = str(cfg.get("hint") or "")[:600]
        self.preroll: deque = deque(maxlen=PREROLL_WINDOWS)
        self.preroll_loud: deque = deque(maxlen=PREROLL_WINDOWS)
        self.phrase: list[np.ndarray] = []
        self.loud: list[float] = []
        self.speaking = False
        self.run = self.sil = self.speech_windows = 0
        self.since_preview = 0               # speech windows since the last preview was asked for
        self.previewing = False
        self.pid = 0                         # the phrase being spoken; bumped when it closes
        self.gid = 0                         # sequence of pause guesses; drops stale ones off the GPU queue
        self.n = 0                           # phrases closed
        self.guess: asyncio.Future | None = None   # recognition started at the pause
        self.guess_claimed: list[bool] | None = None
        self.guess_ok = False                # no speech since it started: it is the phrase's final
        self.shown = 0                       # audio windows behind the newest preview sent
        self.chain: asyncio.Future | None = None
        self.said: list[str] = []

    def _window(self, w: np.ndarray, p: float) -> None:
        if not self.speaking:
            self.preroll.append(w)
            self.preroll_loud.append(p)
            self.run = self.run + 1 if p >= ON else 0
            if self.run >= START_WINDOWS:
                self.speaking, self.phrase, self.loud = True, list(self.preroll), list(self.preroll_loud)
                self.speech_windows, self.sil, self.run, self.since_preview = START_WINDOWS, 0, 0, START_WINDOWS
                self.guess, self.guess_claimed, self.guess_ok, self.shown = None, None, False, 0
                self.preroll.clear()
                self.preroll_loud.clear()
                self.emit("speech", on=True)
            return
        self.phrase.append(w)
        self.loud.append(p)
        if p >= OFF:
            self.sil = 0
            self.speech_windows += 1
            self.since_preview += 1
            self.guess_ok = False
        else:
            self.sil += 1
        if self.sil >= PAUSE_WINDOWS:
            self._close()
        elif len(self.phrase) * WIN_MS >= MAX_PHRASE_S * 1000 and (
                all(lp >= OFF for lp in self.loud[-MIN_SPEECH_WINDOWS:])
                or len(self.phrase) * WIN_MS >= (MAX_PHRASE_S + 2) * 1000):
            self._close(carry=True)
        elif self.sil == KICK_WINDOWS:
            self._guess()
        elif self.sil == 0 and self.since_preview * WIN_MS >= INTERIM_MS and not self.previewing:
            self._preview()

    def _recognise(self, audio: np.ndarray, langs: tuple[str, ...], prefer: str, context: str) -> models.Heard:
        """Whisper's prompt is the names it should spell right, then the tail
        of what this dictation already said, nearest the audio. Runs on the
        GPU thread.

        A phrase that repeats that tail is heard again without it, and that
        answer is the one kept: over a mumble the prompt comes back as the
        words, joins the next prompt, and one sentence is written for the
        rest of the dictation (24 Dec 2026). A sentence the person did say
        twice is there without the prompt too."""
        def hear(*parts: str) -> models.Heard:
            prompt = " ".join(x for x in parts if x).strip() or None
            return self.e.stt.hear(audio, langs, prefer, {code: prompt for code in self.langs})
        h = hear(self.hint, context)
        return hear(self.hint) if models.echoed(h.text, context) else h

    def _hear(self, audio: np.ndarray, prio: int, alive, speech_ms: int | None = None) -> asyncio.Future:
        ms = self.speech_windows * WIN_MS if speech_ms is None else speech_ms
        langs = self.langs if ms >= 1500 else (self.lang,)
        # Each thing said once, where it was said last: a prompt that repeats
        # itself is copied, not continued.
        context = " ".join(reversed(dict.fromkeys(reversed(self.said))))[-PROMPT_CHARS:]
        return self.e.gpu.submit(prio, self._recognise, audio, langs, self.lang, context, alive=alive)

    def _show(self, pid: int, upto: int, h: models.Heard | None) -> None:
        """A preview of phrase `pid`, if it is still the one being spoken and
        nothing newer was shown."""
        if h is None or pid != self.pid or upto <= self.shown or self.closed:
            return
        if screen(h, self.speech_windows * WIN_MS):
            return
        self.shown = upto
        self.emit("interim", n=self.n + 1, text=_words(h))

    def _preview(self) -> None:
        self.previewing, self.since_preview = True, 0
        pid, upto, audio = self.pid, len(self.phrase), np.concatenate(self.phrase)

        async def go():
            try:
                h = await self._hear(audio, PREVIEW, alive=lambda: pid == self.pid and not self.closed)
            except Exception:
                log.exception("dictation %s: preview failed", self.id)
                h = None
            finally:
                self.previewing = False
            self._show(pid, upto, h)
        self._spawn(go())

    def _guess(self) -> None:
        """The person paused: recognise the phrase so far. A pause that lasts
        makes it the final; one that does not, a preview."""
        self.gid += 1
        pid, gid, upto, audio = self.pid, self.gid, len(self.phrase), np.concatenate(self.phrase)
        claimed = [False]
        fut = self._hear(
            audio, FINAL,
            alive=lambda: not self.closed and (claimed[0] or (pid == self.pid and gid == self.gid and upto > self.shown)),
        )
        self.guess, self.guess_claimed, self.guess_ok = fut, claimed, True

        def shown(f: asyncio.Future, pid=pid, upto=upto) -> None:
            if not f.cancelled() and f.exception() is None:
                self._show(pid, upto, f.result())
        fut.add_done_callback(shown)

    def _close(self, carry: bool = False) -> None:
        """The phrase is over: its words become final, after every phrase before it."""
        if carry and len(self.phrase) > CUT_BACK_WINDOWS + MIN_SPEECH_WINDOWS:
            end = len(self.phrase)
            at = min(range(end - CUT_BACK_WINDOWS, end - MIN_SPEECH_WINDOWS),
                     key=lambda i: (sum(self.loud[i - 1:i + 2]), -i)) + 1
            head, tail_p = self.phrase[:at], self.phrase[at:]
            head_l, tail_l = self.loud[:at], self.loud[at:]
            speech_ms = sum(1 for lp in head_l if lp >= OFF) * WIN_MS
            eos_t = self._now_t() - len(tail_p) * WIN_MS
            eos_wall = time.monotonic() - len(tail_p) * WIN_MS / 1000
            fut = self._hear(np.concatenate(head), FINAL, alive=lambda: not self.closed, speech_ms=speech_ms)
            self.n += 1
            self.pid += 1
            self.phrase, self.loud = tail_p, tail_l
            self.speech_windows = sum(1 for lp in tail_l if lp >= OFF)
            self.since_preview = self.speech_windows
            self.guess, self.guess_claimed, self.guess_ok, self.shown = None, None, False, 0
            self.chain = self._spawn(self._final(self.n, fut, self.chain, speech_ms, eos_t, eos_wall))
            return
        speech_ms = self.speech_windows * WIN_MS
        eos_t = self._now_t() - self.sil * WIN_MS
        eos_wall = time.monotonic() - self.sil * WIN_MS / 1000
        if self.guess is not None and self.guess_ok:
            if self.guess_claimed is not None:
                self.guess_claimed[0] = True
            fut = self.guess
        else:
            fut = self._hear(np.concatenate(self.phrase), FINAL, alive=lambda: not self.closed, speech_ms=speech_ms)
        self.n += 1
        self.pid += 1
        self.speaking, self.phrase, self.loud, self.run, self.sil = False, [], [], 0, 0
        self.guess, self.guess_claimed, self.guess_ok = None, None, False
        self.emit("speech", on=False)
        self.chain = self._spawn(self._final(self.n, fut, self.chain, speech_ms, eos_t, eos_wall))

    async def _final(self, n: int, fut: asyncio.Future, before, speech_ms: int, eos_t: int, eos_wall: float) -> None:
        try:
            h = await fut
        except Exception:
            log.exception("dictation %s: recognition failed", self.id)
            h = None
        if before is not None:
            try:
                await before
            except Exception:
                pass
        drop = "lost" if h is None else screen(h, speech_ms)
        text = "" if drop else _words(h)
        if text:
            self.said.append(text)
            if h.lang in self.langs:
                self.lang = h.lang
        self.emit("final", n=n, text=text, dropped=drop, eos_t=eos_t, speech_ms=speech_ms,
                  stt_ms=h.ms if h else None, wait_ms=int((time.monotonic() - eos_wall) * 1000),
                  lang=h.lang if h else self.lang)

    # ── what the daemon asks ──────────────────────────────────────────────
    def op(self, m: dict) -> None:
        if m.get("op") == "end" and not self.ending:
            self.ending = True
            if self.speaking and self.speech_windows * WIN_MS >= MIN_SPEECH_MS:
                self._close()
            self.speaking = False
            self._spawn(self._finish(self.chain))

    async def _finish(self, last) -> None:
        if last is not None:
            try:
                await last
            except Exception:
                pass
        self.emit("done", phrases=self.n)


# ── the daemon's side ──────────────────────────────────────────────────────
class DictationCall:
    """A phone or a panel dictating, as the daemon sees it: its socket on one
    side, a dictation on the talk engine on the other, and the words passed
    back. Nothing is answered, nothing is done and nothing is kept: the words
    land in the phone's text box and are sent, or not, by the person.

    A dictation does not outlive its socket. A call is taken up again after a
    dropped line because a conversation has state here; a dictation's state is
    the text in the box and the audio not yet written down, and the client has
    both: it opens another one and sends that audio again."""

    kind = "dictation"
    # How the socket is closed says whether to dial again (1000 and 4401: no).
    CLOSED = {"revoked": 4401, "engine": 1011, "shutdown": 1012}
    PROMPT_NAMES = 20
    HINT_CHARS = 300
    # A panel's list, as long as `POST /dictate` takes it (server.py): its
    # work words come last, and a cut at 300 lost them.
    PANEL_HINT_CHARS = 600

    def __init__(self, service, dev, hello: dict):
        import uuid

        from . import codec as codec_mod
        self.svc, self.server, self.dev = service, service.server, dev
        self.id = uuid.uuid4().hex[:12]
        lang = str(hello.get("lang") or "en")[:2].lower()
        self.langs = tuple(dict.fromkeys([lang, "en"]))
        self.lang = lang
        self.codec = codec_mod.pick(hello.get("codecs"))
        self.chat_id = hello.get("chat_id") if isinstance(hello.get("chat_id"), str) else None
        self.prompt = hello["prompt"].strip() if isinstance(hello.get("prompt"), str) else ""
        self.engine = None
        self.ws = None
        self.closing: str | None = None
        self.started = time.time()
        self.finals: list[dict] = []
        self.pump: asyncio.Task | None = None

    TRADE = TRADE

    def _hint(self) -> str:
        """The names Whisper should spell right: the computer's projects, the
        chat's title and the work's own words. Dictated words are about the
        work on this computer. A panel sends its own list (`prompt`, the one
        `POST /dictate` takes): it sees the projects of every computer it is
        paired with, and the box may be another computer's."""
        if self.prompt:
            return self.prompt[:self.PANEL_HINT_CHARS]
        projects: list[str] = []
        try:
            projects += [p["name"] for p in self.server.db.divan.list_projects()]
        except Exception:
            pass
        try:
            projects += [p["name"] for p in self.server.policy.list_projects()[: self.PROMPT_NAMES]]
        except Exception:
            pass
        tail: list[str] = []
        if self.chat_id:
            try:
                chat = self.server.db.get_chat(self.chat_id)
                if chat and chat.get("title"):
                    tail.append(str(chat["title"])[:60])
            except Exception:
                pass
        # The chat's title and the work's own words are always kept; the
        # projects fill what room is left in front of them. Cut at the end, a
        # computer with twenty projects lost "branch" said inside Turkish.
        tail += self.TRADE
        room = self.HINT_CHARS - len(", ".join(tail))
        kept: list[str] = []
        for name in (n for n in projects if n and n not in tail):
            if len(name) + 2 > room:
                break
            kept.append(name)
            room -= len(name) + 2
        return ", ".join(dict.fromkeys([*kept, *tail]))

    async def tell(self, t: str, **data) -> None:
        import json
        ws = self.ws
        if ws is None:
            return
        try:
            await ws.send_text(json.dumps({"t": t, **data}, ensure_ascii=False))
        except Exception:
            pass

    async def start(self) -> None:
        cfg = {"call": self.id, "mode": "dictate", "lang": self.lang, "langs": list(self.langs),
               "codec": self.codec, "hint": self._hint()}
        self.engine = await self.svc.link.open(cfg, need=wire.DICTATION)
        self.pump = asyncio.ensure_future(self._from_engine())

    async def from_phone(self, ws) -> None:
        import json

        from starlette.websockets import WebSocketDisconnect
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                raise WebSocketDisconnect(msg.get("code") or 1000)
            data = msg.get("bytes")
            if data is not None:
                up = wire.unpack_up(data)
                if up and self.engine:
                    self.engine.audio(up[1], up[2])
                continue
            try:
                m = json.loads(msg.get("text") or "{}")
            except ValueError:
                continue
            t = m.get("t")
            if t == "ping":
                await self.tell("pong", n=m.get("n"))
            elif t == "end":
                # The microphone was tapped off: what is still being said is
                # finished, every final goes out, then `done`.
                if self.engine:
                    self.engine.op("end")
            elif t == "bye":
                await self.end("hangup")
                return

    async def _from_engine(self) -> None:
        try:
            async for kind, ev in self.engine.events():
                if kind != "event":
                    continue
                name = ev.get("ev")
                if name == "speech":
                    await self.tell("state", s="hearing" if ev.get("on") else "listening")
                elif name == "interim":
                    await self.tell("words", n=ev.get("n"), text=ev.get("text") or "", final=False)
                elif name == "final":
                    self.finals.append({k: ev.get(k) for k in ("n", "wait_ms", "stt_ms", "speech_ms", "dropped")})
                    await self.tell("words", n=ev.get("n"), text=ev.get("text") or "", final=True,
                                    eos_t=ev.get("eos_t"), dropped=ev.get("dropped"))
                elif name == "done":
                    await self.tell("done", phrases=ev.get("phrases"))
                    await self.end("done")
                    return
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("dictation %s: engine pump failed", self.id)
        if not self.closing:
            await self.tell("error", message="the talk engine stopped")
            await self.end("engine")

    async def end(self, reason: str) -> None:
        if self.closing:
            return
        self.closing = reason
        self.svc.dictations.pop(self.id, None)
        if self.pump and self.pump is not asyncio.current_task():
            self.pump.cancel()
        if self.engine:
            self.engine.close()
            self.svc.link.done()
        ws, self.ws = self.ws, None
        if ws is not None:
            try:
                await ws.close(code=self.CLOSED.get(reason, 1000))
            except Exception:
                pass
        waits = [f["wait_ms"] for f in self.finals if isinstance(f.get("wait_ms"), int) and not f.get("dropped")]
        log.info("dictation %s ended (%s): %.0f s, %d phrases, end of speech to final words: %s ms",
                 self.id, reason, time.time() - self.started, len(self.finals), waits or "-")
