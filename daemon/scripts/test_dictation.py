#!/usr/bin/env python3
"""A phrase of dictation is the words somebody said, or nothing.

    python scripts/test_dictation.py

No model is loaded: whisper is stood in for, and what is checked is what the
daemon does around it — the language the panel named reaches it, a language it
has never heard of costs a detection rather than the phrase, the sentence it
invents for silence is not written into anybody's message, and on a computer
with a graphics card the phrase is still transcribed when the card cannot.
"""
from __future__ import annotations

import os
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from divan import transcribe as tr                      # noqa: E402

fails: list[str] = []


def check(name: str, got, want) -> None:
    if got != want:
        fails.append(f"{name}: {got!r} != {want!r}")


second = b"\x01\x00" * tr.SAMPLE_RATE
asked: list = []


def whisper(answer: str):
    def run(audio, prompt, language):
        asked.append(language)
        if language == "xx":
            raise ValueError("unsupported language")
        return {"text": answer, "language": language or "tr"}
    return run


tr._backend = lambda: "mlx"

tr._mlx = whisper("Yeni bir branch aç.")
check("the language reaches whisper", (tr.pcm(second, None, "tr") or {}).get("text"), "Yeni bir branch aç.")
check("…as the one it was told", asked, ["tr"])

asked.clear()
check("an unknown language is detected instead", (tr.pcm(second, None, "xx") or {}).get("text"),
      "Yeni bir branch aç.")
check("…on a second pass", asked, ["xx", None])

tr._mlx = whisper("Altyazı M.K.")
check("what whisper says to silence is nothing", tr.pcm(second, None, "tr"), None)
tr._mlx = whisper("Altyazı metnini düzelt.")
check("a sentence that only starts like it is kept",
      (tr.pcm(second, None, "tr") or {}).get("text"), "Altyazı metnini düzelt.")

# ── the card, and the processor when the card cannot ────────────────────────
#
# faster-whisper's own device choice and its fallback, without a card, a model
# or ctranslate2 — a Mac has none of the three and the logic is the same there.

sys.modules["ctranslate2"] = types.SimpleNamespace(get_cuda_device_count=lambda: 1)
os.environ.pop("DIVAN_WHISPER_DEVICE", None)
tr._gpu_off = None

check("a card is used where there is one", tr._fw_plan(),
      ("cuda", "float16", tr.FW_GPU_MODEL))
os.environ["DIVAN_WHISPER_DEVICE"] = "cpu"
check("…unless it was asked to stay out of it", tr._fw_plan(),
      ("cpu", "int8", tr.FW_CPU_MODEL))
os.environ.pop("DIVAN_WHISPER_DEVICE")
tr._gpu_off = "ever"
check("…or it has already failed for good", tr._fw_plan(), ("cpu", "int8", tr.FW_CPU_MODEL))

loads: list[str] = []


def fake_load():
    """`_fw`, as far as `_fw_words` uses it: the plan, and the model is its device."""
    device, _compute, _model = tr._fw_plan()
    tr._fw_device = device
    loads.append(device)
    return device


tr._fw = fake_load
heard = ([types.SimpleNamespace(text=" Yeni bir branch aç. ")],
         types.SimpleNamespace(language="tr"))


def cuda_raises(message: str, lazily: bool = False):
    """A model that works on the processor and fails on the card. `lazily` the
    way faster-whisper really fails: on the first segment, not on the call."""
    def run(model):
        if model != "cuda":
            return heard
        if not lazily:
            raise RuntimeError(message)

        def segments():
            raise RuntimeError(message)
            yield
        return (segments(), types.SimpleNamespace(language="tr"))
    return run


for lazily in (False, True):
    loads.clear()
    tr._gpu_off = None
    what = "on the call" if not lazily else "on the first segment"
    check(f"a card that fails {what} still gets the phrase written down",
          tr._fw_words(cuda_raises("Library cublas64_12.dll is not found or cannot be loaded",
                                   lazily)),
          {"text": "Yeni bir branch aç.", "language": "tr"})
    check(f"…the card first, then the processor ({what})", loads, ["cuda", "cpu"])
    check(f"…and a missing library is not tried again ({what})", tr._gpu_off, "ever")

loads.clear()
tr._gpu_off = None
tr._fw_words(cuda_raises("CUDA failed with error out of memory"))
check("a card somebody else was using is only off until the model is released",
      tr._gpu_off, "now")

loads.clear()
tr._gpu_off = "ever"          # the processor is all there is left to try
tr._fw_device = None


def always_raises(model):
    raise RuntimeError("boom")


raised = False
try:
    tr._fw_words(always_raises)
except RuntimeError:
    raised = True
check("a processor that fails is a failure, not a second attempt", (loads, raised),
      (["cpu"], True))

del sys.modules["ctranslate2"]
tr._gpu_off = None

if fails:
    print(f"FAIL ({len(fails)})")
    for f in fails:
        print(" ", f)
    sys.exit(1)
print("ok — dictation")
