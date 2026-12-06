"""Framing: the phone's socket and the engine's socket.

Phone socket (WebSocket): JSON text frames for control, binary frames for
audio. A binary frame is one byte of kind, then a fixed header, then one codec
packet of 20 ms:

    up    0x01 | u32 seq | u32 t_ms          | packet    t_ms: the phone's capture clock
    down  0x02 | u32 seq | u16 utterance     | packet

Engine socket (unix stream): every frame is `u32 length | u8 kind | payload`,
kind 0 a JSON object, kind 1 audio up (`u32 t_ms | packet`), kind 2 audio down
(`u16 utterance | packet`).
"""
from __future__ import annotations

import asyncio
import json
import struct

VERSION = 1               # the phone's protocol (docs/PROTOCOL.md)
# The daemon's and the engine's. 2: the engine answers nothing itself and says
# what the daemon streams to it (`reply`). A version-1 engine answers with a
# model of its own, which a version-2 daemon would never hear, and a version-2
# engine says nothing to a version-1 daemon: they must refuse each other, not
# hold a call that hears and never answers.
ENGINE = 2
CONFIRM_TIMELINE = "confirmation-timeline-v1"
# An engine that opens `mode: "dictate"` as a dictation (dictation.py). One
# without it would open a call, greet nobody and never send a word back.
DICTATION = "dictation-v1"
UP, DOWN = 0x01, 0x02
J, A_UP, A_DOWN = 0, 1, 2
UP_RATE, DOWN_RATE, FRAME_MS = 16000, 24000, 20
MAX_FRAME = 1 << 20
MAX_PACKET = 4000          # one 20 ms packet: PCM at 24 kHz is 960 bytes, Opus far less


def pack_up(seq: int, t_ms: int, packet: bytes) -> bytes:
    return struct.pack(">BII", UP, seq & 0xFFFFFFFF, t_ms & 0xFFFFFFFF) + packet


def unpack_up(frame: bytes) -> tuple[int, int, bytes] | None:
    if len(frame) < 10 or frame[0] != UP or len(frame) > 9 + MAX_PACKET:
        return None
    _, seq, t_ms = struct.unpack_from(">BII", frame)
    return seq, t_ms, frame[9:]


def pack_down(seq: int, utt: int, packet: bytes) -> bytes:
    return struct.pack(">BIH", DOWN, seq & 0xFFFFFFFF, utt & 0xFFFF) + packet


def unpack_down(frame: bytes) -> tuple[int, int, bytes] | None:
    if len(frame) < 8 or frame[0] != DOWN:
        return None
    _, seq, utt = struct.unpack_from(">BIH", frame)
    return seq, utt, frame[7:]


async def read_frame(reader: asyncio.StreamReader) -> tuple[int, bytes]:
    head = await reader.readexactly(5)
    n, kind = struct.unpack(">IB", head)
    if n > MAX_FRAME:
        raise ValueError("frame too large")
    return kind, await reader.readexactly(n)


def frame(kind: int, payload: bytes) -> bytes:
    return struct.pack(">IB", len(payload), kind) + payload


def jframe(obj: dict) -> bytes:
    return frame(J, json.dumps(obj, ensure_ascii=False).encode())


_build: str | None = None


def build() -> str:
    """What this code is, so a daemon never talks to an engine from before an
    update. Worked out once: a process is the code it started with."""
    global _build
    if _build is None:
        import hashlib
        from pathlib import Path
        h = hashlib.sha1()
        for f in sorted(Path(__file__).parent.glob("*.py")):
            h.update(f.read_bytes())
        _build = h.hexdigest()[:12]
    return _build


def open_refusal(m: dict, build: str) -> dict | None:
    """Why an engine turns down a daemon's `open`, as the error it sends back,
    or None. A daemon of another protocol is refused whatever it asks; one of
    the same protocol and other code is told so (`build`), and decides."""
    if m.get("v") != ENGINE:
        return {"ev": "error", "v": ENGINE,
                "message": "the talk engine on this computer is of another version than this daemon"}
    if m.get("build") not in (None, build):
        return {"ev": "error", "message": "build", "build": build, "v": ENGINE}
    return None
