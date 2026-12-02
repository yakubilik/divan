"""The five models of a call, each behind the smallest interface the engine needs.

Chosen by measurement on this class of machine (docs/TALK.md): Silero VAD and
Smart Turn on the CPU, Whisper large-v3-turbo and Gemma 4 E4B on the GPU through
MLX, Yazgi (Turkish) on the CPU and Kokoro (English) on the GPU for speech.
Everything heavy is imported when a model is first built, so the daemon can
import this package without paying for it.

Every MLX call must come from one thread: the engine owns that thread and
nothing here starts another.
"""
from __future__ import annotations

import logging
import os
import re
import threading
import time
from dataclasses import dataclass

import numpy as np

log = logging.getLogger("divan.talk.models")

STT_REPO = os.environ.get("DIVAN_TALK_STT", "mlx-community/whisper-large-v3-turbo")
LLM_REPO = os.environ.get("DIVAN_TALK_LLM", "mlx-community/gemma-4-e4b-it-4bit")
TURN_REPO, TURN_FILE = "pipecat-ai/smart-turn-v3", "smart-turn-v3.2-cpu.onnx"
KOKORO_REPO = "mlx-community/Kokoro-82M-bf16"
RATE = 16000


# ── voice activity ─────────────────────────────────────────────────────────
class Vad:
    """Silero VAD v5, one 32 ms window at a time. One per call: it has state."""

    WINDOW = 512
    _session = None
    _lock = threading.Lock()

    def __init__(self):
        import onnxruntime as ort
        with Vad._lock:
            if Vad._session is None:
                from importlib.resources import files
                so = ort.SessionOptions()
                so.intra_op_num_threads = so.inter_op_num_threads = 1
                path = str(files("silero_vad").joinpath("data", "silero_vad.onnx"))
                Vad._session = ort.InferenceSession(path, so, providers=["CPUExecutionProvider"])
        self.reset()

    def reset(self) -> None:
        self._state = np.zeros((2, 1, 128), np.float32)
        self._ctx = np.zeros(64, np.float32)

    def prob(self, window: np.ndarray) -> float:
        """`window`: 512 float32 samples at 16 kHz."""
        x = np.concatenate([self._ctx, window])[None]
        out, self._state = Vad._session.run(None, {"input": x, "state": self._state,
                                                   "sr": np.array(RATE, np.int64)})
        self._ctx = window[-64:]
        return float(out[0][0])


# ── end of turn ────────────────────────────────────────────────────────────
class TurnModel:
    """Smart Turn v3: from the last 8 s of audio, whether the speaker is done."""

    def __init__(self):
        import onnxruntime as ort
        from huggingface_hub import hf_hub_download
        from transformers import WhisperFeatureExtractor
        so = ort.SessionOptions()
        so.intra_op_num_threads = 2
        self._fe = WhisperFeatureExtractor(chunk_length=8)
        self._s = ort.InferenceSession(hf_hub_download(TURN_REPO, TURN_FILE), so,
                                       providers=["CPUExecutionProvider"])
        self._lock = threading.Lock()

    def complete(self, audio: np.ndarray) -> float:
        a = audio[-8 * RATE:]
        if len(a) < 8 * RATE:
            a = np.concatenate([np.zeros(8 * RATE - len(a), np.float32), a])
        x = self._fe(a, sampling_rate=RATE, return_tensors="np", padding="max_length",
                     max_length=8 * RATE, truncation=True, do_normalize=True).input_features
        with self._lock:
            return float(self._s.run(None, {"input_features": x.astype(np.float32)})[0].item())


# ── speech recognition ─────────────────────────────────────────────────────
@dataclass
class Heard:
    text: str
    lang: str
    avg_logprob: float
    no_speech: float
    compression: float
    ms: int = 0


class Stt:
    """Whisper with one encoder pass: the language is picked among the call's
    languages from the same features the text is decoded from.

    The audio context stays the full 30 s. Sizing it to the utterance halves
    the time and was measured to take the word error rate from 6 % to 15-43 %.
    """

    def __init__(self, repo: str = STT_REPO):
        import mlx.core as mx
        from mlx_whisper import audio, decoding
        from mlx_whisper.load_models import load_model
        from mlx_whisper.tokenizer import get_tokenizer
        self._mx, self._audio, self._dec = mx, audio, decoding
        self.model = load_model(repo, dtype=mx.float16)
        self._tok = get_tokenizer(self.model.is_multilingual, num_languages=self.model.num_languages,
                                  task="transcribe")

    def hear(self, pcm: np.ndarray, langs: tuple[str, ...], prefer: str, hints: dict | None) -> Heard:
        mx, t0 = self._mx, time.perf_counter()
        mel = self._audio.log_mel_spectrogram(pcm, n_mels=self.model.dims.n_mels, padding=self._audio.N_SAMPLES)
        mel = self._audio.pad_or_trim(mel, self._audio.N_FRAMES, axis=-2).astype(mx.float16)
        feats = self.model.embed_audio(mel[None])
        lang = prefer
        if len(langs) > 1:
            _, probs = self._dec.detect_language(self.model, feats, self._tok)
            p = {k: float(probs[0].get(k, 0.0)) for k in langs}
            # The call's own language wins unless another is clearly ahead: a
            # two-word answer is too little to change language on.
            best = max(p, key=p.get)
            lang = best if best == prefer or p[best] > 2.0 * p.get(prefer, 0.0) + 0.1 else prefer
        res = None
        for temp in (0.0, 0.2, 0.4):
            opt = self._dec.DecodingOptions(language=lang, task="transcribe", temperature=temp,
                                            without_timestamps=True, prompt=(hints or {}).get(lang) or None, fp16=True,
                                            sample_len=120)
            res = self._dec.decode(self.model, feats, opt)[0]
            if res.compression_ratio <= 2.4 and res.avg_logprob >= -1.0:
                break
        return Heard(res.text.strip(), lang, float(res.avg_logprob), float(res.no_speech_prob),
                     float(res.compression_ratio), int((time.perf_counter() - t0) * 1000))


# ── the answering model ────────────────────────────────────────────────────
@dataclass
class Mind:
    """One call's place in the answering model: its cache, and two points in
    it that can be gone back to. `base` is after the part of the prompt that
    never changes in a call (the rules and the examples); `turn` is after
    what is known before the caller's next words (what was said so far, the
    state of the computer)."""
    cache: object
    base_ids: list[int] | None = None
    base: list | None = None
    turn_ids: list[int] | None = None
    turn: list | None = None


class Brain:
    """A small local model that answers in one line. The prompt up to the
    caller's words is evaluated while the caller is still speaking, so after
    the words arrive only they and the answer are left to compute.

    Going back is by restoring a saved state, never by trimming: Gemma keeps
    most of its layers in a 512-token rotating cache, which cannot be trimmed
    once it has wrapped, and `trim_prompt_cache` then trims nothing and says
    so only in its return value. A call that relied on it answered four
    questions and then stopped making sense."""

    FEED = 512

    def __init__(self, repo: str = LLM_REPO):
        import mlx.core as mx
        from mlx_lm import load
        from mlx_lm.generate import generate_step
        from mlx_lm.models.cache import make_prompt_cache
        from mlx_lm.sample_utils import make_sampler
        self.model, self.tok = load(repo)
        self._mx, self._step, self._make = mx, generate_step, make_prompt_cache
        self._sampler = make_sampler(temp=0.0)
        vocab = self.tok.get_vocab()
        self._ban = [i for t, i in vocab.items() if t in ("<|channel>", "<think>", "<|think|>")]

    def mind(self) -> Mind:
        return Mind(self._make(self.model))

    def render(self, messages: list[dict]) -> list[int]:
        try:
            return self.tok.apply_chat_template(messages, add_generation_prompt=True, tokenize=True,
                                                enable_thinking=False)
        except TypeError:
            return self.tok.apply_chat_template(messages, add_generation_prompt=True, tokenize=True)

    def _no_thinking(self, tokens, logits):
        if self._ban:
            logits[:, self._ban] = -1e9
        return logits

    # A state is saved and restored as arrays of its own: the caches update
    # theirs in place, and a saved state that shared them would move with them.
    def _save(self, mind: Mind) -> list:
        mx = self._mx
        states = [c.state for c in mind.cache]
        mx.eval([x for st in states for x in st if isinstance(x, mx.array)])
        return [tuple(x[...] if isinstance(x, mx.array) else x for x in st) for st in states]

    def _restore(self, mind: Mind, saved: list) -> None:
        mx = self._mx
        for c, st in zip(mind.cache, saved):
            c.state = tuple(x[...] if isinstance(x, mx.array) else x for x in st)

    def _feed(self, mind: Mind, ids: list[int]) -> None:
        mx = self._mx
        for i in range(0, len(ids), self.FEED):
            self.model(mx.array(ids[i:i + self.FEED])[None], cache=mind.cache)
            mx.eval([x for c in mind.cache for x in c.state if isinstance(x, mx.array)])

    def _to_base(self, mind: Mind, static: list[int]) -> None:
        if mind.base is None or mind.base_ids != static:
            mind.cache = self._make(self.model)
            self._feed(mind, static)
            mind.base_ids, mind.base = list(static), self._save(mind)
            mind.turn_ids = mind.turn = None
        else:
            self._restore(mind, mind.base)

    def warm(self, mind: Mind, static: list[int], ids: list[int]) -> None:
        """Evaluate `ids` (which begins with `static`) and remember the place."""
        if mind.turn_ids == ids:
            return
        self._to_base(mind, static)
        self._feed(mind, ids[len(static):])
        mind.turn_ids, mind.turn = list(ids), self._save(mind)

    def answer(self, mind: Mind, static: list[int], ids: list[int], on_text, stop,
               max_tokens: int = 90) -> tuple[str, int, int]:
        """Generate one line. `on_text(so_far)` is called as it grows; `stop()`
        true ends it early. Returns the line, the ms to its first token, and how
        many prompt tokens were left to evaluate when the words arrived."""
        t0 = time.perf_counter()
        if mind.turn is not None and len(ids) > len(mind.turn_ids) and ids[:len(mind.turn_ids)] == mind.turn_ids:
            self._restore(mind, mind.turn)
            rest = ids[len(mind.turn_ids):]
        else:
            self._to_base(mind, static)
            rest = ids[len(static):]
        first, out = 0, ""
        detok = self.tok.detokenizer
        detok.reset()
        eos = set(getattr(self.tok, "eos_token_ids", None) or [self.tok.eos_token_id])
        # `generate_step`, not `stream_generate`: the latter re-pins memory on
        # every call, measured at 45 to 200 ms before the first token when
        # Whisper ran just before (37 ms this way).
        for token, _ in self._step(self._mx.array(rest), self.model, max_tokens=max_tokens, sampler=self._sampler,
                                   logits_processors=[self._no_thinking], prompt_cache=mind.cache):
            token = int(token)
            if not first:
                first = max(1, int((time.perf_counter() - t0) * 1000))
            if token in eos:
                break
            detok.add_token(token)
            out = detok.text
            if "\n" in out.strip() or stop():
                break
            on_text(out)
        detok.finalize()
        return detok.text.strip().split("\n")[0].strip(), first, len(rest)


# ── speech ─────────────────────────────────────────────────────────────────
_CLAUSE = re.compile(r"(?<=[.!?…])(?:\s+|$)|(?<=[,;:])\s+(?=\S)")


EARLY_AFTER = int(os.environ.get("DIVAN_TALK_EARLY_WORDS", "6"))   # 0: never start mid-clause
EARLY_WORDS = 5


def first_clause(text: str, min_words: int = 3) -> int:
    """Where the first speakable clause of a growing answer ends, or 0: speech
    starts on it while the rest is still being written.

    A clause is the natural place. A first clause that runs past six words
    with no comma in sight is started on its first five instead: waiting for
    the end of a long sentence was measured at 330 to 400 ms of silence."""
    for m in _CLAUSE.finditer(text):
        if len(text[: m.start()].split()) >= min_words:
            return m.end()
    words = text.split(" ")
    if EARLY_AFTER and len(words) > EARLY_AFTER:
        return len(" ".join(words[:EARLY_WORDS])) + 1
    return 0


class TurkishVoice:
    """Yazgi, streamed in our own steps. The library yields its first audio
    after six codec frames and four of lookahead, then a second at a time;
    here the first chunk is one frame with two of lookahead: first audio at
    97 ms against 388, measured, and 38 dB against the unstreamed audio (the
    library's own setting gives 20). The chunks then grow only as fast as the
    audio already sent buys time for, so the phone never runs dry."""

    RIGHT, EVERY = 2, 1
    STEPS = (1, 2, 4, 6, 10, 12)    # frames per chunk; the last repeats
    RATE = 24000
    SOFT = "\u2060"                 # ends a piece that stops mid-sentence: no pause after it

    def __init__(self, pronunciations: dict | None = None):
        import torch
        import yazgi_tts.synth as synth
        from yazgi_tts import YazgiTTS
        torch.set_num_threads(2)
        self._torch, self._synth = torch, synth
        self.tts = YazgiTTS(device="cpu", pronunciations=pronunciations)
        self.lock = threading.Lock()

    def speak(self, text: str, voice: str, pronunciations: dict | None = None):
        """Yield float32 chunks at 24 kHz. Hold `lock` for the whole stream."""
        torch, synth, tts = self._torch, self._synth, self.tts
        inp = tts._inputs(voice if voice in tts.voices else "female-01", None, 0.7, 0.3)
        fast, ref, spk, use_ref = inp["fast"], inp["ref"], inp["spk"], inp["use_ref"]
        sampling = {"temperature": inp["temperature"], "pred_temperature": inp["pred_temperature"]}
        pron = inp["pronunciations"] if pronunciations is None else pronunciations
        frame, left, right = synth.FRAME, synth.LEFT, self.RIGHT
        soft = text.endswith(self.SOFT)
        text = text.rstrip(self.SOFT)
        with torch.no_grad():
            for chunk in synth.chunks(synth.normalize(text, pron)):
                ids = synth.encode(chunk)
                if not ids:
                    continue
                seq, sent, step = None, 0, 0

                def decode(upto: int, final: bool):
                    nonlocal sent
                    lo, hi = max(0, sent - left), (upto if final else upto + right)
                    audio = tts.codec.decode(seq[lo:hi].T[None])[0].float().cpu().numpy()
                    audio = audio[(sent - lo) * frame:(upto - lo) * frame]
                    if sent == 0:
                        audio = synth.fade(audio, fade_out=0)
                    if final:
                        audio = synth.fade(audio, fade_in=0)
                    sent = upto
                    return audio
                for block in fast.stream(ids, ref, spk, 40 + 2 * len(ids), sampling["temperature"],
                                         sampling["pred_temperature"], use_ref, self.EVERY):
                    if not len(block):
                        continue
                    seq = block if seq is None else torch.cat([seq, block])
                    while True:
                        want = self.STEPS[min(step, len(self.STEPS) - 1)]
                        if len(seq) - sent < want + right:
                            break
                        step += 1
                        yield decode(sent + want, False)
                if seq is not None and sent < len(seq):
                    yield decode(len(seq), True)
                if seq is not None and not soft:
                    yield np.zeros(int(self.RATE * synth.pause_after(chunk)), np.float32)


def _without_espeak() -> bool:
    """Let Kokoro load where espeak is not installed; True when it is.

    Kokoro's text front end (misaki) reads words from its own dictionary and
    asks espeak-ng only for a word that is not in it. espeak-ng and the
    package that wraps it are GPL-3.0, so this project does not install them:
    without them a word outside the dictionary (an unusual project name) is
    left out of what is said. `pip install phonemizer-fork espeakng-loader`
    (the `talk-espeak` extra) is each installer's own choice, and is used when
    present. The loader imports `misaki.espeak` before it looks for a way to
    do without, so a stand-in with nothing in it is put in its place."""
    import importlib
    import sys
    import types
    try:
        importlib.import_module("misaki.espeak")
        return True
    except Exception:
        shim = types.ModuleType("misaki.espeak")

        class EspeakFallback:
            def __init__(self, *args, **kwargs):
                raise RuntimeError("espeak-ng is not installed")
        shim.EspeakFallback = shim.EspeakG2P = EspeakFallback
        sys.modules["misaki.espeak"] = shim
        return False


class EnglishVoice:
    """Kokoro on MLX. Runs on the engine's GPU thread."""

    RATE = 24000

    def __init__(self):
        self.espeak = _without_espeak()
        from mlx_audio.tts.utils import load_model
        self.model = load_model(KOKORO_REPO)

    def speak(self, text: str, voice: str):
        for r in self.model.generate(text=text, voice=voice or "af_heart", speed=1.0, lang_code="a"):
            yield np.asarray(r.audio, dtype=np.float32).reshape(-1)
