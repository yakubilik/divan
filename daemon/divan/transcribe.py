"""Voice-note transcription.

Two backends behind one interface (``available()`` / ``transcribe()``):

* macOS / Apple silicon: ``mlx-whisper``. Audio is decoded with the built-in
  ``afconvert`` (or ffmpeg) into 16 kHz mono PCM and handed over as numpy.
* Windows / Linux: ``faster-whisper`` (CTranslate2), on an NVIDIA card where
  there is one and on the CPU otherwise. It decodes the audio itself through
  PyAV, so no ffmpeg binary is needed.

Both load their model on first use and keep it for the life of the process; the
first voice note therefore takes a while (~500 MB model download). ``warm()``
is how the panel pays that cost before anybody is waiting on it: pressing the
microphone warms the model while the person is still drawing breath.

``DIVAN_WHISPER_MODEL`` overrides which model that is — an ``mlx-community`` repo
on Apple silicon, a faster-whisper size or path everywhere else;
``DIVAN_WHISPER_DEVICE=cpu`` keeps the GPU out of it. On Apple
silicon the default is ``whisper-large-v3-turbo``: the difference from the small
model it replaced is not subtle — a Turkish sentence with "branch" and "commit
at" in it came back from the small one as "brand charge" and "John Mitat". It
was the 4-bit quantised turbo for a while, to save a gigabyte of disk; on an M1
the full one transcribes a twelve-second Turkish phrase in the same two seconds,
and the quantisation is where the near-misses on names came from. Dictation is
read by the person who said it, so the words being right is the whole feature. faster-whisper picks its model by where it
runs: ``large-v3-turbo`` on a graphics card, ``small`` on a CPU, where turbo is
not fast."""
from __future__ import annotations

import asyncio
import logging
import os
import shutil
import subprocess
import threading
import time
import wave
from pathlib import Path

log = logging.getLogger("rac.transcribe")
_OVERRIDE = os.environ.get("DIVAN_WHISPER_MODEL", "").strip()
MODEL = _OVERRIDE or "mlx-community/whisper-large-v3-turbo"   # mlx backend
# faster-whisper, one model per device — see the section below for why.
FW_GPU_MODEL = _OVERRIDE or "mobiuslabsgmbh/faster-whisper-large-v3-turbo"
FW_CPU_MODEL = _OVERRIDE or "small"             # Systran/faster-whisper-small

_fw_model = None
_fw_lock = threading.Lock()
# One transcription at a time. Both backends hold a model that is not meant to
# be entered twice, and dictation asks far more often than a voice note does:
# the panel sends a segment every time the speaker pauses, so two can easily be
# in the air at once. Queueing them is both correct and faster than letting
# them fight over the GPU.
_run_lock = threading.Lock()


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
    wav = src.with_suffix(".16k.wav")
    if shutil.which("afconvert"):
        subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", str(src), str(wav)],
                       check=True, timeout=120, capture_output=True)
    else:
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-ar", "16000", "-ac", "1", str(wav)],
                       check=True, timeout=120)
    with wave.open(str(wav), "rb") as w:
        frames = w.readframes(w.getnframes())
    wav.unlink(missing_ok=True)
    return np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0


# mlx-whisper keeps exactly one model loaded and reloads it whenever another is
# asked for, which is seconds each time. The voice session alternates between
# two (voice.py), so every model used is kept here and handed back to it.
_mlx_models: dict[str, object] = {}


def _mlx(audio, prompt: str | None, language: str | None = None,
         model: str | None = None) -> dict | None:
    import mlx_whisper
    from mlx_whisper.transcribe import ModelHolder
    path = model or MODEL
    if ModelHolder.model is not None and ModelHolder.model_path not in _mlx_models:
        _mlx_models[ModelHolder.model_path] = ModelHolder.model
    if path in _mlx_models:
        ModelHolder.model, ModelHolder.model_path = _mlx_models[path], path
    # A voice note passes no `language`: whisper detects it, and forcing one
    # makes it *translate* a note spoken in another language instead of
    # transcribing it. Dictation does pass one — see `pcm`.
    out = mlx_whisper.transcribe(audio, path_or_hf_repo=path,
                                 **({"initial_prompt": prompt} if prompt else {}),
                                 **({"language": language} if language else {}))
    _mlx_models[path] = ModelHolder.model
    text = (out.get("text") or "").strip()
    return {"text": text, "language": out.get("language")} if text else None


def _transcribe_mlx(path: Path, prompt: str | None = None) -> dict | None:
    return _mlx(_decode(path), prompt)


# ── faster-whisper (Windows / Linux) ───────────────────────────────────────
#
# The card or the processor, and a different model for each.
#
# On a CPU whisper runs at about real time: on this laptop the `small` model
# took 2.9-4.0 s to write down 3.0 s of Turkish. Dictation sends a phrase every
# time the speaker pauses and `_run_lock` runs them one at a time, so each
# phrase arrives a phrase late and the lag grows for as long as somebody keeps
# talking — which is the whole of why dictation on Windows felt like sending a
# file rather than typing. The same three seconds on the same machine's GPU
# take 0.32-0.36 s, and that tenth of the budget is also what pays for the
# better model: large-v3-turbo instead of small, so the near-misses on the
# work's own words ("branch" as "brand", "commit at" as "John Mitat") stop.
#
# CUDA is tried, not trusted. ctranslate2 reports a device whether or not the
# libraries it needs are installed, and the card is shared with whatever else
# this computer renders, so a load or an encode can fail for reasons that have
# nothing to do with dictation. Either way the phrase is still transcribed, on
# the processor. A missing library rules the GPU out for the life of the
# process; anything else only until the model is let go of again.

_fw_device: str | None = None     # where the model in hand actually loaded
_fw_used = 0.0                    # monotonic clock of the last transcription
_gpu_off: str | None = None       # None → use it · "now" → until released · "ever" → no


def _cuda_dlls() -> None:
    """Windows: put this venv's own CUDA libraries where ctranslate2 looks.

    It asks for cublas64_12.dll by name, and a bare name is searched for on
    PATH — not in the directories `os.add_dll_directory` adds. The wheel that
    carries it (`nvidia-cublas-cu12`) unpacks under site-packages/nvidia, which
    is on neither, so without this the GPU reports itself present and then
    fails on the first encode.
    """
    if os.name != "nt":
        return
    import glob
    import sysconfig
    for d in glob.glob(os.path.join(sysconfig.get_paths()["purelib"], "nvidia", "*", "bin")):
        try:
            os.add_dll_directory(d)
        except OSError:
            continue
        if d not in os.environ.get("PATH", ""):
            os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")


def _fw_plan() -> tuple[str, str, str]:
    """Device, compute type and model for the next load."""
    if _gpu_off or os.environ.get("DIVAN_WHISPER_DEVICE", "").strip().lower() == "cpu":
        return ("cpu", "int8", FW_CPU_MODEL)
    try:
        import ctranslate2
        if ctranslate2.get_cuda_device_count() > 0:
            return ("cuda", "float16", FW_GPU_MODEL)
    except Exception:
        pass
    return ("cpu", "int8", FW_CPU_MODEL)


def _no_gpu(exc: Exception) -> None:
    """Give up on the card and drop the model, so the next load is a CPU one.

    For good only when the reason will be the same next time — a library that
    is not there, a driver that is not there. A card that was out of memory
    because something else on this computer had it gets another chance once the
    model is released (`_release_when_idle`) or the daemon restarts."""
    global _fw_model, _gpu_off
    forever = ("cannot be loaded" in str(exc) or "is not found" in str(exc)
               or "no CUDA" in str(exc) or "CUDA driver" in str(exc))
    _gpu_off = "ever" if forever else "now"
    log.warning("whisper on the GPU failed (%s); the processor instead%s",
                exc, "" if forever else ", until the card is free again")
    _fw_model = None


def _fw():
    global _fw_model, _fw_device, _fw_used
    with _fw_lock:
        if _fw_model is None:
            from faster_whisper import WhisperModel
            device, compute, model = _fw_plan()
            if device == "cuda":
                _cuda_dlls()
            log.info("loading faster-whisper %s on the %s (first use downloads the model)",
                     model, "GPU" if device == "cuda" else "processor")
            try:
                _fw_model = WhisperModel(model, device=device, compute_type=compute)
            except Exception as exc:
                if device != "cuda":
                    raise
                _no_gpu(exc)
                device, compute, model = _fw_plan()
                _fw_model = WhisperModel(model, device=device, compute_type=compute)
            _fw_device = device
            _release_when_idle()
    _fw_used = time.monotonic()
    return _fw_model


def _fw_words(run) -> dict | None:
    """One faster-whisper call, and the processor if the card could not do it.

    The segments are consumed in here on purpose: faster-whisper transcribes
    lazily, so a GPU that cannot encode raises on the first segment rather than
    on the call, and returning the generator would carry the failure out past
    the one place that knows what to do with it."""
    def once() -> dict | None:
        segments, info = run(_fw())
        text = " ".join(s.text.strip() for s in segments).strip()
        return {"text": text, "language": getattr(info, "language", None)} if text else None

    try:
        return once()
    except Exception as exc:
        if _fw_device != "cuda":
            raise
        _no_gpu(exc)
        return once()


# A gigabyte and a half of an eight-gigabyte laptop card, held by a daemon that
# lives for weeks, is not the right thing to be holding between two sentences
# ten hours apart — this computer renders video on that card too. Pressing the
# microphone warms the model again (`warm`), so the reload is paid for before
# anybody is waiting on it.
IDLE_RELEASE_S = 600
_releaser: threading.Thread | None = None


def _release_when_idle() -> None:
    """Watch for the model going unused, and let go of it when it does."""
    global _releaser
    if _releaser is not None and _releaser.is_alive():
        return

    def run() -> None:
        global _fw_model, _fw_device, _gpu_off
        while True:
            time.sleep(30)
            if _fw_model is None:
                return
            if time.monotonic() - _fw_used < IDLE_RELEASE_S:
                continue
            with _run_lock, _fw_lock:
                if _fw_model is None or time.monotonic() - _fw_used < IDLE_RELEASE_S:
                    continue
                log.info("whisper idle for %d s; releasing the model", IDLE_RELEASE_S)
                _fw_model = None
                _fw_device = None
                if _gpu_off == "now":
                    _gpu_off = None
            return

    _releaser = threading.Thread(target=run, name="rac-whisper-idle", daemon=True)
    _releaser.start()


def _transcribe_faster(path: Path, prompt: str | None = None) -> dict | None:
    # Same reasoning as the mlx path: detection on real speech is reliable
    # (see smoke.py), and forcing a language turns transcription into
    # translation.
    return _fw_words(lambda m: m.transcribe(str(path), language=None, beam_size=5,
                                            initial_prompt=prompt or None))


def _transcribe_sync(path: Path, prompt: str | None = None) -> dict | None:
    backend = _backend()
    with _run_lock:
        if backend == "mlx":
            return _transcribe_mlx(path, prompt)
        if backend == "faster":
            return _transcribe_faster(path, prompt)
    return None


async def transcribe(path: Path, prompt: str | None = None) -> dict | None:
    if not available():
        return None
    # The very first call may have to download the model; give it longer.
    timeout = 240 if (_backend() == "mlx" or _fw_model is not None) else 900
    try:
        return await asyncio.wait_for(asyncio.to_thread(_transcribe_sync, path, prompt),
                                      timeout=timeout)
    except Exception as exc:
        log.warning("transcription failed: %s", exc)
        return None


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
# nothing. Compared whole, after dropping punctuation: "altyazı metnini düzelt"
# is a thing a person says.
_NOTHING = {
    "altyazı m", "altyazı mk", "izlediğiniz için teşekkür ederim", "izlediğiniz için teşekkürler",
    "thanks for watching", "thank you for watching",
    "ondertiteld door de amaraorg gemeenschap", "ondertitels ingediend door de amaraorg gemeenschap",
    "untertitel der amaraorg community", "untertitel im auftrag des zdf für funk 2017",
    "sous titres réalisés par la communauté d amaraorg",
    "subtítulos realizados por la comunidad de amaraorg", "sottotitoli creati dalla comunità amaraorg",
}


def said(text: str) -> bool:
    """Whether a phrase whisper returned is something a person said."""
    words = "".join(c if c.isalnum() else " " if c in " -'’" else "" for c in text.lower()).split()
    return bool(words) and " ".join(words) not in _NOTHING


def pcm(data: bytes, prompt: str | None = None, language: str | None = None,
        model: str | None = None) -> dict | None:
    """One stretch of 16 kHz mono s16le PCM, as words. Runs on a thread.

    `language` is the one the panel was set to dictate in. A voice note is left
    to detection; a phrase cut out of somebody talking is two seconds long, and
    detection on two seconds is a guess — "tamam, commit at" was heard as
    English often enough to matter. Being told also skips the detection pass,
    which on a short phrase is a third of the time.

    `model` picks another mlx model for this one call (the live voice session
    answers on a small one and hands agents the default's words); the
    faster-whisper backend has one model and ignores it."""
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
    with _run_lock:
        try:
            out = run(audio, prompt, language)
        except ValueError:
            # A language whisper has never heard of. Let it listen for itself.
            if not language:
                raise
            out = run(audio, prompt, None)
    return out if out and said(out["text"]) else None


def _transcribe_faster_array(audio, prompt: str | None, language: str | None = None) -> dict | None:
    """faster-whisper takes a numpy array as happily as a path."""
    return _fw_words(lambda m: m.transcribe(audio, language=language or None, beam_size=5,
                                            initial_prompt=prompt or None))


async def dictate(data: bytes, prompt: str | None = None, language: str | None = None) -> dict | None:
    if not available():
        return None
    try:
        return await asyncio.wait_for(asyncio.to_thread(pcm, data, prompt, language), timeout=300)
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
        except Exception as exc:
            log.warning("warming the transcriber failed: %s", exc)
        finally:
            _warming.clear()

    threading.Thread(target=run, name="rac-warm-whisper", daemon=True).start()
