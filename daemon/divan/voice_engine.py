"""The shared voice engine: one process per computer, holding every model a call needs.

Every person on a shared Mac runs their own daemon, and each daemon used to load
its own whisper (2.5 GB for the two models) the first time somebody called. Two
callers meant two copies fighting over one GPU, and the conversation itself went
through the Claude Code CLI, whose first token was the slowest stage of a call
(1.7 s median, 6-9 s tail; docs/voice-quality-results.md).

This process loads the models once and serves every daemon on the machine over a
unix socket:

- `stt`: whisper, the small model for the reply and turbo for what an agent gets.
- `turn`: Smart Turn v3 (pipecat-ai, BSD-2), which hears from the audio whether
  a sentence is finished. About 10 ms on the CPU.
- `chat`: a local MLX model that streams the spoken answer to a question. It
  only talks: requests to act stay with the daemon's CLI layer (voice.py,
  `LocalBrain`), and a tool call or thinking it writes anyway is never spoken.

It knows nothing about Divan: no chats, accounts or prompts. A daemon sends the
whole conversation every turn and the engine keeps the model's cache of it, so
only the new tokens are computed (see `Session`).

**One thread touches MLX.** MLX is not thread safe, so the models live on one
worker thread and a scheduler decides what runs next: the reply's transcription
first, then one step of every answer being generated (a token, or a slice of a
prompt), round robin, so two callers each get half the speed instead of one
waiting for the other. Turbo's transcription and anything slower come after, but
never wait more than `FINAL_WAIT_S`. Above `MAX_ACTIVE` answers at once the engine
says `busy` and the daemon answers that turn the old way.

Run it with `divan voice-engine`. It is optional: a daemon that cannot reach it
does everything in process, as before.
"""
from __future__ import annotations

import asyncio
import base64
import copy
import itertools
import json
import logging
import os
import socket
import stat
import struct
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger("divan.voice_engine")

# Where daemons look for it. A directory of its own under /Users/Shared, so every
# account on the Mac can reach it; who may is the directory's group (see `serve`).
DEFAULT_SOCKET = "/Users/Shared/divan/voice-engine.sock"
SOCKET = os.environ.get("DIVAN_VOICE_ENGINE", "").strip() or DEFAULT_SOCKET

FAST_STT = os.environ.get("DIVAN_VOICE_STT_MODEL", "").strip() or "mlx-community/whisper-small-mlx"
FINAL_STT = os.environ.get("DIVAN_WHISPER_MODEL", "").strip() or "mlx-community/whisper-large-v3-turbo"
LLM = os.environ.get("DIVAN_VOICE_LLM", "").strip() or "mlx-community/Qwen3.5-9B-4bit"
TURN_REPO = "pipecat-ai/smart-turn-v3"
TURN_FILE = "smart-turn-v3.2-cpu.onnx"

RATE = 16000
TURN_SECONDS = 8
MAX_LINE = 8 << 20            # one request: 8 MB is minutes of audio
MAX_ACTIVE = 3                # answers generated at once, all callers together
PER_CLIENT = 2                # ... and from one daemon
PREFILL_CHUNK = 96            # tokens of a prompt computed per scheduler step (~0.2 s)
URGENT_TOKENS = 12            # an answer is urgent until it has this many tokens (its first clause)
URGENT_STREAK = 6             # ... and goes first at most this many steps in a row (about a second)
PROGRESS_EVERY_S = 0.5        # an answer still being computed says so this often
FINAL_WAIT_S = 0.35           # a waiting turbo transcription runs before any more tokens after this
CHECKPOINTS = 4               # cache snapshots kept per conversation
SHARED_PROMPTS = 4            # system prompts kept for the next call, whoever's
SESSION_IDLE_S = 900          # a conversation's cache is dropped after this much quiet
CACHE_BUDGET = 3 << 30        # all conversations' snapshots together
MAX_TOKENS = 160
IDLE_EXIT_CHECK_S = 60.0


# ── the turn model's input ───────────────────────────────────────────────────
# Smart Turn was trained on Hugging Face's WhisperFeatureExtractor(chunk_length=8)
# with do_normalize=True. The same arithmetic in numpy, so the engine needs
# neither transformers nor torch for it (test_voice_engine.py checks the two
# agree): zero mean and unit variance over the 8 s window, then whisper's 80-bin
# log-mel (400-sample Hann window, hop 160, centre padding by reflection).
_MEL: Any = None


def _mel_filters():
    global _MEL
    if _MEL is None:
        import numpy as np
        try:
            import mlx_whisper
            path = Path(mlx_whisper.__file__).parent / "assets" / "mel_filters.npz"
            _MEL = np.load(path)["mel_80"].astype(np.float32)
        except Exception:
            _MEL = _slaney_mel(80)
    return _MEL


def _slaney_mel(n_mels: int, n_fft: int = 400, sr: int = RATE):
    """librosa.filters.mel(sr, n_fft, n_mels) with its defaults (Slaney scale and
    norm), for a machine without mlx_whisper's copy of the same table."""
    import numpy as np

    def hz_to_mel(f):
        f = np.asanyarray(f, dtype=np.float64)
        mel = f / (200.0 / 3)
        log_t = f >= 1000.0
        return np.where(log_t, 15.0 + np.log(np.maximum(f, 1e-10) / 1000.0) / (np.log(6.4) / 27.0), mel)

    def mel_to_hz(m):
        m = np.asanyarray(m, dtype=np.float64)
        f = m * (200.0 / 3)
        log_t = m >= 15.0
        return np.where(log_t, 1000.0 * np.exp((np.log(6.4) / 27.0) * (m - 15.0)), f)

    fft = np.linspace(0, sr / 2, 1 + n_fft // 2)
    mels = mel_to_hz(np.linspace(hz_to_mel(0.0), hz_to_mel(sr / 2), n_mels + 2))
    fdiff = np.diff(mels)
    ramps = mels[:, None] - fft[None, :]
    lower = -ramps[:-2] / fdiff[:-1, None]
    upper = ramps[2:] / fdiff[1:, None]
    weights = np.maximum(0, np.minimum(lower, upper))
    weights *= (2.0 / (mels[2:n_mels + 2] - mels[:n_mels]))[:, None]
    return weights.astype(np.float32)


def turn_features(pcm: bytes):
    """16 kHz s16le PCM → the (1, 80, 800) float32 input of Smart Turn."""
    import numpy as np
    audio = np.frombuffer(pcm[:len(pcm) // 2 * 2], dtype=np.int16).astype(np.float32) / 32768.0
    n = TURN_SECONDS * RATE
    audio = audio[-n:]
    if len(audio) < n:
        audio = np.concatenate([np.zeros(n - len(audio), np.float32), audio])
    audio = (audio - audio.mean()) / np.sqrt(audio.var() + 1e-7)
    n_fft, hop = 400, 160
    padded = np.pad(audio, n_fft // 2, mode="reflect")
    frames = 1 + (len(padded) - n_fft) // hop
    idx = np.arange(n_fft)[None, :] + hop * np.arange(frames)[:, None]
    window = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(n_fft) / n_fft)).astype(np.float32)
    spec = np.abs(np.fft.rfft(padded[idx] * window, axis=1)) ** 2
    mel = _mel_filters() @ spec[:-1].T.astype(np.float32)
    logspec = np.log10(np.maximum(mel, 1e-10))
    logspec = np.maximum(logspec, logspec.max() - 8.0)
    return ((logspec + 4.0) / 4.0).astype(np.float32)[None]


class TurnModel:
    """Smart Turn v3 on onnxruntime, on the CPU, off the MLX thread."""

    def __init__(self, path: str):
        import onnxruntime as ort
        so = ort.SessionOptions()
        so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        so.inter_op_num_threads = 1
        so.intra_op_num_threads = 2
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self.session = ort.InferenceSession(path, sess_options=so, providers=["CPUExecutionProvider"])
        self.lock = threading.Lock()

    def __call__(self, pcm: bytes) -> float:
        feats = turn_features(pcm)
        with self.lock:
            out = self.session.run(None, {"input_features": feats})
        return float(out[0].reshape(-1)[0])


# ── conversations ────────────────────────────────────────────────────────────
@dataclass(eq=False)
class Checkpoint:
    tokens: tuple
    cache: list
    nbytes: int
    uid: int | None = None
    used: float = field(default_factory=time.monotonic)


@dataclass
class Session:
    """One conversation's model cache, as snapshots taken at the end of each
    prompt. A new turn starts from the longest snapshot whose tokens begin the
    new prompt, so a turn costs only what was added since — and a reply that was
    cancelled because the caller kept talking costs nothing to forget, since the
    next prompt simply does not contain it."""
    key: tuple
    uid: int | None = None                       # whose daemon: snapshots are shared only within one person
    checkpoints: list = field(default_factory=list)
    used: float = field(default_factory=time.monotonic)

    def nbytes(self) -> int:
        return sum(c.nbytes for c in self.checkpoints)

    def best(self, tokens: list[int]) -> Checkpoint | None:
        found = None
        for cp in self.checkpoints:
            n = len(cp.tokens)
            if n <= len(tokens) - 1 and tuple(tokens[:n]) == cp.tokens:
                if found is None or n > len(found.tokens):
                    found = cp
        return found

    def keep(self, cp: Checkpoint) -> None:
        self.checkpoints = [c for c in self.checkpoints if c.tokens != cp.tokens]
        self.checkpoints.append(cp)
        # The shortest one (the system prompt) is the most reusable: keep it,
        # and the newest after it.
        if len(self.checkpoints) > CHECKPOINTS:
            base = min(self.checkpoints, key=lambda c: len(c.tokens))
            rest = [c for c in self.checkpoints if c is not base][-(CHECKPOINTS - 1):]
            self.checkpoints = [base] + rest


def _cache_bytes(cache: list) -> int:
    total = 0
    for c in cache:
        try:
            total += int(c.nbytes)
        except Exception:
            pass
    return total


# ── jobs ─────────────────────────────────────────────────────────────────────
Emit = Callable[[dict], None]


@dataclass(eq=False)             # jobs are told apart by identity, never by their fields
class SttJob:
    id: str
    client: int
    pcm: bytes
    final: bool
    language: str | None
    prompt: str | None
    emit: Emit
    at: float = field(default_factory=time.monotonic)


@dataclass(eq=False)
class ChatJob:
    id: str
    client: int
    session: Session
    messages: list
    tools: list | None
    max_tokens: int
    temperature: float
    emit: Emit
    prefill_only: bool = False
    open_end: bool = False
    cancelled: bool = False
    at: float = field(default_factory=time.monotonic)
    # set on the worker
    tokens: list = field(default_factory=list)
    cache: Any = None
    todo: list = field(default_factory=list)     # prompt tokens still to compute (all but the last)
    mark: int = 0                                # where the snapshot for the next turn is taken
    done_prefill: int = 0
    reused: int = 0
    gen: Any = None
    detok: Any = None
    text: str = ""                               # everything decoded
    said: int = 0                                # how much of `text` went out as speech
    generated: int = 0
    progressed: float = 0.0
    first_token: float | None = None
    finished: bool = False


class Worker(threading.Thread):
    """The one thread that runs MLX: whisper and the language model."""

    def __init__(self, llm: str | None = LLM):
        super().__init__(name="divan-voice-engine", daemon=True)
        self.llm_repo = llm
        self.cond = threading.Condition()
        self.fast: deque[SttJob] = deque()
        self.final: deque[SttJob] = deque()
        self.chats: deque[ChatJob] = deque()
        self.sessions: dict[tuple, Session] = {}
        self.shared: list[Checkpoint] = []      # system prompts of recent calls (see `_nearest`)
        self.model = None
        self.tokenizer = None
        self.whisper: dict[str, Any] = {}
        self.ready: dict[str, bool] = {"fast_stt": False, "final_stt": False, "llm": False}
        self.error: str | None = None
        self.busy_until = 0.0
        self.stopping = False
        self.last_work = time.monotonic()

    # ── queueing, from the event loop ───────────────────────────────────────
    def submit(self, job) -> None:
        with self.cond:
            if isinstance(job, SttJob):
                (self.final if job.final else self.fast).append(job)
            else:
                # A newer look ahead, or the turn itself, makes an unfinished
                # look ahead of the same conversation pointless... unless the
                # turn can start from it: a turn waits for it (see `_step`).
                if job.prefill_only:
                    for old in self.chats:
                        if old.session is job.session and old.prefill_only:
                            old.cancelled = True
                self.chats.append(job)
            self.cond.notify()

    def active(self, client: int | None = None) -> int:
        with self.cond:
            return sum(1 for j in self.chats if not j.prefill_only and not j.cancelled
                       and (client is None or j.client == client))

    def cancel(self, client: int, job_id: str) -> None:
        """Ids are a daemon's own numbering (every daemon counts from 1), so
        a job is only ever cancelled by the connection that asked for it."""
        with self.cond:
            for j in self.chats:
                if j.client == client and j.id == job_id:
                    j.cancelled = True
            for q in (self.fast, self.final):
                for j in list(q):
                    if j.client == client and j.id == job_id:
                        q.remove(j)
            self.cond.notify()

    def drop(self, key: tuple) -> None:
        with self.cond:
            self.sessions.pop(key, None)

    def session(self, key: tuple, uid: int | None = None) -> Session:
        with self.cond:
            s = self.sessions.get(key)
            if s is None:
                s = self.sessions[key] = Session(key, uid)
            s.used = time.monotonic()
            return s

    def stop(self) -> None:
        with self.cond:
            self.stopping = True
            self.cond.notify()

    # ── the loop ────────────────────────────────────────────────────────────
    def run(self) -> None:
        try:
            self._load()
        except Exception as exc:
            log.exception("voice engine: loading failed")
            self.error = f"{type(exc).__name__}: {exc}"
        rr = itertools.count()
        streak = 0
        while True:
            with self.cond:
                while not (self.fast or self.final or self.chats or self.stopping):
                    self.cond.wait(timeout=30)
                    self._expire()
                if self.stopping:
                    return
                job: Any = None
                urgent = self._urgent()
                others = [j for j in self.chats if not any(j is u for u in urgent)]
                due = self.final and (not self.chats or time.monotonic() - self.final[0].at > FINAL_WAIT_S)
                if self.fast:
                    job = self.fast.popleft()
                elif due:
                    job = self.final.popleft()
                elif urgent and (streak < URGENT_STREAK or not others):
                    job = urgent[next(rr) % len(urgent)]
                elif others:
                    # Round robin over the rest: each takes one step in turn.
                    job = others[next(rr) % len(others)]
                elif self.final:
                    job = self.final.popleft()
            self.last_work = time.monotonic()
            # A caller's first words go first, but not for ever: a cold prompt
            # of thousands of tokens would freeze every other answer meanwhile.
            streak = streak + 1 if any(job is u for u in urgent) else 0
            try:
                if isinstance(job, SttJob):
                    self._stt(job)
                else:
                    self._step(job)
            except Exception as exc:
                log.exception("voice engine: job %s failed", getattr(job, "id", "?"))
                job.emit({"id": job.id, "ev": "error", "error": f"{type(exc).__name__}: {exc}"[:300]})
                if isinstance(job, ChatJob):
                    self._retire(job)

    def _load(self) -> None:
        import mlx.core as mx
        import mlx_whisper  # noqa: F401
        self._whisper_model(FAST_STT)
        self.ready["fast_stt"] = True
        log.info("voice engine: %s loaded", FAST_STT)
        if self.llm_repo:
            from mlx_lm import load
            self.model, self.tokenizer = load(self.llm_repo)
            # Keep the weights wired: a model paged out after an hour of quiet
            # makes the next call's first answer seconds late.
            try:
                weights = sum(v.nbytes for _, v in __import__("mlx.utils", fromlist=["tree_flatten"])
                              .tree_flatten(self.model.parameters()))
                limit = int(mx.device_info()["max_recommended_working_set_size"])
                mx.set_wired_limit(min(limit, weights + (3 << 30)))
            except Exception as exc:
                log.info("voice engine: wired limit not set (%s)", exc)
            self._warm_llm()
            self.ready["llm"] = True
            log.info("voice engine: %s loaded", self.llm_repo)
        self._whisper_model(FINAL_STT)
        self.ready["final_stt"] = True
        log.info("voice engine: %s loaded", FINAL_STT)

    def _urgent(self) -> list:
        """What a caller is waiting on right now: an answer that has not yet
        said its first clause, or the look ahead such an answer is waiting for.
        These go before turbo's transcriptions, other callers' look aheads and
        answers already streaming, which are ahead of the speech by now."""
        out = []
        for j in self.chats:
            if j.prefill_only or j.cancelled or j.generated >= URGENT_TOKENS:
                continue
            ahead = [o for o in self.chats if o.session is j.session and o.prefill_only
                     and not o.cancelled and not o.finished]
            # The answer itself stays in the turn as well: its step while it
            # waits is only a progress note, and without it a caller's daemon
            # heard nothing for as long as the look ahead took under load, and
            # gave up on an answer that was on its way.
            # Listed only when its note is due, so its no-op steps do not use
            # up the look ahead's share of the urgent streak.
            due = not ahead or time.monotonic() - j.progressed >= PROGRESS_EVERY_S
            out.extend([*ahead, *([j] if due else [])])
        return out

    def _warm_llm(self) -> None:
        """One short generation nobody hears: the first one compiles kernels
        and took 1.8 s more than every one after it."""
        from mlx_lm.generate import generate_step
        import mlx.core as mx
        tokens = self._encode([{"role": "user", "content": "Hello."}], None)
        for _, _ in zip(range(3), generate_step(mx.array(tokens), self.model, max_tokens=3)):
            pass

    def _held(self) -> int:
        """Bytes of every snapshot kept, each counted once however many
        conversations share it."""
        seen: dict[int, int] = {}
        for cp in [*self.shared, *(c for s in self.sessions.values() for c in s.checkpoints)]:
            seen[id(cp)] = cp.nbytes
        return sum(seen.values())

    def _expire(self) -> None:
        now = time.monotonic()
        for key, s in list(self.sessions.items()):
            if now - s.used > SESSION_IDLE_S:
                del self.sessions[key]
        self.shared = [c for c in self.shared if now - c.used <= SESSION_IDLE_S]
        for s in sorted(self.sessions.values(), key=lambda s: s.used):
            if self._held() <= CACHE_BUDGET:
                break
            if any(j.session is s for j in self.chats):
                continue
            self.sessions.pop(s.key, None)
        while self.shared and self._held() > CACHE_BUDGET:
            self.shared.pop(0)

    # ── whisper ─────────────────────────────────────────────────────────────
    def _whisper_model(self, repo: str):
        from mlx_whisper.transcribe import ModelHolder
        if repo not in self.whisper:
            import mlx.core as mx
            ModelHolder.get_model(repo, mx.float16)
            self.whisper[repo] = ModelHolder.model
        return self.whisper[repo]

    def _stt(self, job: SttJob) -> None:
        import numpy as np
        import mlx_whisper
        from mlx_whisper.transcribe import ModelHolder
        repo = FINAL_STT if job.final else FAST_STT
        if not self.ready["final_stt" if job.final else "fast_stt"]:
            job.emit({"id": job.id, "ev": "error", "error": "loading"})
            return
        t0 = time.monotonic()
        ModelHolder.model, ModelHolder.model_path = self._whisper_model(repo), repo
        audio = np.frombuffer(job.pcm[:len(job.pcm) // 2 * 2], dtype=np.int16).astype(np.float32) / 32768.0
        kw: dict = {}
        if job.prompt:
            kw["initial_prompt"] = job.prompt
        if job.language:
            kw["language"] = job.language
        try:
            out = mlx_whisper.transcribe(audio, path_or_hf_repo=repo, **kw)
        except ValueError:
            if not job.language:
                raise
            kw.pop("language")
            out = mlx_whisper.transcribe(audio, path_or_hf_repo=repo, **kw)
        job.emit({"id": job.id, "ev": "text", "text": (out.get("text") or "").strip(),
                  "language": out.get("language"), "ms": int((time.monotonic() - t0) * 1000)})

    # ── the language model ──────────────────────────────────────────────────
    def _encode(self, messages: list, tools: list | None) -> list[int]:
        kw: dict = {"add_generation_prompt": True, "tokenize": True}
        if tools:
            kw["tools"] = tools
        # Thinking is off: the first words of the answer are what the caller
        # is waiting for. Templates that do not know the switch ignore it.
        try:
            out = self.tokenizer.apply_chat_template(messages, enable_thinking=False, **kw)
        except TypeError:
            out = self.tokenizer.apply_chat_template(messages, **kw)
        if isinstance(out, dict):
            out = out["input_ids"]
        return list(out)

    @staticmethod
    def _common(a: list[int], b: list[int]) -> int:
        n = 0
        for x, y in zip(a, b):
            if x != y:
                break
            n += 1
        return n

    def _begin(self, job: ChatJob) -> None:
        from mlx_lm.models.cache import make_prompt_cache
        if job.prefill_only:
            # Computing ahead what the next prompt will start with: what two
            # different endings have in common. With `open_end` the last message
            # is the start of the next question (the state it will be asked
            # about), so the caller's words are all that is left at the turn;
            # without, the next question is a message of its own.
            if job.open_end:
                last = job.messages[-1]
                one = self._encode(job.messages[:-1] + [{**last, "content": last["content"] + " alpha"}], job.tools)
                two = self._encode(job.messages[:-1] + [{**last, "content": last["content"] + " beta gamma"}],
                                   job.tools)
            else:
                one = self._encode(job.messages + [{"role": "user", "content": "a"}], job.tools)
                two = self._encode(job.messages + [{"role": "user", "content": "b c"}], job.tools)
            n = self._common(one, two)
            job.tokens = one[:n + 1]
            job.mark = n
        else:
            job.tokens = self._encode(job.messages, job.tools)
            # Where the next turn's prompt will part from this one: a template
            # writes a finished answer differently from the header it asks for
            # one with (thinking tags, for one), so the snapshot worth keeping
            # is the end of the conversation before that header.
            later = self._encode(job.messages + [{"role": "assistant", "content": "x"},
                                                 {"role": "user", "content": "y"}], job.tools)
            job.mark = min(self._common(job.tokens, later), len(job.tokens) - 1)
        cp = self._nearest(job)
        if cp is not None:
            job.cache = copy.deepcopy(cp.cache)
            job.reused = len(cp.tokens)
        else:
            job.cache = make_prompt_cache(self.model)
            job.reused = 0
        job.todo = job.tokens[job.reused:-1]
        job.done_prefill = job.reused

    def _step(self, job: ChatJob) -> None:
        import mlx.core as mx
        if job.cancelled:
            job.emit({"id": job.id, "ev": "done", "cancelled": True})
            self._retire(job)
            return
        if not self.ready["llm"]:
            job.emit({"id": job.id, "ev": "error", "error": self.error or "loading"})
            self._retire(job)
            return
        if job.gen is None and not job.todo and job.cache is None:
            if not job.prefill_only and any(o.session is job.session and o.prefill_only and not o.cancelled
                                            and not o.finished for o in list(self.chats)):
                self._progress(job)
                return               # the look ahead for this turn is still computing; start from it
            self._begin(job)
        from mlx_lm.generate import generation_stream
        if job.todo:
            size = PREFILL_CHUNK
            if job.done_prefill < job.mark:
                size = min(size, job.mark - job.done_prefill)
            chunk, job.todo = job.todo[:size], job.todo[size:]
            with mx.stream(generation_stream):
                self.model(mx.array(chunk)[None], cache=job.cache)
                mx.eval([c.state for c in job.cache])
            job.done_prefill += len(chunk)
            if job.done_prefill == job.mark:
                self._checkpoint(job)
            self._progress(job)
            return
        if job.gen is None:
            if job.prefill_only:
                job.emit({"id": job.id, "ev": "done", "prefill_tokens": len(job.tokens) - job.reused,
                          "cached_tokens": job.reused})
                self._retire(job)
                return
            from mlx_lm.generate import generate_step
            from mlx_lm.sample_utils import make_sampler
            sampler = make_sampler(temp=job.temperature, top_p=0.9) if job.temperature > 0 else None
            job.gen = generate_step(mx.array(job.tokens[-1:]), self.model, prompt_cache=job.cache,
                                    max_tokens=job.max_tokens, sampler=sampler)
            job.detok = self.tokenizer.detokenizer
        try:
            token, _ = next(job.gen)
        except StopIteration:
            self._finish(job, "length")
            return
        if job.first_token is None:
            job.first_token = time.monotonic()
        if token in self.tokenizer.eos_token_ids:
            self._finish(job, "stop")
            return
        job.generated += 1
        job.detok.add_token(token)
        job.text += job.detok.last_segment
        self._speak(job, final=False)
        if job.generated >= job.max_tokens:
            self._finish(job, "length")

    @staticmethod
    def _progress(job: ChatJob) -> None:
        """Tell the daemon a long prompt is moving, so it waits for progress
        stopping rather than for an answer taking long."""
        now = time.monotonic()
        if not job.prefill_only and now - job.progressed >= PROGRESS_EVERY_S:
            job.progressed = now
            job.emit({"id": job.id, "ev": "progress", "done": job.done_prefill, "of": len(job.tokens)})

    def _nearest(self, job: ChatJob) -> Checkpoint | None:
        """The longest snapshot the prompt begins with: the conversation's
        own first, then any other's. Every call of a daemon opens with the
        same system prompt, so a new call starts from the last one's instead
        of computing 1,400 tokens while the caller says hello. Only tokens
        the prompt already holds are reused, so nothing of another
        conversation reaches this one; snapshots are copied before use and
        never changed, so sharing the object is safe."""
        best = job.session.best(job.tokens)
        uid = job.session.uid
        with self.cond:
            others = [c for s in self.sessions.values() if s is not job.session and s.uid == uid
                      for c in s.checkpoints]
        # One person's daemon only: across people, how fast an answer came back
        # (or `cached_tokens`) would tell one whether their guess matched
        # another's prompt.
        for cp in [*(c for c in self.shared if c.uid == uid), *others]:
            n = len(cp.tokens)
            if (best is None or n > len(best.tokens)) and n <= len(job.tokens) - 1 \
                    and tuple(job.tokens[:n]) == cp.tokens:
                best = cp
        if best is not None:
            best.used = time.monotonic()
            if not any(best is c for c in job.session.checkpoints):
                job.session.keep(best)
        return best

    def _checkpoint(self, job: ChatJob) -> None:
        """Keep the cache as it stands at `job.mark` for later turns."""
        n = job.done_prefill
        if n <= job.reused or n != job.mark:
            return
        cache = copy.deepcopy(job.cache)
        cp = Checkpoint(tuple(job.tokens[:n]), cache, _cache_bytes(cache), job.session.uid)
        job.session.keep(cp)
        if job.prefill_only and not job.open_end:
            # A call's system prompt outlives the call: kept apart from any
            # conversation, for the next call of the day.
            self.shared = [c for c in self.shared if not (c.tokens == cp.tokens and c.uid == cp.uid)
                           ][-(SHARED_PROMPTS - 1):] + [cp]

    # What the model writes that is not speech: a tool call, or thinking that
    # leaked through a template that ignored the switch.
    def _markers(self) -> list[tuple[str, str]]:
        tk = self.tokenizer
        out = []
        if getattr(tk, "has_tool_calling", False) and tk.tool_call_start:
            out.append((tk.tool_call_start, tk.tool_call_end or ""))
        if getattr(tk, "has_thinking", False) and tk.think_start:
            out.append((tk.think_start, tk.think_end or ""))
        return out

    def _speech_of(self, text: str, final: bool) -> str:
        """The part of the decoded text that is meant to be heard: complete
        marker spans removed, nothing after a marker that has not closed, and
        (until the end) no tail that could still turn into a marker."""
        out, at = [], 0
        marks = self._markers()
        while True:
            hits = [(text.find(a, at), a, b) for a, b in marks]
            hits = [h for h in hits if h[0] >= 0]
            if not hits:
                tail = text[at:]
                if not final:
                    for a, _ in marks:
                        for k in range(min(len(a) - 1, len(tail)), 0, -1):
                            if tail.endswith(a[:k]):
                                tail = tail[:-k]
                                break
                out.append(tail)
                return "".join(out)
            pos, a, b = min(hits)
            out.append(text[at:pos])
            close = text.find(b, pos + len(a)) if b else -1
            if close < 0:
                return "".join(out)
            at = close + len(b)

    def _speak(self, job: ChatJob, final: bool) -> None:
        """Send on the speech decoded since last time."""
        speech = self._speech_of(job.text, final)
        if len(speech) > job.said:
            job.emit({"id": job.id, "ev": "delta", "text": speech[job.said:]})
            job.said = len(speech)

    def _finish(self, job: ChatJob, reason: str) -> None:
        job.detok.finalize()
        job.text += job.detok.last_segment
        self._speak(job, final=True)
        now = time.monotonic()
        job.emit({"id": job.id, "ev": "done", "reason": reason, "prefill_tokens": len(job.tokens) - job.reused,
                  "cached_tokens": job.reused, "generated": job.generated,
                  "first_token_ms": int((job.first_token - job.at) * 1000) if job.first_token else None,
                  "ms": int((now - job.at) * 1000)})
        self._retire(job)

    def _retire(self, job: ChatJob) -> None:
        job.finished = True
        job.gen = None
        job.cache = None
        with self.cond:
            try:
                self.chats.remove(job)
            except ValueError:
                pass


# ── the socket ───────────────────────────────────────────────────────────────
_LOCAL_PEERCRED = 0x001
_SOL_LOCAL = 0


def peer_uid(sock: socket.socket) -> int | None:
    """The uid of the process on the other end of a unix socket (macOS)."""
    try:
        raw = sock.getsockopt(_SOL_LOCAL, _LOCAL_PEERCRED, struct.calcsize("IIh16I"))
        return struct.unpack_from("IIh", raw)[1]
    except OSError:
        try:
            raw = sock.getsockopt(socket.SOL_SOCKET, getattr(socket, "SO_PEERCRED", 17), struct.calcsize("3i"))
            return struct.unpack("3i", raw)[1]
        except OSError:
            return None


class Engine:
    def __init__(self, worker: Worker, turn: TurnModel | None):
        self.worker = worker
        self.turn = turn
        self.clients = itertools.count(1)
        self.started = time.time()

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        client = next(self.clients)
        uid = peer_uid(writer.get_extra_info("socket"))
        loop = asyncio.get_running_loop()
        out: asyncio.Queue = asyncio.Queue()
        mine: set[str] = set()
        sessions: set[tuple] = set()
        log.info("voice engine: client %d connected (uid %s)", client, uid)

        def emit(msg: dict) -> None:
            loop.call_soon_threadsafe(out.put_nowait, msg)

        async def pump() -> None:
            while True:
                msg = await out.get()
                if msg is None:
                    return
                writer.write(json.dumps(msg, ensure_ascii=False).encode() + b"\n")
                await writer.drain()

        pumping = asyncio.create_task(pump())
        try:
            while True:
                try:
                    line = await reader.readuntil(b"\n")
                except asyncio.IncompleteReadError:
                    break
                except asyncio.LimitOverrunError:
                    log.warning("voice engine: client %d sent an oversized line", client)
                    break
                try:
                    req = json.loads(line)
                    if not isinstance(req, dict):
                        raise ValueError("not an object")
                except ValueError:
                    emit({"ev": "error", "error": "bad json"})
                    continue
                try:
                    await self.dispatch(req, client, emit, mine, sessions, uid)
                except Exception as exc:
                    log.exception("voice engine: request failed")
                    emit({"id": req.get("id"), "ev": "error", "error": f"{type(exc).__name__}: {exc}"[:300]})
        finally:
            for jid in mine:
                self.worker.cancel(client, jid)
            for key in sessions:
                self.worker.drop(key)
            out.put_nowait(None)
            try:
                await asyncio.wait_for(pumping, 2)
            except Exception:
                pumping.cancel()
            writer.close()
            log.info("voice engine: client %d gone", client)

    async def dispatch(self, req: dict, client: int, emit: Emit, mine: set, sessions: set,
                       uid: int | None = None) -> None:
        op = req.get("op")
        jid = str(req.get("id") or "")
        if op == "hello":
            emit({"id": jid, "ev": "hello", "ready": dict(self.worker.ready), "error": self.worker.error,
                  "llm": self.worker.llm_repo, "fast_stt": FAST_STT, "final_stt": FINAL_STT,
                  "turn": self.turn is not None, "active": self.worker.active(), "pid": os.getpid()})
        elif op == "stt":
            pcm = base64.b64decode(req.get("pcm") or "")
            mine.add(jid)
            self.worker.submit(SttJob(jid, client, pcm, bool(req.get("final")), req.get("language") or None,
                                      req.get("prompt") or None, emit))
        elif op == "turn":
            if self.turn is None:
                emit({"id": jid, "ev": "error", "error": "no turn model"})
                return
            pcm = base64.b64decode(req.get("pcm") or "")
            t0 = time.monotonic()
            p = await asyncio.to_thread(self.turn, pcm)
            emit({"id": jid, "ev": "turn", "p": p, "ms": int((time.monotonic() - t0) * 1000)})
        elif op in ("chat", "prefill"):
            prefill = op == "prefill"
            if not prefill and (self.worker.active() >= MAX_ACTIVE or self.worker.active(client) >= PER_CLIENT):
                emit({"id": jid, "ev": "error", "error": "busy"})
                return
            messages = req.get("messages")
            if not isinstance(messages, list) or not messages:
                emit({"id": jid, "ev": "error", "error": "no messages"})
                return
            key = (client, str(req.get("session") or ""))
            sessions.add(key)
            mine.add(jid)
            tools = req.get("tools") or None
            self.worker.submit(ChatJob(
                jid, client, self.worker.session(key, uid), messages, tools,
                max(1, min(int(req.get("max_tokens") or MAX_TOKENS), 512)),
                float(req.get("temperature") if req.get("temperature") is not None else 0.5),
                emit, prefill_only=prefill, open_end=bool(req.get("open_end"))))
        elif op == "cancel":
            self.worker.cancel(client, jid)
            mine.discard(jid)
        elif op == "drop":
            key = (client, str(req.get("session") or ""))
            sessions.discard(key)
            self.worker.drop(key)
        else:
            emit({"id": jid, "ev": "error", "error": f"unknown op {op!r}"})


def _turn_model() -> TurnModel | None:
    try:
        from huggingface_hub import hf_hub_download
        return TurnModel(hf_hub_download(TURN_REPO, TURN_FILE))
    except Exception as exc:
        log.warning("voice engine: no turn model (%s); daemons keep their fixed pauses", exc)
        return None


# The group that may use the engine besides its owner: on a shared Mac, the one
# every person's account is in. Empty means the owner alone.
GROUP = os.environ.get("DIVAN_VOICE_ENGINE_GROUP", "").strip()


def _allow(path: Path, rights: str) -> None:
    """Let GROUP in with an ACL entry: the owner cannot hand a file to a group
    it is not a member of, but it can name that group in the file's ACL."""
    import subprocess
    if not GROUP:
        return
    r = subprocess.run(["/bin/chmod", "+a", f"group:{GROUP} allow {rights}", str(path)],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"could not open {path} to group {GROUP}: {r.stderr.strip()}")


def prepare_socket_dir(path: Path) -> None:
    """The socket's folder: ours, closed to everyone but GROUP, and never
    writable by anybody else (daemons refuse a socket in a folder that is,
    see engine_client.socket_ok)."""
    d = path.parent
    d.mkdir(parents=True, exist_ok=True)
    st = d.lstat()
    if stat.S_ISLNK(st.st_mode) or st.st_uid != os.getuid():
        raise SystemExit(f"{d} is not a folder of this user; refusing to serve there")
    os.chmod(d, 0o700)
    import subprocess
    subprocess.run(["/bin/chmod", "-N", str(d)], capture_output=True)
    _allow(d, "list,search")


async def serve(path: str = SOCKET, llm: str | None = LLM) -> None:
    sock_path = Path(path)
    prepare_socket_dir(sock_path)
    worker = Worker(llm)
    worker.start()
    turn = await asyncio.to_thread(_turn_model)
    engine = Engine(worker, turn)
    if sock_path.exists() or sock_path.is_symlink():
        sock_path.unlink()
    server = await asyncio.start_unix_server(engine.handle, path=str(sock_path), limit=MAX_LINE)
    os.chmod(sock_path, 0o600)
    _allow(sock_path, "read,write")
    log.info("voice engine: listening on %s (llm %s)", sock_path, llm)
    watch = asyncio.create_task(_exit_when_code_changes(worker))
    try:
        async with server:
            await server.serve_forever()
    finally:
        watch.cancel()
        worker.stop()
        try:
            sock_path.unlink()
        except OSError:
            pass


async def _exit_when_code_changes(worker: Worker) -> None:
    """An update to this file takes effect the next time nobody is talking:
    the process exits and launchd starts the new code."""
    me = Path(__file__)
    try:
        seen = me.stat().st_mtime
    except OSError:
        return
    while True:
        await asyncio.sleep(IDLE_EXIT_CHECK_S)
        try:
            now = me.stat().st_mtime
        except OSError:
            continue
        if now != seen and worker.active() == 0 and time.monotonic() - worker.last_work > 120:
            log.info("voice engine: code changed on disk; exiting so it restarts")
            os._exit(0)


def main(argv: list[str] | None = None) -> None:
    import argparse
    p = argparse.ArgumentParser(prog="divan voice-engine")
    p.add_argument("--socket", default=SOCKET)
    p.add_argument("--llm", default=LLM, help="MLX model repo or path; 'none' for speech only")
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    asyncio.run(serve(a.socket, None if a.llm == "none" else a.llm))


if __name__ == "__main__":
    main(sys.argv[1:])
