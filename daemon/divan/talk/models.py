"""The models a call runs on this computer, each behind the smallest interface the engine needs.

Chosen by measurement on this class of machine (docs/TALK.md): Silero VAD and
Smart Turn on the CPU, Whisper large-v3-turbo on the GPU through MLX, Yazgi
(Turkish) on the CPU and Kokoro (English) on the GPU for speech. The answer
itself comes from Claude, asked by the daemon (`talker.py`).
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
import unicodedata
from dataclasses import dataclass

import numpy as np

log = logging.getLogger("divan.talk.models")

STT_REPO = os.environ.get("DIVAN_TALK_STT", "mlx-community/whisper-large-v3-turbo")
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
# The scripts of the languages Whisper hears that are not written in Latin
# letters. Latin is every language's: names and the work's own words
# ("commit", "deploy") are spelled in it whatever is spoken around them.
_SCRIPTS = {
    **dict.fromkeys(("ru", "uk", "bg", "sr", "mk", "be", "kk", "mn", "tt", "ba", "tg"), ("CYRILLIC",)),
    **dict.fromkeys(("ar", "fa", "ur", "ps", "sd"), ("ARABIC",)),
    **dict.fromkeys(("he", "yi"), ("HEBREW",)),
    **dict.fromkeys(("hi", "mr", "ne", "sa"), ("DEVANAGARI",)),
    **dict.fromkeys(("bn", "as"), ("BENGALI",)),
    **dict.fromkeys(("zh", "yue"), ("CJK",)),
    "ja": ("CJK", "HIRAGANA", "KATAKANA"), "ko": ("HANGUL",), "el": ("GREEK",), "pa": ("GURMUKHI",),
    "gu": ("GUJARATI",), "ta": ("TAMIL",), "te": ("TELUGU",), "kn": ("KANNADA",), "ml": ("MALAYALAM",),
    "si": ("SINHALA",), "th": ("THAI",), "lo": ("LAO",), "km": ("KHMER",), "my": ("MYANMAR",),
    "bo": ("TIBETAN",), "ka": ("GEORGIAN",), "hy": ("ARMENIAN",), "am": ("ETHIOPIC",),
}
_NON_LATIN = {s for scripts in _SCRIPTS.values() for s in scripts}


def _foreign(word: str, lang: str) -> bool:
    # Letters only: Bengali ends a sentence with the Devanagari danda.
    own = _SCRIPTS.get(lang, ())
    return any(ch.isalpha() and (s := unicodedata.name(ch, "").split(" ")[0]) in _NON_LATIN and s not in own
               for ch in word)


def own_script(text: str, lang: str) -> str:
    """`text` without its words in a script `lang` is not written in.

    Turkish dictation came back with Chinese and Japanese in it (7 Dec 2026):
    told the language, Whisper still writes what it likes when it is unsure,
    and nobody can read it, let alone send it. Dictation drops them; a call
    hears the text as it came, since what it may do rests on the whole of it."""
    words = text.split()
    if not any(_foreign(w, lang) for w in words):
        return text
    return " ".join(w for w in words if not _foreign(w, lang))


def norm(text: str) -> str:
    """Words as compared: no case (a dotted capital I included), no punctuation."""
    text = text.replace("\u0130", "i").casefold().replace("\u0307", "")
    return " ".join(re.sub(r"[^\w\s]", " ", text).split())


def echoed(text: str, said: str) -> bool:
    """Whether `text` says again what `said` already has: all of it, or a
    whole sentence. A word or two of a longer text is not it: "okay" starts
    many sentences."""
    sentences = {n for s in re.split(r"[.!?\u2026]+", text) if (n := norm(s))}
    found = {s for s in sentences if f" {s} " in f" {norm(said)} "}
    return bool(found) and (found == sentences or any(len(s.split()) > 2 for s in found))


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
        tries = []
        for temp in (0.0, 0.2, 0.4):
            opt = self._dec.DecodingOptions(language=lang, task="transcribe", temperature=temp,
                                            without_timestamps=True, prompt=(hints or {}).get(lang) or None, fp16=True,
                                            sample_len=120)
            res = self._dec.decode(self.model, feats, opt)[0]
            # Words left in the language's own letters, or nothing was said.
            readable = bool(own_script(res.text, lang).strip()) or not res.text.strip()
            tries.append((readable, res.compression_ratio <= 2.4, res.avg_logprob, res))
            if readable and res.compression_ratio <= 2.4 and res.avg_logprob >= -1.0:
                break
        # A guess sampled warmer is another guess, not a better one: when none
        # was sure, the likeliest of them is kept, not the last.
        res = max(tries, key=lambda t: t[:3])[3]
        return Heard(res.text.strip(), lang, float(res.avg_logprob), float(res.no_speech_prob),
                     float(res.compression_ratio), int((time.perf_counter() - t0) * 1000))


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
