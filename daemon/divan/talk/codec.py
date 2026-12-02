"""Opus and PCM, 20 ms at a time.

Opus because of what the path can carry, not for the sound: at 5 % loss and
380 ms round trip a TCP stream sustains about 170 kbit/s, and 16 kHz PCM needs
256. Opus fits ten times over (docs/TALK.md).

libopus itself (BSD) is called directly, through ctypes, from wherever the
system has it (`brew install opus`; `DIVAN_OPUS_LIB` names another place).
Nothing is bundled: the first version used PyAV, whose wheels carry an FFmpeg
built with x264 and x265, which are GPL. Where there is no libopus a call is
held in PCM, which both ends always speak and a good line carries.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import os

import numpy as np

_lib = None
_VOIP = 2048
_MAX_PACKET = 1500


def _find() -> str | None:
    for path in (os.environ.get("DIVAN_OPUS_LIB"), ctypes.util.find_library("opus"),
                 "/opt/homebrew/lib/libopus.dylib", "/usr/local/lib/libopus.dylib",
                 "/usr/lib/x86_64-linux-gnu/libopus.so.0", "/usr/lib/aarch64-linux-gnu/libopus.so.0"):
        if path and (os.path.sep not in path or os.path.exists(path)):
            return path
    return None


def _load():
    global _lib
    if _lib is None:
        path = _find()
        if not path:
            return None
        try:
            lib = ctypes.CDLL(path)
            lib.opus_encoder_create.restype = ctypes.c_void_p
            lib.opus_encoder_create.argtypes = [ctypes.c_int32, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
            lib.opus_encode.restype = ctypes.c_int32
            lib.opus_encode.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_int32]
            lib.opus_decoder_create.restype = ctypes.c_void_p
            lib.opus_decoder_create.argtypes = [ctypes.c_int32, ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
            lib.opus_decode.restype = ctypes.c_int
            lib.opus_decode.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int32, ctypes.c_void_p,
                                        ctypes.c_int, ctypes.c_int]
            lib.opus_encoder_destroy.argtypes = [ctypes.c_void_p]
            lib.opus_decoder_destroy.argtypes = [ctypes.c_void_p]
        except (OSError, AttributeError):
            return None
        _lib = lib
    return _lib


def available() -> bool:
    """Whether this computer has libopus."""
    return _load() is not None


def pick(offered: list[str] | None) -> str:
    """The codec for a call, from what the phone offers and this computer has."""
    return "opus" if "opus" in (offered or ["opus"]) and available() else "pcm16"


class OpusEncoder:
    """The bitrate is libopus's own choice for speech at this rate (about
    25 kbit/s at 16 kHz): setting it is a variadic call, which ctypes does not
    make portably."""

    def __init__(self, rate: int):
        self._lib, err = _load(), ctypes.c_int(0)
        if self._lib is None:
            raise RuntimeError("libopus is not installed")
        self._enc = self._lib.opus_encoder_create(rate, 1, _VOIP, ctypes.byref(err))
        if err.value or not self._enc:
            raise RuntimeError(f"opus encoder: error {err.value}")
        self.rate, self.n = rate, rate // 50
        self._out = ctypes.create_string_buffer(_MAX_PACKET)

    def encode(self, pcm: np.ndarray) -> list[bytes]:
        """`pcm`: int16, exactly one 20 ms frame."""
        frame = np.ascontiguousarray(pcm, dtype=np.int16)
        if len(frame) != self.n:
            return []
        got = self._lib.opus_encode(self._enc, frame.ctypes.data, self.n, self._out, _MAX_PACKET)
        return [self._out.raw[:got]] if got > 0 else []

    def __del__(self):
        if getattr(self, "_enc", None) and self._lib is not None:
            self._lib.opus_encoder_destroy(self._enc)
            self._enc = None


class OpusDecoder:
    """Packets in, int16 at `rate` out: libopus decodes straight to it."""

    def __init__(self, rate: int):
        self._lib, err = _load(), ctypes.c_int(0)
        if self._lib is None:
            raise RuntimeError("libopus is not installed")
        self._dec = self._lib.opus_decoder_create(rate, 1, ctypes.byref(err))
        if err.value or not self._dec:
            raise RuntimeError(f"opus decoder: error {err.value}")
        self._max = rate * 120 // 1000                     # the longest packet Opus allows
        self._pcm = np.zeros(self._max, np.int16)

    def decode(self, packet: bytes) -> np.ndarray:
        if not packet:
            return np.zeros(0, np.int16)
        got = self._lib.opus_decode(self._dec, packet, len(packet), self._pcm.ctypes.data, self._max, 0)
        return self._pcm[:got].copy() if got > 0 else np.zeros(0, np.int16)

    def __del__(self):
        if getattr(self, "_dec", None) and self._lib is not None:
            self._lib.opus_decoder_destroy(self._dec)
            self._dec = None


class PcmCodec:
    """The fallback both ends always have: little-endian int16."""

    def encode(self, pcm: np.ndarray) -> list[bytes]:
        return [pcm.astype("<i2", copy=False).tobytes()]

    def decode(self, packet: bytes) -> np.ndarray:
        return np.frombuffer(packet[: len(packet) & ~1], dtype="<i2")


def encoder(codec: str, rate: int):
    return OpusEncoder(rate) if codec == "opus" else PcmCodec()


def decoder(codec: str, rate: int):
    return OpusDecoder(rate) if codec == "opus" else PcmCodec()
