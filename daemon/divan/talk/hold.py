"""How long an answer is held back after the caller stops speaking.

The end-of-turn model calls nearly every clause end of a long spoken thought
finished, so the engine commits a turn early (the words and Claude's answer
are being worked on from about 300 ms of silence) but lets no sound of the
answer go to the phone before the caller has been silent for the hold. When
the caller speaks again inside it, the answer is dropped unheard and what
they say next joins the same turn.

The hold is the caller's own: every cut-off (speech that resumes inside the
hold, or a barge-in soon after an answer to a short utterance began) adds a
step to it for the rest of the call, and the daemon keeps it for the owner's
next call in `<home>/talk/hold.json`, letting it down slowly over calls that
had no cut-off.
"""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

log = logging.getLogger("divan.talk.hold")

HOLD_MS = 900              # silence before the first sound of an answer, to begin with
HOLD_STEP_MS = 200         # added for each cut-off
HOLD_MAX_MS = 1600         # and no more than this
HOLD_DECAY_MS = 50         # taken off after a call without a cut-off
# A barge-in is a cut-off (the caller was not done, not answering back) when
# it starts this soon after the first sound of an answer to an utterance
# this short.
CUT_SOON_MS = 1500
CUT_SHORT_MS = 2500


def clamp(ms) -> int:
    try:
        ms = int(ms)
    except (TypeError, ValueError):
        return HOLD_MS
    return max(HOLD_MS, min(HOLD_MAX_MS, ms))


def grow(ms: int) -> int:
    """The hold after one more cut-off."""
    return clamp(clamp(ms) + HOLD_STEP_MS)


def after_call(ms: int, cutoffs: int) -> int:
    """The hold to begin the next call with, from where this one ended."""
    return clamp(ms) if cutoffs else clamp(clamp(ms) - HOLD_DECAY_MS)


class HoldStore:
    """The owner's hold between calls: one small file in the daemon's home,
    which is the owner's own."""

    def __init__(self, home: Path):
        self.path = Path(home) / "talk" / "hold.json"

    def load(self) -> int:
        try:
            return clamp(json.loads(self.path.read_text()).get("hold_ms"))
        except (OSError, ValueError, AttributeError):
            return HOLD_MS

    def save(self, ms: int, cutoffs: int) -> int:
        """Keep what the next call begins with, and return it."""
        nxt = after_call(ms, cutoffs)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"hold_ms": nxt, "last_cutoffs": cutoffs, "at": round(time.time())}))
            os.replace(tmp, self.path)
        except OSError as exc:
            log.warning("could not keep the call's hold: %s", exc)
        return nxt
