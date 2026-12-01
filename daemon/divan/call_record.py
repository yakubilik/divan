"""What a voice call sounded like and what was made of it, kept on this computer.

Off unless `voice_record = true` is set by hand in config.toml: it is somebody's
voice. With it on, every call leaves a folder under `call-recordings/` in the
daemon's home, readable by this user only and sent nowhere:

- `audio.wav`: every sample the phone's microphone sent, on the session's own
  timeline, with lost messages as silence, the same bytes the recogniser got;
- `events.jsonl`: what the daemon told the phone (transcripts, spoken pieces,
  states), what the phone reported of its playback and barge-ins, and per turn the two transcripts and what was
  done with them. `at_ms` is the position in `audio.wav`.

The phone's own playback is not in it: replies are synthesised on the phone, and
their words are in `events.jsonl`. Nothing here deletes a recording.

A recording never breaks a call: the first error stops it and is logged once.
"""
from __future__ import annotations

import json
import logging
import os
import time
import wave
from pathlib import Path

log = logging.getLogger("rac.voice")


class CallRecorder:
    def __init__(self, root: Path, session_id: str, rate: int, about: dict):
        self.wav: wave.Wave_write | None = None
        self.lines = None
        self.dead = False
        self._guard(self._open, root, session_id, rate, about)

    def _guard(self, fn, *args) -> None:
        if self.dead:
            return
        try:
            fn(*args)
        except Exception as exc:
            self.dead = True
            log.warning("voice: recording this call stopped (%s: %s)", type(exc).__name__, exc)
            self._shut()

    def _open(self, root: Path, session_id: str, rate: int, about: dict) -> None:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        where = root / f"{time.strftime('%Y%m%d-%H%M%S')}-{session_id}"
        where.mkdir(mode=0o700)
        opener = lambda p, flags: os.open(p, flags, 0o600)  # noqa: E731
        self.raw = open(where / "audio.wav", "wb", opener=opener)
        self.wav = wave.open(self.raw, "wb")
        self.wav.setnchannels(1)
        self.wav.setsampwidth(2)
        self.wav.setframerate(rate)
        self.lines = open(where / "events.jsonl", "w", encoding="utf-8", errors="backslashreplace", opener=opener)
        self._note("call", about, 0)

    def audio(self, pcm: bytes) -> None:
        # `writeframes` mends the header each time, so a daemon that dies
        # mid-call still leaves a file that plays.
        self._guard(lambda: self.wav.writeframes(pcm))

    def note(self, kind: str, data: dict, at_ms: int) -> None:
        self._guard(self._note, kind, data, at_ms)

    def _note(self, kind: str, data: dict, at_ms: int) -> None:
        self.lines.write(json.dumps({"kind": kind, "at_ms": at_ms, "ts": round(time.time(), 3), **data},
                                    ensure_ascii=False, default=str) + "\n")
        self.lines.flush()

    def close(self) -> None:
        self._guard(self._shut_loudly)
        self.dead = True

    def _shut_loudly(self) -> None:
        self.wav.close()
        self.raw.close()
        self.lines.close()

    def _shut(self) -> None:
        for f in (self.wav, getattr(self, "raw", None), self.lines):
            try:
                if f is not None:
                    f.close()
            except Exception:
                pass
