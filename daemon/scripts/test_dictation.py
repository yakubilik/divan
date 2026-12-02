#!/usr/bin/env python3
"""A phrase of dictation is the words somebody said, or nothing.

    python scripts/test_dictation.py

No model is loaded: whisper is stood in for, and what is checked is what the
daemon does around it — the language the panel named reaches it, a language it
has never heard of costs a detection rather than the phrase, and the sentence
it invents for silence is not written into anybody's message.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from divan import lang                                  # noqa: E402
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

tr._mlx = whisper("Open a new branch.")
check("the language reaches whisper", (tr.pcm(second, None, "tr") or {}).get("text"), "Open a new branch.")
check("…as the one it was told", asked, ["tr"])

asked.clear()
check("an unknown language is detected instead", (tr.pcm(second, None, "xx") or {}).get("text"),
      "Open a new branch.")
check("…on a second pass", asked, ["xx", None])

tr._mlx = whisper("Thanks for watching!")
check("what whisper says to silence is nothing", tr.pcm(second, None, "en"), None)
tr._mlx = whisper("Thanks for watching the build.")
check("a sentence that only starts like it is kept",
      (tr.pcm(second, None, "en") or {}).get("text"), "Thanks for watching the build.")

TR = lang.load("tr", "tests/daemon/test_dictation")
if TR and lang.load("tr", "daemon/transcribe"):
    tr._mlx = whisper(TR["silence"])
    check("what whisper says to silence in Turkish is nothing", tr.pcm(second, None, "tr"), None)
    tr._mlx = whisper(TR["said"])
    check("a Turkish sentence that only starts like it is kept",
          (tr.pcm(second, None, "tr") or {}).get("text"), TR["said"])
else:
    print("skip: no language pack")

# A look at the open phrase goes to the small model, and a busy whisper makes
# it give up at once rather than hold up the finished phrase behind it.
models: list = []
tr._mlx = lambda audio, prompt, language, model=None: models.append(model) or {"text": "a look", "language": language}
import asyncio, time                                    # noqa: E402
check("a look is written with the small model",
      (asyncio.run(tr.dictate(second, None, "tr", peek=True)) or {}).get("text"), "a look")
check("…which is the peek model", models, [tr.PEEK_MODEL])
tr._run_lock.acquire()
t0 = time.monotonic()
check("a look while whisper is busy is nothing", asyncio.run(tr.dictate(second, None, "tr", peek=True)), None)
check("…at once", time.monotonic() - t0 < 1, True)
tr._run_lock.release()

if fails:
    print(f"FAIL ({len(fails)})")
    for f in fails:
        print(" ", f)
    sys.exit(1)
print("ok — dictation")
