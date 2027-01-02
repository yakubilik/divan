"""Voice-note transcription.

Two backends behind one interface (``available()`` / ``transcribe()``):

* macOS / Apple silicon: ``mlx-whisper``. Audio is decoded with the built-in
  ``afconvert`` (or ffmpeg) into 16 kHz mono PCM and handed over as numpy.
* Windows / Linux: ``faster-whisper`` (CTranslate2 on the CPU). It decodes the
  audio itself through PyAV, so no ffmpeg binary is needed.

Both load their model on first use and keep it for the life of the process; the
first voice note therefore takes a while (~500 MB model download). ``warm()``
is how the panel pays that cost before anybody is waiting on it: pressing the
microphone warms the model while the person is still drawing breath.

``DIVAN_WHISPER_MODEL`` overrides which model that is — an ``mlx-community`` repo
on Apple silicon, a faster-whisper size or path everywhere else. On Apple
silicon the default is ``whisper-large-v3-turbo``: the difference from the small
model it replaced is not subtle — a Turkish sentence with "branch" and "commit
at" in it came back from the small one as "brand charge" and "John Mitat". It
was the 4-bit quantised turbo for a while, to save a gigabyte of disk; on an M1
the full one transcribes a twelve-second Turkish phrase in the same two seconds,
and the quantisation is where the near-misses on names came from. Dictation is
read by the person who said it, so the words being right is the whole feature. faster-whisper stays on
``small``, because there the model runs on a CPU and turbo is not fast on one."""
from __future__ import annotations

import asyncio
import logging
import os
import shutil
import subprocess
import threading
import tempfile
import wave
from pathlib import Path
from weakref import WeakValueDictionary

from . import lang, workers

log = logging.getLogger("rac.transcribe")
_OVERRIDE = os.environ.get("DIVAN_WHISPER_MODEL", "").strip()
MODEL = _OVERRIDE or "mlx-community/whisper-large-v3-turbo"   # mlx backend
FW_MODEL = _OVERRIDE or "small"                 # faster-whisper backend (Systran/faster-whisper-small)

_fw_model = None
_fw_lock = threading.Lock()
# One transcription at a time. Both backends hold a model that is not meant to
# be entered twice, and dictation asks far more often than a voice note does:
# the panel sends a segment every time the speaker pauses, so two can easily be
# in the air at once. Queueing them is both correct and faster than letting
# them fight over the GPU.
_run_lock = threading.Lock()
# Wait on the event loop before taking a thread. Long voice notes share one
# model and must leave the general file workers available for chat replies.
_audio_gates: WeakValueDictionary = WeakValueDictionary()
_audio_admission: WeakValueDictionary = WeakValueDictionary()
_audio_tasks: set[asyncio.Task] = set()


def busy() -> bool:
    """Whether any audio decoding or transcription task is in flight."""
    return bool(_audio_tasks)


class Busy(Exception):
    """Every audio slot is taken. Dictation says so (the panel retries or
    tells the speaker) instead of answering with no words."""


async def _audio_work(fn, *args, timeout: float, peek=False, wait=False,
                      source: Path | None = None):
    """`peek` gives up quietly (None) when whisper is busy at all; `wait`
    queues for a slot until the deadline; anything else raises `Busy` when
    every slot is taken."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    gate = _audio_gates.setdefault(loop, asyncio.Lock())
    slots = _audio_admission.setdefault(loop, asyncio.Semaphore(workers.LIMIT))
    if peek and (slots.locked() or gate.locked()):
        return None
    if wait:
        # Waiting here holds no thread and no file copy: a voice note keeps
        # its turn rather than being stored without a transcript.
        await asyncio.wait_for(slots.acquire(), timeout=max(0, deadline - loop.time()))
    elif slots.locked():
        raise Busy
    else:
        await slots.acquire()
    private: list[Path] = []

    def snapshot():
        folder = Path(tempfile.mkdtemp(prefix="divan-transcribe-"))
        private.append(folder)
        target = folder / ("audio" + source.suffix)
        try:
            os.link(source, target)
        except OSError:
            shutil.copyfile(source, target)
        return target

    try:
        if source is not None:
            # Complete ownership transfer before the caller may delete its
            # upload. Linking immutable uploads avoids another file-sized RAM
            # buffer; different filesystems fall back to a streaming copy.
            args = (await workers.run(snapshot), *args)

        async def run():
            async with gate:
                if loop.time() >= deadline:
                    raise TimeoutError
                return await workers.thread(fn, *args)

        work = asyncio.create_task(run())
    except BaseException:
        try:
            if private:
                await workers.run(shutil.rmtree, private[0])
        finally:
            slots.release()
        raise

    async def own():
        try:
            return await work
        finally:
            if private:
                await workers.run(shutil.rmtree, private[0])

    # The request cancels work, never its owner. Even work cancelled before
    # its first step must have an owner left to remove the private snapshot.
    task = asyncio.create_task(own())
    _audio_tasks.add(task)

    def finished(task):
        _audio_tasks.discard(task)
        slots.release()
        if not task.cancelled():
            task.exception()

    task.add_done_callback(finished)
    try:
        return await asyncio.wait_for(asyncio.shield(task), timeout=max(0, deadline - loop.time()))
    except BaseException:
        # Queued work cancels immediately. A started thread retains its model
        # lock, input and admission slot until it really exits, without making
        # the HTTP request wait for it.
        work.cancel()
        raise


def _backend() -> str | None:
    try:
        import mlx_whisper  # noqa: F401
        import numpy  # noqa: F401
        if shutil.which("afconvert") is not None or shutil.which("ffmpeg") is not None:
            return "mlx"
    except Exception:
        pass
    try:
        import faster_whisper  # noqa: F401
        return "faster"
    except Exception:
        return None


def backend() -> str | None:
    """`mlx`, `faster` or None. Imports a backend: ask it on a thread."""
    return _backend()


_known: bool | None = None


def disable() -> None:
    """config.toml's `voice = false`: report no backend, so nothing ever loads
    a model and every caller takes its no-recogniser path."""
    global _known
    _known = False


def available() -> bool:
    """Whether either backend is installed. Worked out once and kept: the
    answer is an import of mlx_whisper, which on a Mac at load 40 took six to
    seventeen seconds, and asked on the event loop that is every connected
    phone's ping going unanswered for as long. The daemon asks it on a thread
    at startup (Server.learn_transcription) and reads `known()` on the loop."""
    global _known
    if _known is None:
        _known = _backend() is not None
    return _known


def known() -> bool | None:
    """`available()` if it has been worked out yet, else None. Never imports."""
    return _known


# ── mlx-whisper (macOS) ────────────────────────────────────────────────────
def _decode(src: Path):
    """→ float32 numpy array at 16 kHz mono."""
    import numpy as np
    with tempfile.TemporaryDirectory(prefix="divan-decode-") as tmp:
        wav = Path(tmp) / "audio.wav"
        if shutil.which("afconvert"):
            subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", str(src), str(wav)],
                           check=True, timeout=120, capture_output=True)
        else:
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-ar", "16000", "-ac", "1", str(wav)],
                           check=True, timeout=120)
        with wave.open(str(wav), "rb") as w:
            frames = w.readframes(w.getnframes())
        return np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0


# mlx-whisper keeps exactly one model loaded and reloads it whenever another is
# asked for, which is seconds each time. The voice session alternates between
# two (voice.py), so every model used is kept here and handed back to it.
_mlx_models: dict[str, object] = {}


def _mlx_run(audio, path: str, **opts) -> dict:
    import mlx_whisper
    from mlx_whisper.transcribe import ModelHolder
    if ModelHolder.model is not None and ModelHolder.model_path not in _mlx_models:
        _mlx_models[ModelHolder.model_path] = ModelHolder.model
    if path in _mlx_models:
        ModelHolder.model, ModelHolder.model_path = _mlx_models[path], path
    out = mlx_whisper.transcribe(audio, path_or_hf_repo=path, **opts)
    _mlx_models[path] = ModelHolder.model
    return out


def _mlx(audio, prompt: str | None, language: str | None = None,
         model: str | None = None) -> dict | None:
    # A voice note passes no `language`: whisper detects it, and forcing one
    # makes it *translate* a note spoken in another language instead of
    # transcribing it. Dictation does pass one — see `pcm`.
    out = _mlx_run(audio, model or MODEL,
                   **({"initial_prompt": prompt} if prompt else {}),
                   **({"language": language} if language else {}))
    text = (out.get("text") or "").strip()
    return {"text": text, "language": out.get("language")} if text else None


def _transcribe_mlx(path: Path, prompt: str | None = None) -> dict | None:
    return _mlx(_decode(path), prompt)


# ── faster-whisper (Windows / Linux) ───────────────────────────────────────
def _fw():
    global _fw_model
    with _fw_lock:
        if _fw_model is None:
            from faster_whisper import WhisperModel
            log.info("loading faster-whisper %s (first use downloads the model)", FW_MODEL)
            _fw_model = WhisperModel(FW_MODEL, device="cpu", compute_type="int8")
    return _fw_model


def _transcribe_faster(path: Path, prompt: str | None = None) -> dict | None:
    model = _fw()
    # Same reasoning as the mlx path: detection on real speech is reliable
    # (see smoke.py), and forcing a language turns transcription into
    # translation.
    segments, info = model.transcribe(str(path), language=None, beam_size=5,
                                      initial_prompt=prompt or None)
    text = " ".join(s.text.strip() for s in segments).strip()
    return {"text": text, "language": getattr(info, "language", None)} if text else None


def _transcribe_sync(path: Path, prompt: str | None = None) -> dict | None:
    backend = _backend()
    with _run_lock:
        if backend == "mlx":
            return _transcribe_mlx(path, prompt)
        if backend == "faster":
            return _transcribe_faster(path, prompt)
    return None


async def transcribe(path: Path, prompt: str | None = None) -> dict | None:
    deadline = asyncio.get_running_loop().time() + 900
    try:
        if not await _audio_work(available, timeout=900, wait=True):
            return None
        remaining = deadline - asyncio.get_running_loop().time()
        backend = await _audio_work(_backend, timeout=remaining, wait=True)
        if backend is None:
            return None
        # The very first call may have to download the model; give it longer.
        loaded = MODEL in _mlx_models if backend == "mlx" else _fw_model is not None
        timeout = 240 if loaded else 900
        remaining = deadline - asyncio.get_running_loop().time()
        return await _audio_work(_transcribe_sync, prompt, source=path, wait=True,
                                 timeout=min(timeout, remaining))
    except Exception as exc:
        log.warning("transcription failed: %s", exc)
        return None


# ── meetings ─────────────────────────────────────────────────────────────────

async def exclusive(fn, *args, timeout: float = 900):
    """`fn(*args)` on a thread as audio work: queued behind the transcription
    or dictation in hand, and holding the model while it runs. A meeting's
    piece (meeting.py) runs whisper and a diarizer in one go through here."""
    def held():
        with _run_lock:
            return fn(*args)
    return await _audio_work(held, timeout=timeout, wait=True)


def timed(audio, prompt: str | None = None) -> dict | None:
    """Whisper's segments with a time on every word, for a meeting's piece:
    the words are handed to whoever the diarizer heard at each one. Runs on a
    thread whose caller holds the model (`exclusive`). mlx only; None elsewhere.

    The language is detected: two minutes of a meeting is enough to tell, and
    a meeting is not always in the language the panel dictates in. Previous
    text is not carried from window to window: on a long piece with a quiet
    stretch in it, that is how whisper ends up repeating one line for a minute."""
    if _backend() != "mlx":
        return None
    return _mlx_run(audio, MODEL, word_timestamps=True, condition_on_previous_text=False,
                    hallucination_silence_threshold=2.0,
                    **({"initial_prompt": prompt} if prompt else {}))


# ── dictation ────────────────────────────────────────────────────────────────
#
# A voice note is a file somebody recorded and sent; dictation is somebody
# talking into the box with the cursor in it, and the two want different things
# of this module. A note can take its time and has to be decoded from whatever
# the phone recorded. Dictation arrives as the one thing whisper actually wants
# — 16 kHz mono signed 16-bit PCM, which the browser can make on its own — so
# there is no file to write, no `afconvert` to spawn and nothing left on disk
# afterwards. What is left is the model load, and that is what `warm()` is for.

SAMPLE_RATE = 16000

# What whisper writes when nobody said anything. It was trained on subtitled
# video, where silence is the end of the film, so a second of fan noise or of
# somebody typing comes back as the credit line of whoever subtitled it — in
# the language it was told to expect, with full confidence (`no_speech_prob`
# is 0.0 for every one of these). The panel does not send silence, but it
# cannot tell a keyboard from a voice, and dictation writes straight into the
# box somebody is about to send. So a phrase that is exactly one of these is
# nothing. Compared whole, after dropping punctuation: "fix the subtitle text"
# is a thing a person says. The Turkish ones come from the language pack.
_NOTHING = {
    "thanks for watching", "thank you for watching",
    "ondertiteld door de amaraorg gemeenschap", "ondertitels ingediend door de amaraorg gemeenschap",
    "untertitel der amaraorg community", "untertitel im auftrag des zdf f\u00fcr funk 2017",
    "sous titres réalisés par la communauté d amaraorg",
    "subtítulos realizados por la comunidad de amaraorg", "sottotitoli creati dalla comunità amaraorg",
} | set(lang.load("tr", "daemon/transcribe").get("silence_phrases") or ())


def said(text: str) -> bool:
    """Whether a phrase whisper returned is something a person said."""
    words = "".join(c if c.isalnum() else " " if c in " -'’" else "" for c in text.lower()).split()
    return bool(words) and " ".join(words) not in _NOTHING


def pcm(data: bytes, prompt: str | None = None, language: str | None = None,
        model: str | None = None, wait: bool = True) -> dict | None:
    """One stretch of 16 kHz mono s16le PCM, as words. Runs on a thread.

    `language` is the one the panel was set to dictate in. A voice note is left
    to detection; a phrase cut out of somebody talking is two seconds long, and
    detection on two seconds is a guess — a short Turkish "okay, commit it" was
    heard as English often enough to matter. Being told also skips the detection pass,
    which on a short phrase is a third of the time.

    `model` picks another mlx model for this one call (the live voice session
    answers on a small one and hands agents the default's words); the
    faster-whisper backend has one model and ignores it.

    `wait=False` is for a look that is only worth having now: when whisper is
    busy it answers None at once instead of queueing behind the work."""
    import numpy as np
    if len(data) < SAMPLE_RATE // 5:                 # under a tenth of a second
        return None
    audio = np.frombuffer(data[:len(data) // 2 * 2], dtype=np.int16).astype(np.float32) / 32768.0
    backend = _backend()
    if backend == "mlx":
        run = (lambda a, p, lang: _mlx(a, p, lang, model)) if model else _mlx  # noqa: E731
    elif backend == "faster":
        run = _transcribe_faster_array
    else:
        return None
    if not _run_lock.acquire(blocking=wait):
        return None
    try:
        try:
            out = run(audio, prompt, language)
        except ValueError:
            # A language whisper has never heard of. Let it listen for itself.
            if not language:
                raise
            out = run(audio, prompt, None)
    finally:
        _run_lock.release()
    if out and (out.get("language") or language):
        from .talk.models import own_script
        out["text"] = own_script(out["text"], out.get("language") or language)
    return out if out and said(out["text"]) else None


def _transcribe_faster_array(audio, prompt: str | None, language: str | None = None) -> dict | None:
    """faster-whisper takes a numpy array as happily as a path."""
    segments, info = _fw().transcribe(audio, language=language or None, beam_size=5,
                                      initial_prompt=prompt or None)
    text = " ".join(s.text.strip() for s in segments).strip()
    return {"text": text, "language": getattr(info, "language", None)} if text else None


# What a look at the phrase still being spoken is written with (`peek` below):
# the small model, the one the voice session already keeps loaded. On an M1 it
# writes six seconds of Turkish in under half a second where turbo takes 1.6,
# and the words are only a grey preview that turbo's own answer replaces at the
# pause. Turbo on every look kept whisper busy for the whole of a dictation,
# and a finished phrase waited behind whichever look was running.
PEEK_MODEL = os.environ.get("DIVAN_VOICE_STT_MODEL", "").strip() or "mlx-community/whisper-small-mlx"


async def dictate(data: bytes, prompt: str | None = None, language: str | None = None,
                  peek: bool = False) -> dict | None:
    """`peek` is a look at a phrase still being spoken: the small model, and
    nothing at all rather than a wait when whisper is busy.

    A finished phrase is never answered with silence it did not contain:
    `Busy` when every audio slot is taken and `TimeoutError` past the
    deadline reach the caller, which tells the panel (429 and 504)."""
    deadline = asyncio.get_running_loop().time() + 300
    try:
        if not await _audio_work(available, peek=peek, timeout=300):
            return None
        return await _audio_work(
            pcm, data, prompt, language, PEEK_MODEL if peek else None, not peek, peek=peek,
            timeout=deadline - asyncio.get_running_loop().time())
    except (Busy, TimeoutError):
        if peek:
            return None
        raise
    except Exception as exc:
        log.warning("dictation failed: %s", exc)
        return None


_warming = threading.Event()


def warm() -> None:
    """Load the model now, on a thread, and say nothing about it.

    Called when a microphone opens rather than when audio arrives: the load is
    seconds (and the first one is a download) and the speaker is not waiting
    yet. Safe to call as often as the panel likes — the second call finds the
    model already in hand and returns, and the flag keeps two from racing into
    the loader at once.
    """
    if not available() or _warming.is_set():
        return
    _warming.set()

    def run() -> None:
        try:
            # A fifth of a second of silence is the cheapest thing that makes a
            # backend fetch and build its model. The words it comes back with,
            # if any, are nobody's business.
            pcm(b"\x00" * (SAMPLE_RATE // 5 * 2))
            pcm(b"\x00" * (SAMPLE_RATE // 5 * 2), model=PEEK_MODEL)   # the looks' model
        except Exception as exc:
            log.warning("warming the transcriber failed: %s", exc)
        finally:
            _warming.clear()

    threading.Thread(target=run, name="rac-warm-whisper", daemon=True).start()
